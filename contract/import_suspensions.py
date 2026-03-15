"""
Suspension Importer - safe MERGE version (IF NOT EXISTS before INSERT).

Uses runtime PraId resolution via PESEL/name subquery to ensure correct
FK linkage even when PracKod records already exist in the target database.
"""

import sys
from pathlib import Path
from typing import List, Dict

sys.path.insert(0, str(Path(__file__).parent.parent))
from base_importer import BaseImporter, console


class SuspensionImporter(BaseImporter):
    """Generate SQL for suspension records - safe version (IF NOT EXISTS)"""

    def generate_sql(self, all_records: List[Dict[str, str]]):
        console.rule("[bold yellow]Generating Suspension SQL (safe)[/bold yellow]")

        suspension_records = self._extract_suspension_records(all_records)
        console.print(
            f"[cyan]Processing {len(suspension_records)} suspension records[/cyan]\n"
        )

        if not suspension_records:
            return

        self.add_sql_comment("=" * 60)
        self.add_sql_comment(
            "SUSPENSION RECORDS - ZajeciaWynagr - SAFE (IF NOT EXISTS)"
        )
        self.add_sql_comment("=" * 60)

        count = 0
        for record in suspension_records:
            pesel = self.get_value(record, "PESEL", "").strip()[:11]
            pracownik_id = self.get_value(record, "PracownikID")
            nazwisko = self.get_value(record, "Nazwisko", "").strip()
            imie = self.get_value(record, "Imie", "").strip()
            data_ur = self.parse_date(self.get_value(record, "DataUrodzenia", ""))

            if not pesel and not pracownik_id:
                continue

            name_key = None
            if nazwisko and imie:
                name_key = f"{nazwisko.lower()}_{imie.lower()}"
                if data_ur:
                    name_key += f"_{data_ur}"

            pra_id = (
                self.pra_id_cache.get(pesel)
                or self.pra_id_cache.get(name_key)
                or self.pra_id_cache.get(pracownik_id)
            )
            if not pra_id:
                continue

            zaw_data_od = self.parse_date(self.get_value(record, "ZAW_ZawieszOd"))
            zaw_data_do = self.parse_date(self.get_value(record, "ZAW_ZawieszDo"))
            zaw_data_od_listy = self.parse_date(self.get_value(record, "ZAW_DataOd"))
            zaw_data_do_listy = self.parse_date(self.get_value(record, "ZAW_DataDo"))

            if not zaw_data_od and not zaw_data_od_listy:
                continue

            data_od = zaw_data_od or zaw_data_od_listy or ""
            data_do = zaw_data_do or zaw_data_do_listy or ""

            zaw_procent = (
                self.parse_decimal(self.get_value(record, "ZAW_Procent", "0")) or 0.0
            )
            zaw_wartosc = (
                self.parse_decimal(self.get_value(record, "ZAW_Wartosc", "0")) or 0.0
            )
            zaw_splacono = (
                self.parse_decimal(self.get_value(record, "ZAW_Splacono", "0")) or 0.0
            )
            zaw_priorytet = (
                self.parse_int(self.get_value(record, "ZAW_Priorytet", "0")) or 0
            )
            zaw_rodzaj = self.sql_escape(self.get_value(record, "ZAW_Rodzaj", "")[:50])
            zaw_sygnatura = self.sql_escape(
                self.get_value(record, "ZAW_Sygnatura", "")[:50]
            )
            zaw_nieaktywne = self._map_yes_no(
                self.get_value(record, "ZAW_Nieaktywne", "")
            )
            zaw_knt_id = self.parse_int(self.get_value(record, "ZAW_KntId"))

            zaw_id = self.get_next_id("zaw_id")
            data_od_sql = f"'{data_od}'" if data_od else "NULL"
            data_do_sql = f"'{data_do}'" if data_do else "NULL"
            knt_id_sql = str(zaw_knt_id) if zaw_knt_id else "NULL"
            guid = self.generate_guid()
            dzl_id = self.config["DEFAULTS"]["DZL_ID"]

            escaped_pesel = self.sql_escape(pesel)
            escaped_nazwisko = self.sql_escape(nazwisko)
            escaped_imie = self.sql_escape(imie)

            if pesel and len(pesel) == 11:
                pra_id_expr = (
                    f"ISNULL((SELECT TOP 1 pi.PRI_PraId FROM CDN.Pracidx pi "
                    f"WHERE pi.PRI_Pesel = N'{escaped_pesel}'), @basePraId + {pra_id})"
                )
            elif nazwisko and imie:
                pra_id_expr = (
                    f"ISNULL((SELECT TOP 1 pi.PRI_PraId FROM CDN.Pracidx pi "
                    f"WHERE pi.PRI_Nazwisko = N'{escaped_nazwisko}' "
                    f"AND pi.PRI_Imie1 = N'{escaped_imie}'), @basePraId + {pra_id})"
                )
            else:
                # Fallback: use offset (best effort)
                pra_id_expr = f"@basePraId + {pra_id}"

            # IF NOT EXISTS with runtime PraId resolution
            sql = f"""
-- Suspension: {nazwisko} {imie} ({data_od} - {data_do})
DECLARE @susp_pra_{count} INT = {pra_id_expr};
IF NOT EXISTS (
    SELECT 1 FROM CDN.ZajeciaWynagr
    WHERE ZAW_PraId = @susp_pra_{count} AND ZAW_DataOd = {data_od_sql}
)
BEGIN
    INSERT INTO CDN.ZajeciaWynagr (
        ZAW_ZawId, ZAW_PraId, ZAW_DzlId, ZAW_DataOd, ZAW_DataDo,
        ZAW_Procent, ZAW_Wartosc, ZAW_Splacono, ZAW_Priorytet,
        ZAW_Rodzaj, ZAW_Sygnatura, ZAW_Nieaktywne, ZAW_KntId,
        ZAW_OpeZalId, ZAW_OpeModId,
        ZAW_OpeZalKod, ZAW_OpeModKod,
        ZAW_OpeZalNazwisko, ZAW_OpeModNazwisko,
        ZAW_ImportRowId
    ) VALUES (
        {zaw_id}, @susp_pra_{count}, {dzl_id}, {data_od_sql}, {data_do_sql},
        {zaw_procent}, {zaw_wartosc}, {zaw_splacono}, {zaw_priorytet},
        N'{zaw_rodzaj}', N'{zaw_sygnatura}', {zaw_nieaktywne if zaw_nieaktywne is not None else 0}, {knt_id_sql},
        0, 0,
        N'ADMIN', N'ADMIN',
        N'Administrator', N'Administrator',
        N'{guid}'
    );
    PRINT N'  Suspension inserted: {nazwisko} {imie} ({data_od})';
END
ELSE
    PRINT N'  Suspension SKIP (exists): {nazwisko} {imie} ({data_od})';
"""
            self.sql_buffer.append(sql)
            count += 1

        console.print(f"[green]Generated {count} suspension records (safe)[/green]")

    def _extract_suspension_records(
        self, records: List[Dict[str, str]]
    ) -> List[Dict[str, str]]:
        suspension_records = []
        for record in records:
            zaw_od = self.get_value(record, "ZAW_ZawieszOd", "")
            zaw_od_listy = self.get_value(record, "ZAW_DataOd", "")
            zaw_wartosc = self.get_value(record, "ZAW_Wartosc", "")
            zaw_procent = self.get_value(record, "ZAW_Procent", "")
            if zaw_od or zaw_od_listy or zaw_wartosc or zaw_procent:
                suspension_records.append(record)
        return suspension_records
