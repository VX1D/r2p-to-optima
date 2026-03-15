"""Safe Base Importer - MERGE variant of BaseImporter.

Wraps every INSERT in IF NOT EXISTS so that existing records entered manually
in the target system are never overwritten. For FK columns (WPL_PraId,
WPE_PraId, WPL_LplId, etc.) it emits runtime-resolved SQL variables
(@pra_N, @lpl_N) that look up the actual ID by PESEL/name/NumerString,
handling the case where a parent record was skipped because it already existed.
"""

import sys
from pathlib import Path
from datetime import datetime
from decimal import Decimal
from typing import Dict, Any, Optional

sys.path.insert(0, str(Path(__file__).parent))
from base_importer import BaseImporter


class SafeBaseImporter(BaseImporter):
    """
    Safe variant of BaseImporter.

    For each table we define which columns uniquely identify a record.
    insert_record() wraps every INSERT in:

        IF NOT EXISTS (SELECT 1 FROM <table> WHERE <unique_key_condition>)
        BEGIN
            <original INSERT sql>
        END

    So existing records (entered manually in Optima) are never overwritten.

    Sets safe_mode = True so that importers can detect safe context
    and skip their own outer IF NOT EXISTS wrappers (which would cause
    double-wrapping and prevent inserts on databases with existing data).

    RUNTIME ID RESOLUTION:
    After each PracKod/ListyPlac/Wyplaty insert, emits a DECLARE for a
    resolved variable (@pra_N, @lpl_N, @wpl_N) that uses a subquery to
    find the ACTUAL ID in the DB. This handles the case where the parent
    record was skipped (already existed) - downstream FK references use
    the resolved variable instead of the raw @basePraId + N offset.
    """

    safe_mode = True

    # Maps table → list of columns for simple existence checks.
    # For PracKod/Pracidx/PracEtaty we use PESEL-based logic (see _build_existence_check).
    EXISTENCE_KEY_COLUMNS = {
        # ListyPlac: LPL_NumerPelny is COMPUTED - use LPL_NumerString instead
        "CDN.ListyPlac": ["LPL_NumerString"],
        # Wyplaty: check by PraId + LplId + Rok + Miesiac + NumerNr (unique per payment)
        "CDN.Wyplaty": ["_custom_wyplaty"],
        # WypElementy: check by WplId + TwpId (one element type per payment)
        "CDN.WypElementy": ["_custom_wypelementy"],
        # DaneKadMod: unique by DKM_DkmId
        "CDN.DaneKadMod": ["DKM_DkmId"],
    }

    # FK columns that should use resolved runtime variables instead of @base + N
    # Maps column name → (base_var_prefix, id_type)
    FK_RESOLVED_COLUMNS = {
        "WPL_PraId": "pra",  # Wyplaty -> PracKod
        "WPE_PraId": "pra",  # WypElementy -> PracKod
        "PRE_PraId": "pra",  # PracEtaty -> PracKod
        "PRI_PraId": "pra",  # Pracidx -> PracKod
        "WPL_LplId": "lpl",  # Wyplaty -> ListyPlac
        "WPE_WplId": "wpl",  # WypElementy -> Wyplaty
    }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        # Track identity info per offset for runtime resolution
        # pra_id offset → {pesel, nazwisko, imie, kod} for SQL lookup
        self._pra_identity: Dict[int, Dict[str, str]] = {}
        # lpl_id offset → {numer_string} for SQL lookup
        self._lpl_identity: Dict[int, Dict[str, str]] = {}
        # wpl_id offset → {numer_string, numer_nr, pra_offset, lpl_offset}
        self._wpl_identity: Dict[int, Dict[str, Any]] = {}
        # Track which @pra_N / @lpl_N / @wpl_N variables have been declared
        self._declared_vars: set = set()

    def _register_pra_identity(self, pra_offset: int, data: Dict[str, Any]):
        """Register identity info for a PracKod record so downstream FKs can resolve it."""
        pesel = ""
        nazwisko = ""
        imie = ""
        kod = ""

        # Try to extract PESEL from the data dict (may come from PracKod, Pracidx, or PracEtaty)
        for key in ("PRI_Pesel", "PRE_Pesel", "PRA_Pesel"):
            val = (data.get(key) or "").strip()
            if val and len(val) == 11:
                pesel = val
                break

        for key in ("PRI_Nazwisko", "PRE_Nazwisko"):
            val = (data.get(key) or "").strip()
            if val:
                nazwisko = val
                break

        for key in ("PRI_Imie1", "PRE_Imie1"):
            val = (data.get(key) or "").strip()
            if val:
                imie = val
                break

        kod = (data.get("PRA_Kod") or "").strip()

        if pra_offset not in self._pra_identity:
            self._pra_identity[pra_offset] = {}

        # Update (don't overwrite existing non-empty values)
        identity = self._pra_identity[pra_offset]
        if pesel and not identity.get("pesel"):
            identity["pesel"] = pesel
        if nazwisko and not identity.get("nazwisko"):
            identity["nazwisko"] = nazwisko
        if imie and not identity.get("imie"):
            identity["imie"] = imie
        if kod and not identity.get("kod"):
            identity["kod"] = kod

    def _register_lpl_identity(self, lpl_offset: int, data: Dict[str, Any]):
        """Register identity info for a ListyPlac record."""
        numer_string = (data.get("LPL_NumerString") or "").strip()
        if numer_string:
            self._lpl_identity[lpl_offset] = {"numer_string": numer_string}

    def _register_wpl_identity(self, wpl_offset: int, data: Dict[str, Any]):
        """Register identity info for a Wyplaty record."""
        numer_string = (data.get("WPL_NumerString") or "").strip()
        numer_nr = data.get("WPL_NumerNr", 0)
        pra_id = data.get("WPL_PraId")
        lpl_id = data.get("WPL_LplId")
        self._wpl_identity[wpl_offset] = {
            "numer_string": numer_string,
            "numer_nr": numer_nr,
            "pra_offset": pra_id,  # This is the Python offset, not the resolved ID
            "lpl_offset": lpl_id,
        }

    def _emit_resolved_var(self, var_type: str, offset: int):
        """Emit a DECLARE @xxx_N = ... that resolves the actual ID at runtime.

        For PraId: looks up by PESEL in Pracidx, falls back to Nazwisko+Imie, then PRA_Kod
        For LplId: looks up by LPL_NumerString in ListyPlac
        For WplId: uses @baseWplId + N (Wyplaty are always new, never pre-existing)
        """
        var_name = f"@{var_type}_{offset}"
        if var_name in self._declared_vars:
            return  # Already declared
        self._declared_vars.add(var_name)

        if var_type == "pra":
            identity = self._pra_identity.get(offset, {})
            pesel = self.sql_escape(identity.get("pesel", ""))
            nazwisko = self.sql_escape(identity.get("nazwisko", ""))
            imie = self.sql_escape(identity.get("imie", ""))
            kod = self.sql_escape(identity.get("kod", ""))

            # Build a resolution chain: PESEL first, then name, then kod, fallback to offset
            if pesel:
                lookup = (
                    f"(SELECT TOP 1 pi.PRI_PraId FROM CDN.Pracidx pi "
                    f"WHERE pi.PRI_Pesel = N'{pesel}')"
                )
            elif nazwisko and imie:
                lookup = (
                    f"(SELECT TOP 1 pi.PRI_PraId FROM CDN.Pracidx pi "
                    f"WHERE pi.PRI_Nazwisko = N'{nazwisko}' AND pi.PRI_Imie1 = N'{imie}')"
                )
            elif kod:
                lookup = (
                    f"(SELECT TOP 1 pk.PRA_PraId FROM CDN.PracKod pk "
                    f"WHERE pk.PRA_Kod = N'{kod}')"
                )
            else:
                # No identity info - just use offset (shouldn't happen)
                lookup = None

            if lookup:
                self.sql_buffer.append(
                    f"DECLARE {var_name} INT = ISNULL({lookup}, @basePraId + {offset});"
                )
            else:
                self.sql_buffer.append(
                    f"DECLARE {var_name} INT = @basePraId + {offset};"
                )

        elif var_type == "lpl":
            identity = self._lpl_identity.get(offset, {})
            numer_string = self.sql_escape(identity.get("numer_string", ""))

            if numer_string:
                lookup = (
                    f"(SELECT TOP 1 LPL_LplId FROM CDN.ListyPlac "
                    f"WHERE LPL_NumerString = N'{numer_string}')"
                )
                self.sql_buffer.append(
                    f"DECLARE {var_name} INT = ISNULL({lookup}, @baseLplId + {offset});"
                )
            else:
                self.sql_buffer.append(
                    f"DECLARE {var_name} INT = @baseLplId + {offset};"
                )

        elif var_type == "wpl":
            # Wyplaty are always new inserts, so offset is always valid
            self.sql_buffer.append(f"DECLARE {var_name} INT = @baseWplId + {offset};")

    def _get_resolved_expr(self, col: str, offset: int) -> Optional[str]:
        """Get the resolved SQL expression for an FK column.

        Returns @pra_N, @lpl_N, or @wpl_N if the column is an FK that needs
        runtime resolution. Returns None for non-FK columns.
        """
        var_type = self.FK_RESOLVED_COLUMNS.get(col)
        if not var_type:
            return None

        var_name = f"@{var_type}_{offset}"

        # Ensure the variable has been declared
        self._emit_resolved_var(var_type, offset)

        return var_name

    def _build_value_expr(self, col: str, data: Dict[str, Any]) -> Optional[str]:
        """
        Return the SQL expression for the given column's value.
        Mirrors the logic in generate_insert_sql() but produces a comparable expression.
        Returns None if value is NULL (can't do WHERE col = NULL reliably; use IS NULL).
        """
        val = data.get(col)
        if val is None:
            return None  # caller will use IS NULL

        # ID columns that use @baseXxxId + N pattern
        base_var = self.ID_COLUMN_TO_BASE_VAR.get(col)
        if base_var and isinstance(val, int) and val > 0:
            # For FK columns, use resolved variables
            resolved = self._get_resolved_expr(col, val)
            if resolved:
                return resolved
            return f"{base_var} + {val}"

        if isinstance(val, str):
            escaped = val.replace("'", "''")
            return f"N'{escaped}'"
        if isinstance(val, datetime):
            return f"'{self._format_datetime_sql(val)}'"
        if isinstance(val, (int, float, Decimal)):
            return str(val)
        return None

    def _build_existence_check(self, table: str, data: Dict[str, Any]) -> str:
        """
        Build the WHERE clause for the IF NOT EXISTS check.

        For PracKod/Pracidx/PracEtaty: checks by PESEL when available,
        so that a person manually entered under a different PraId is still
        detected and not duplicated.

        For other tables: uses EXISTENCE_KEY_COLUMNS mapping.
        """
        # ── PracKod: check via Pracidx by PESEL (or by PRA_Kod) ──
        if table == "CDN.PracKod":
            # Check via Pracidx PESEL (PracKod doesn't store PESEL directly)
            pesel = (data.get("PRA_Pesel") or data.get("PRE_Pesel") or "").strip()
            if pesel and len(pesel) == 11:
                escaped = pesel.replace("'", "''")
                return (
                    f"EXISTS (SELECT 1 FROM CDN.Pracidx pi "
                    f"WHERE pi.PRI_PraId = CDN.PracKod.PRA_PraId "
                    f"AND pi.PRI_Pesel = N'{escaped}')"
                )
            # Fallback: check by PRA_Kod
            kod = data.get("PRA_Kod", "")
            if kod:
                escaped_kod = str(kod).replace("'", "''")
                return f"PRA_Kod = N'{escaped_kod}'"
            # Last resort: PRA_PraId offset check
            pra_id = data.get("PRA_PraId")
            if pra_id:
                return f"PRA_PraId = @basePraId + {pra_id}"
            return None

        # ── Pracidx: check by PESEL first, then by Nazwisko+Imie1 ──
        if table == "CDN.Pracidx":
            pesel = (data.get("PRI_Pesel") or "").strip()
            if pesel and len(pesel) == 11:
                escaped = pesel.replace("'", "''")
                return f"PRI_Pesel = N'{escaped}'"
            nazwisko = (data.get("PRI_Nazwisko") or "").strip().replace("'", "''")
            imie = (data.get("PRI_Imie1") or "").strip().replace("'", "''")
            if nazwisko and imie:
                return f"PRI_Nazwisko = N'{nazwisko}' AND PRI_Imie1 = N'{imie}'"
            pra_id = data.get("PRI_PraId")
            if pra_id:
                return f"PRI_PraId = @basePraId + {pra_id}"
            return None

        # ── PracEtaty: check by PESEL + DataOd (unique per person per start date) ──
        if table == "CDN.PracEtaty":
            pesel = (data.get("PRE_Pesel") or "").strip()
            data_od = data.get("PRE_DataOd")
            data_od_str = ""
            if data_od:
                if isinstance(data_od, datetime):
                    data_od_str = data_od.strftime("%Y-%m-%d")
                elif isinstance(data_od, str):
                    data_od_str = data_od

            if pesel and len(pesel) == 11:
                escaped = pesel.replace("'", "''")
                if data_od_str:
                    return f"PRE_Pesel = N'{escaped}' AND PRE_DataOd = '{data_od_str}'"
                return f"PRE_Pesel = N'{escaped}'"
            nazwisko = (data.get("PRE_Nazwisko") or "").strip().replace("'", "''")
            imie = (data.get("PRE_Imie1") or "").strip().replace("'", "''")
            if nazwisko and imie:
                if data_od_str:
                    return f"PRE_Nazwisko = N'{nazwisko}' AND PRE_Imie1 = N'{imie}' AND PRE_DataOd = '{data_od_str}'"
                return f"PRE_Nazwisko = N'{nazwisko}' AND PRE_Imie1 = N'{imie}'"
            pra_id = data.get("PRE_PraId")
            if pra_id:
                return f"PRE_PraId = @basePraId + {pra_id}"
            return None

        # ── Wyplaty: custom check ──
        if table == "CDN.Wyplaty":
            return self._build_wyplaty_existence_check(data)

        # ── WypElementy: custom check ──
        if table == "CDN.WypElementy":
            return self._build_wypelementy_existence_check(data)

        # ── Other tables: use EXISTENCE_KEY_COLUMNS mapping ──
        key_cols = self.EXISTENCE_KEY_COLUMNS.get(table)
        if not key_cols:
            return None

        parts = []
        for col in key_cols:
            expr = self._build_value_expr(col, data)
            if expr is None:
                parts.append(f"{col} IS NULL")
            else:
                parts.append(f"{col} = {expr}")

        return " AND ".join(parts)

    def _build_wyplaty_existence_check(self, data: Dict[str, Any]) -> str:
        """Build Wyplaty existence check using resolved PraId + period + NumerNr.

        This checks: same employee + same payroll list + same payment number.
        Uses resolved FK variables for PraId and LplId.
        """
        pra_id_val = data.get("WPL_PraId")
        lpl_id_val = data.get("WPL_LplId")
        numer_nr = data.get("WPL_NumerNr", 0)
        rok = data.get("WPL_Rok")
        miesiac = data.get("WPL_Miesiac")

        parts = []

        if pra_id_val and isinstance(pra_id_val, int) and pra_id_val > 0:
            resolved = self._get_resolved_expr("WPL_PraId", pra_id_val)
            if resolved:
                parts.append(f"WPL_PraId = {resolved}")
            else:
                parts.append(f"WPL_PraId = @basePraId + {pra_id_val}")

        if lpl_id_val and isinstance(lpl_id_val, int) and lpl_id_val > 0:
            resolved = self._get_resolved_expr("WPL_LplId", lpl_id_val)
            if resolved:
                parts.append(f"WPL_LplId = {resolved}")
            else:
                parts.append(f"WPL_LplId = @baseLplId + {lpl_id_val}")

        if rok:
            parts.append(f"WPL_Rok = {rok}")
        if miesiac:
            parts.append(f"WPL_Miesiac = {miesiac}")
        if numer_nr is not None:
            parts.append(f"WPL_NumerNr = {numer_nr}")

        return " AND ".join(parts) if parts else None

    def _build_wypelementy_existence_check(self, data: Dict[str, Any]) -> str:
        """Build WypElementy existence check using resolved WplId + TwpId.

        Instead of the useless WPE_WpeId (PK, always unique), check by:
        - WPE_WplId (which payment this element belongs to)
        - WPE_TwpId (which pay type)
        This prevents duplicate pay elements for the same payment+type.
        """
        wpl_id_val = data.get("WPE_WplId")
        twp_id = data.get("WPE_TwpId")

        parts = []

        if wpl_id_val and isinstance(wpl_id_val, int) and wpl_id_val > 0:
            resolved = self._get_resolved_expr("WPE_WplId", wpl_id_val)
            if resolved:
                parts.append(f"WPE_WplId = {resolved}")
            else:
                parts.append(f"WPE_WplId = @baseWplId + {wpl_id_val}")

        if twp_id is not None:
            parts.append(f"WPE_TwpId = {twp_id}")

        return " AND ".join(parts) if parts else None

    def insert_record(
        self, table: str, data: Dict[str, Any], comment: str = ""
    ) -> bool:
        """
        Override of BaseImporter.insert_record().

        Generates:
            IF NOT EXISTS (SELECT 1 FROM <table> WHERE <key>)
            BEGIN
                INSERT INTO <table> (...) VALUES (...);
            END

        For PracKod/ListyPlac/Wyplaty: also emits runtime ID resolution
        variables (@pra_N, @lpl_N, @wpl_N) AFTER the INSERT block, so
        downstream FK references resolve correctly even when records are skipped.

        If no existence-check is defined for the table, falls back to a
        TRY/CATCH INSERT (prints SKIPPED on duplicate).
        """
        from utils import schema_mapper

        ordered_data = schema_mapper.order_data_by_schema(data, table)
        if not ordered_data:
            return False

        # Register identity info BEFORE building SQL (so FK columns can resolve)
        self._register_identity(table, data)

        if table == "CDN.Kategorie":
            sql = self.generate_merge_insert_sql(table, data)
            if sql:
                if comment:
                    self.sql_buffer.append(f"\n-- {comment}")
                self.sql_buffer.append(sql)
                self.stats["imported"] += 1
            return bool(sql)

        # Build the inner INSERT sql (raw, no TRY/CATCH wrapper)
        insert_sql = self._build_raw_insert(table, ordered_data)
        if not insert_sql:
            return False

        where = self._build_existence_check(table, data)

        if comment:
            self.sql_buffer.append(f"\n-- {comment}")

        if where:
            safe_sql = (
                f"IF NOT EXISTS (SELECT 1 FROM {table} WHERE {where})\n"
                f"BEGIN\n"
                f"    {insert_sql}\n"
                f"END"
            )
        else:
            # No key defined → V1-style TRY/CATCH
            safe_sql = (
                f"BEGIN TRY\n"
                f"    {insert_sql}\n"
                f"END TRY\n"
                f"BEGIN CATCH\n"
                f"    PRINT N'SKIPPED: ' + ERROR_MESSAGE();\n"
                f"END CATCH;"
            )

        self.sql_buffer.append(safe_sql)

        # Emit runtime resolution variables AFTER the insert block
        self._emit_post_insert_resolution(table, data)

        if "imported" in self.stats:
            self.stats["imported"] += 1
        elif "inserted" in self.stats:
            self.stats["inserted"] += 1
        return True

    def _register_identity(self, table: str, data: Dict[str, Any]):
        """Register identity info for runtime FK resolution.

        Called for every insert_record() call. Captures PESEL/name/kod
        for PracKod, NumerString for ListyPlac, etc.
        """
        if table == "CDN.PracKod":
            pra_id = data.get("PRA_PraId")
            if isinstance(pra_id, int) and pra_id > 0:
                self._register_pra_identity(pra_id, data)

        elif table == "CDN.Pracidx":
            pra_id = data.get("PRI_PraId")
            if isinstance(pra_id, int) and pra_id > 0:
                identity_data = dict(data)
                self._register_pra_identity(pra_id, identity_data)

        elif table == "CDN.PracEtaty":
            pra_id = data.get("PRE_PraId")
            if isinstance(pra_id, int) and pra_id > 0:
                identity_data = dict(data)
                self._register_pra_identity(pra_id, identity_data)

        elif table == "CDN.ListyPlac":
            lpl_id = data.get("LPL_LplId")
            if isinstance(lpl_id, int) and lpl_id > 0:
                self._register_lpl_identity(lpl_id, data)

        elif table == "CDN.Wyplaty":
            wpl_id = data.get("WPL_WplId")
            if isinstance(wpl_id, int) and wpl_id > 0:
                self._register_wpl_identity(wpl_id, data)

    def _emit_post_insert_resolution(self, table: str, data: Dict[str, Any]):
        """Emit runtime ID resolution variables after an INSERT block.

        These variables resolve the ACTUAL ID in the DB, whether the record
        was just inserted (new) or already existed (skipped).

        For PracKod: @pra_N = actual PRA_PraId
        For ListyPlac: @lpl_N = actual LPL_LplId
        For Wyplaty: @wpl_N = actual WPL_WplId (always new, but for consistency)
        """
        if table == "CDN.PracKod":
            pra_id = data.get("PRA_PraId")
            if isinstance(pra_id, int) and pra_id > 0:
                self._emit_resolved_var("pra", pra_id)

        elif table == "CDN.ListyPlac":
            lpl_id = data.get("LPL_LplId")
            if isinstance(lpl_id, int) and lpl_id > 0:
                self._emit_resolved_var("lpl", lpl_id)

        elif table == "CDN.Wyplaty":
            wpl_id = data.get("WPL_WplId")
            if isinstance(wpl_id, int) and wpl_id > 0:
                self._emit_resolved_var("wpl", wpl_id)

    def _build_raw_insert(self, table: str, ordered_data: Dict[str, Any]) -> str:
        """Build INSERT ... VALUES (...) without any TRY/CATCH wrapper.

        For FK columns (WPL_PraId, WPE_PraId, WPL_LplId, WPE_WplId),
        uses resolved runtime variables (@pra_N, @lpl_N, @wpl_N) instead
        of raw @basePraId + N offsets.
        """
        columns = list(ordered_data.keys())
        values = []

        for col in columns:
            val = ordered_data[col]
            if val is None:
                values.append("NULL")
            elif isinstance(val, str):
                escaped = val.replace("'", "''")
                values.append(f"N'{escaped}'")
            elif isinstance(val, datetime):
                values.append(f"'{self._format_datetime_sql(val)}'")
            elif isinstance(val, (int, float, Decimal)):
                if col == "PRE_UBZTyuId":
                    val_int = int(val)
                    if val_int == 99999:
                        values.append("@ubzDefault")
                    elif val_int >= 400:
                        values.append("@ubzZlecenie")
                    elif 120 <= val_int < 130:
                        values.append("@ubzModociany")
                    elif val_int in (111, 112):
                        values.append("@ubzNiepelnosprawny")
                    else:
                        values.append("@ubzPracownik")
                else:
                    base_var = self.ID_COLUMN_TO_BASE_VAR.get(col)
                    if base_var and isinstance(val, int) and val > 0:
                        resolved = self._get_resolved_expr(col, val)
                        if resolved:
                            values.append(resolved)
                        else:
                            values.append(f"{base_var} + {val}")
                    else:
                        values.append(str(val))
            else:
                values.append("NULL")

        cols_str = ", ".join(columns)
        vals_str = ", ".join(values)
        return f"INSERT INTO {table} ({cols_str}) VALUES ({vals_str});"
