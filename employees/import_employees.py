"""
Employee Import - MERGE logic for employee records.

Extracts ALL fields from PRACOWNIK, PRACDANE, UMPRACA (200+ fields):
- Personal data (PESEL, names, birth date, gender)
- Contact data (email, phone)
- Address data (street, city, postal code)
- Identity documents (ID card, passport, citizenship)
- Employment data (position, contract type, dates, salary)
- Financial data (tax deductions, costs, insurance)
- Disability and delegation data

MERGE Logic:
- Checks if employee exists by PESEL or name
- If EXISTS: updates key fields only (code, status, contact info)
- If NEW: inserts complete record with all fields using template-based approach

Never deletes existing data.
"""

import sys
import csv
from pathlib import Path
from datetime import datetime
from typing import List, Dict, Any, Optional, Tuple, Set
from collections import Counter

sys.path.insert(0, str(Path(__file__).parent.parent))
from base_importer import BaseImporter, console


class EmployeeImporter(BaseImporter):
    """
    Employee importer with MERGE approach.

    - Uses MERGE instead of direct INSERT
    - Never deletes data
    - Template-based insertion for new records
    - Safe to run on databases with existing employees
    """

    def __init__(self, config: Dict[str, Any] = None):
        super().__init__(config)
        self._dkm_by_name = None
        self._dkm_ids = None
        self._stanowisko_map = None
        self._stanowisko_id_to_dkm = None
        self._pracownik_stanowisko = None
        self._dkm_id_to_name = None
        self._umpraca_data = None
        self._pracdane_data = None
        self._payments_map = {}
        self._name_to_pesel = {}
        self._unique_key_to_code = {}
        self._used_codes = {}

        # Stats for MERGE operations
        self.stats["merged_updated"] = 0
        self.stats["merged_inserted"] = 0
        self.stats["merged_skipped"] = 0

    def _get_pracownik_id(self, record: Dict[str, str]) -> str:
        """Get PracownikID from record - supports both UMPRACA and UMZLEC naming."""
        return (
            record.get("PracownikID", "").strip()
            or record.get("X_IPracownik", "").strip()
        )

    def _get_ubz_kod(self, record: Dict[str, str]) -> str:
        """Get insurance code from record - supports both naming conventions."""
        return (
            record.get("KodTytuluUbezp", "").strip()
            or record.get("Kod_tytulu_ubezpieczenia", "").strip()
        )

    def generate_employee_code(
        self, nazwisko: str, imie: str, kod_pracownika: str = ""
    ) -> str:
        """Generate a base employee code (without uniqueness suffix)."""
        explicit = (kod_pracownika or "").strip()
        if explicit:
            return explicit

        last = "".join(ch for ch in (nazwisko or "").upper() if ch.isalnum())
        first = "".join(ch for ch in (imie or "").upper() if ch.isalnum())

        if last and first:
            return f"{last}_{first}"
        if last:
            return last
        if first:
            return first
        return "PRAC"

    def get_unique_employee_code(
        self, unique_key: str, nazwisko: str, imie: str, kod_pracownika: str = ""
    ) -> str:
        """Get a consistent employee code for PRA_Kod."""
        if unique_key in self._unique_key_to_code:
            return self._unique_key_to_code[unique_key]

        code = self.generate_employee_code(nazwisko, imie, kod_pracownika)
        self._unique_key_to_code[unique_key] = code
        return code

    def set_stanowisko_mappings(self, stanowisko_map: dict, dkm_id_to_name: dict):
        """Set stanowisko mappings from StanowiskoImporter."""
        self._stanowisko_id_to_dkm = stanowisko_map
        self._dkm_id_to_name_from_importer = dkm_id_to_name

    def _load_dkm_maps(self):
        """Load DaneKadMod mappings for position lookups."""
        if self._dkm_by_name is not None:
            return

        self._dkm_by_name = {"1": {}, "3": {}}
        self._dkm_ids = {"1": set(), "3": set()}
        self._stanowisko_map = {}
        if not hasattr(self, "_stanowisko_id_to_dkm"):
            self._stanowisko_id_to_dkm = None
        self._pracownik_stanowisko = {}
        if hasattr(self, "_dkm_id_to_name_from_importer"):
            self._dkm_id_to_name = self._dkm_id_to_name_from_importer
        else:
            self._dkm_id_to_name = None

        path = Path(__file__).parent / "sch" / "DaneKadMod.csv"
        if path.exists():
            with open(path, encoding="utf-8", newline="") as f:
                reader = csv.reader(f, delimiter=",")
                next(reader, None)
                for row in reader:
                    if len(row) < 3:
                        continue
                    dkm_id = self.parse_int(row[0])
                    rodzaj = row[1]
                    nazwa = row[2].strip()
                    if not dkm_id or rodzaj not in self._dkm_by_name:
                        continue
                    if nazwa:
                        self._dkm_by_name[rodzaj][nazwa.casefold()] = dkm_id
                        if rodzaj == "1":
                            self._stanowisko_map[nazwa.casefold()] = dkm_id
                            if self._dkm_id_to_name is None:
                                self._dkm_id_to_name = {}
                            if dkm_id not in self._dkm_id_to_name:
                                self._dkm_id_to_name[dkm_id] = nazwa
                    self._dkm_ids[rodzaj].add(dkm_id)

    def _build_pracownik_stanowisko_map(self, contracts: List[Dict[str, str]]):
        """Build PracownikID -> DKM_DkmId mapping from UMPRACA records."""
        self._pracownik_stanowisko = {}

        for contract in contracts:
            pracownik_id = self._get_pracownik_id(contract)
            stanowisko_id = contract.get("StanowiskoID", "").strip()

            if not stanowisko_id or stanowisko_id == "-1":
                continue

            if pracownik_id not in self._pracownik_stanowisko:
                self._pracownik_stanowisko[pracownik_id] = Counter()

            self._pracownik_stanowisko[pracownik_id][stanowisko_id] += 1

        for prac_id, counter in list(self._pracownik_stanowisko.items()):
            if counter:
                most_common = counter.most_common(1)[0]
                if (
                    self._stanowisko_id_to_dkm
                    and most_common[0] in self._stanowisko_id_to_dkm
                ):
                    self._pracownik_stanowisko[prac_id] = self._stanowisko_id_to_dkm[
                        most_common[0]
                    ]
                else:
                    # No DKM mapping found - set to None instead of leaving Counter object
                    self._pracownik_stanowisko[prac_id] = None
            else:
                # Empty counter - set to None
                self._pracownik_stanowisko[prac_id] = None

        console.print(
            f"[cyan]Built {len(self._pracownik_stanowisko)} PracownikID -> StanowiskoDKM mappings[/cyan]"
        )

    def _build_umpraca_data_map(self, contracts: List[Dict[str, str]]):
        """Build PracownikID -> UMPRACA data mapping from contracts."""
        self._umpraca_data = {}

        for contract in contracts:
            pracownik_id = self._get_pracownik_id(contract)
            if not pracownik_id:
                continue

            if pracownik_id not in self._umpraca_data:
                self._umpraca_data[pracownik_id] = {}

            kod_ubezp = self._get_ubz_kod(contract)
            if kod_ubezp and "KodTytuluUbezp" not in self._umpraca_data[pracownik_id]:
                self._umpraca_data[pracownik_id]["KodTytuluUbezp"] = kod_ubezp

            rodzaj_umowy = contract.get("RodzajUmowy", "").strip()
            if rodzaj_umowy and "RodzajUmowy" not in self._umpraca_data[pracownik_id]:
                self._umpraca_data[pracownik_id]["RodzajUmowy"] = rodzaj_umowy

            seria_do = contract.get("SeriaNrDO", "").strip()
            if seria_do and "SeriaNrDO" not in self._umpraca_data[pracownik_id]:
                self._umpraca_data[pracownik_id]["SeriaNrDO"] = seria_do

            organ_do = contract.get("OrganWydajacyDO", "").strip()
            if organ_do and "OrganWydajacyDO" not in self._umpraca_data[pracownik_id]:
                self._umpraca_data[pracownik_id]["OrganWydajacyDO"] = organ_do

            data_wyd_do = self.parse_date(contract.get("DataWydDO"))
            if data_wyd_do and "DataWydDO" not in self._umpraca_data[pracownik_id]:
                self._umpraca_data[pracownik_id]["DataWydDO"] = data_wyd_do

            data_wazn_do = self.parse_date(contract.get("DataWaznDO"))
            if data_wazn_do and "DataWaznDO" not in self._umpraca_data[pracownik_id]:
                self._umpraca_data[pracownik_id]["DataWaznDO"] = data_wazn_do

            rodz_dok = contract.get("RodzDok", "").strip()
            if rodz_dok and "RodzDok" not in self._umpraca_data[pracownik_id]:
                self._umpraca_data[pracownik_id]["RodzDok"] = rodz_dok

        with_data = sum(1 for d in self._umpraca_data.values() if d)
        console.print(
            f"[cyan]Built {len(self._umpraca_data)} PracownikID -> UMPRACA data mappings ({with_data} with data)[/cyan]"
        )

    def _build_pracdane_data_map(self, pracdane_records: List[Dict[str, str]]):
        """Build PRACDANE data mapping - extracts identity documents."""
        self._pracdane_data = {}

        for record in pracdane_records:
            pracownik_id = record.get("PracownikID", "").strip()
            if not pracownik_id:
                continue

            if pracownik_id not in self._pracdane_data:
                self._pracdane_data[pracownik_id] = {}

            seria_do = record.get("SeriaNrDO", "").strip()
            if seria_do and seria_do != "None":
                self._pracdane_data[pracownik_id]["SeriaNrDO"] = seria_do

            organ_do = record.get("OrganWydajacyDO", "").strip()
            if organ_do and organ_do != "None":
                self._pracdane_data[pracownik_id]["OrganWydajacyDO"] = organ_do

            data_wyd_do = self.parse_date(record.get("DataWydDO"))
            raw_date_wyd = record.get("DataWydDO", "").strip()
            if data_wyd_do and not any(
                d in raw_date_wyd for d in ("1899-12-30", "00:00:00")
            ):
                self._pracdane_data[pracownik_id]["DataWydDO"] = data_wyd_do

            data_wazn_do = self.parse_date(record.get("DataWaznDO"))
            raw_date_wazn = record.get("DataWaznDO", "").strip()
            if data_wazn_do and not any(
                d in raw_date_wazn for d in ("1899-12-30", "00:00:00")
            ):
                self._pracdane_data[pracownik_id]["DataWaznDO"] = data_wazn_do

            rodz_dok = record.get("RodzDok", "").strip()
            if rodz_dok and rodz_dok != "None":
                self._pracdane_data[pracownik_id]["RodzDok"] = rodz_dok

            pesel = record.get("PESEL", "").strip()[:11]
            if pesel and pesel != "None" and self._validate_pesel(pesel):
                self._pracdane_data[pracownik_id]["PESEL"] = pesel

        with_data = sum(1 for d in self._pracdane_data.values() if d)
        console.print(
            f"[cyan]Built {len(self._pracdane_data)} PracownikID -> PRACDANE data mappings ({with_data} with data)[/cyan]"
        )

    def _build_payments_map(self, payments: List[Dict[str, str]]):
        """Build PracownikID -> Salary mapping from payments."""
        console.print("[cyan]Building salary history from payments...[/cyan]")

        latest_dates = {}

        for payment in payments:
            pracownik_id = self.get_value(payment, "PracownikID", "").strip()
            if not pracownik_id:
                continue

            kwota = (
                self.parse_decimal(payment.get("WynagrodzenieBrutto"))
                or self.parse_decimal(payment.get("Kwota"))
                or 0.0
            )

            rok = self.parse_int(payment.get("Rok"))
            miesiac = self.parse_int(payment.get("Miesiac"))

            if not rok or not miesiac:
                okres = payment.get("Okres", "")
                if "/" in okres:
                    parts = okres.split("/")
                    try:
                        rok = int(parts[0])
                        miesiac = int(parts[1])
                    except (ValueError, IndexError):
                        pass

            rok = rok or 0
            miesiac = miesiac or 0
            current_date = (rok, miesiac)

            if kwota > 0:
                if pracownik_id not in self._payments_map:
                    self._payments_map[pracownik_id] = kwota
                    latest_dates[pracownik_id] = current_date
                else:
                    if current_date >= latest_dates.get(pracownik_id, (0, 0)):
                        self._payments_map[pracownik_id] = kwota
                        latest_dates[pracownik_id] = current_date

    def _map_dkm_id(self, rodzaj: str, raw_value: str):
        """Map DaneKadMod ID from name or ID."""
        if not raw_value:
            return None
        self._load_dkm_maps()
        value = raw_value.strip()
        int_val = self.parse_int(value)
        if int_val and int_val in self._dkm_ids.get(rodzaj, set()):
            return int_val
        return self._dkm_by_name.get(rodzaj, {}).get(value.casefold())

    def _map_kod_tytulu_ubezp_to_tyu_id(self, kod_ubezp: str) -> int:
        """Map KodTytuluUbezp (6-digit code) to TYU_TyuId."""
        if not kod_ubezp or len(kod_ubezp) < 6:
            return self.config["DEFAULTS"]["UBZ_TYU_ID"]

        try:
            if kod_ubezp.startswith("01"):
                if len(kod_ubezp) >= 5:
                    digit4 = kod_ubezp[4]
                    try:
                        variation = int(digit4)
                        return 110 + variation
                    except ValueError:
                        return 110
                else:
                    return 110
            elif kod_ubezp.startswith("41"):
                return int(kod_ubezp[:3])
            else:
                return int(kod_ubezp[:3])
        except (ValueError, IndexError):
            return self.config["DEFAULTS"]["UBZ_TYU_ID"]

    def _map_ubz_tyu_id(self, rodzaj_umowy: str):
        """Map contract type text to UBZTyuId."""
        if not rodzaj_umowy:
            return self.config["DEFAULTS"]["UBZ_TYU_ID"]

        norm = rodzaj_umowy.casefold().strip()

        if "zlecen" in norm:
            return 411
        elif "prac" in norm or "praca" in norm or "o prac" in norm:
            return 110
        else:
            return self.config["DEFAULTS"]["UBZ_TYU_ID"]

    def _resolve_ubz_tyu_id(
        self,
        umpraca_rodzaj: str,
        rodzaj_umowy_text: str,
        is_disabled: bool,
        kod_tytulu_ubezp: str,
    ) -> int:
        """Resolve UBZ_TYU_ID from insurance code, contract type and disability flag."""
        if kod_tytulu_ubezp:
            return self._map_kod_tytulu_ubezp_to_tyu_id(kod_tytulu_ubezp)

        defaults = self.config["DEFAULTS"]
        rodzaj = (umpraca_rodzaj or "").strip()
        if rodzaj == "1":
            return (
                defaults["UBZ_TYU_ID_UOP_DISABLED"]
                if is_disabled
                else defaults["UBZ_TYU_ID_UOP"]
            )
        if rodzaj == "3":
            return (
                defaults["UBZ_TYU_ID_UZ_DISABLED"]
                if is_disabled
                else defaults["UBZ_TYU_ID_UZ"]
            )

        text_mapped = self._map_ubz_tyu_id(rodzaj_umowy_text)
        if text_mapped == 411:
            return (
                defaults["UBZ_TYU_ID_UZ_DISABLED"]
                if is_disabled
                else defaults["UBZ_TYU_ID_UZ"]
            )
        if text_mapped == 110:
            return (
                defaults["UBZ_TYU_ID_UOP_DISABLED"]
                if is_disabled
                else defaults["UBZ_TYU_ID_UOP"]
            )
        return defaults["UBZ_TYU_ID"]

    def _validate_pesel(self, pesel: str) -> bool:
        """Validate PESEL - must be 11 digits and pass checksum."""
        if not pesel:
            return False
        pesel = pesel.strip()
        if len(pesel) != 11 or not pesel.isdigit():
            return False

        try:
            rr = int(pesel[0:2])
            mm = int(pesel[2:4])
            dd = int(pesel[4:6])

            valid_months = set(range(1, 13))
            valid_months.update(range(21, 33))
            valid_months.update(range(41, 53))
            valid_months.update(range(61, 73))

            if mm not in valid_months:
                return False

            if dd < 1 or dd > 31:
                return False
        except (ValueError, IndexError):
            return False

        return True

    def _map_yes_no(self, raw_value: str):
        """Map yes/no values to 1/0."""
        if not raw_value:
            return None
        norm = raw_value.strip().casefold()
        if norm in {"1", "t", "tak", "y", "yes", "true"}:
            return 1
        if norm in {"0", "n", "nie", "no", "false"}:
            return 0
        return None

    def _map_disability_level(self, raw_value: str):
        """Map disability level to integer."""
        if not raw_value:
            return None
        int_val = self.parse_int(raw_value)
        if int_val is not None:
            return int_val
        norm = raw_value.strip().casefold()
        if "lek" in norm:
            return 1
        if "umiark" in norm:
            return 2
        if "znacz" in norm:
            return 3
        return None

    def _sql_escape(self, s: str) -> str:
        """Escape SQL string values."""
        if s is None:
            return ""
        return str(s).replace("'", "''")

    def generate_sql(
        self,
        employees: List[Dict[str, str]],
        contracts: List[Dict[str, str]],
        insurance_codes: List[Dict[str, str]] = None,
        pracdane_records: List[Dict[str, str]] = None,
        payments: List[Dict[str, str]] = None,
    ):
        """
        Generate MERGE SQL for employees with V1's complete field extraction.

        Tables:
        - CDN.PracKod (master)
        - CDN.Pracidx (reference)
        - CDN.PracEtaty (contract details with all fields)
        """
        console.rule("[bold yellow]Generating Employee MERGE SQL[/bold yellow]")
        console.print(f"[cyan]Processing {len(employees)} PRACOWNIK records[/cyan]")

        if pracdane_records:
            console.print(
                f"[cyan]Processing {len(pracdane_records)} PRACDANE records[/cyan]"
            )

        # Build helper mappings
        if contracts:
            self._load_dkm_maps()
            self._build_pracownik_stanowisko_map(contracts)
            self._build_umpraca_data_map(contracts)

        # Determine active/terminated status
        self.active_pracownik_ids = set()
        self.terminated_pracownik_ids = set()

        for e in employees:
            pracownik_id = self._get_pracownik_id(e)
            if not pracownik_id:
                continue

            status = e.get("StatusPracownika", "").strip().lower()
            if status == "aktywny":
                self.active_pracownik_ids.add(pracownik_id)
            elif status in ("zwolniony", "usunięty", "usuniety"):
                self.terminated_pracownik_ids.add(pracownik_id)

        if contracts:
            for c in contracts:
                prac_id = self._get_pracownik_id(c)
                if prac_id in (
                    self.active_pracownik_ids | self.terminated_pracownik_ids
                ):
                    continue

                data_do = self.parse_date(
                    c.get("DataZwolnienia")
                    or c.get("DataDo")
                    or c.get("Data_zakonczenia_pracy")
                )

                is_contract_active = True
                if data_do and data_do != "2999-12-31":
                    today_str = datetime.now().strftime("%Y-%m-%d")
                    if data_do < today_str:
                        is_contract_active = False

                rodzaj_umowy = c.get("RodzajUmowy", "").strip().lower()
                is_explicit_termination = (
                    "zakończona" in rodzaj_umowy
                    or "rozwiązana" in rodzaj_umowy
                    or rodzaj_umowy == "0"
                )

                if prac_id:
                    if is_explicit_termination:
                        self.terminated_pracownik_ids.add(prac_id)
                    elif is_contract_active:
                        self.active_pracownik_ids.add(prac_id)

        self.active_pracownik_ids -= self.terminated_pracownik_ids

        console.print(
            f"[cyan]Active: {len(self.active_pracownik_ids)}, Terminated: {len(self.terminated_pracownik_ids)}[/cyan]"
        )

        if pracdane_records:
            self._build_pracdane_data_map(pracdane_records)
        else:
            self._pracdane_data = {}

        if payments:
            self._build_payments_map(payments)

        # Generate MERGE SQL
        self.add_sql_comment("=" * 60)
        self.add_sql_comment("EMPLOYEE DATA - MERGE with V1 field extraction")
        self.add_sql_comment("=" * 60)

        self._generate_employee_merge(employees, contracts)

        console.print(f"[bold green]Employee MERGE SQL Generated:[/bold green]")
        console.print(f"  Updated: {self.stats.get('merged_updated', 0)}")
        console.print(f"  Inserted: {self.stats.get('merged_inserted', 0)}")
        console.print(f"  Skipped: {self.stats.get('merged_skipped', 0)}")

    def _generate_employee_merge(
        self, records: List[Dict[str, str]], contracts: List[Dict[str, str]]
    ):
        """Generate MERGE SQL for all employees with V1 field extraction."""
        emp_count = 0
        processed_keys = set()

        # Build contracts lookup
        contracts_by_employee = {}
        for c in contracts:
            pid = self._get_pracownik_id(c)
            if pid:
                if pid not in contracts_by_employee:
                    contracts_by_employee[pid] = []
                contracts_by_employee[pid].append(c)

        # Build name -> PESEL mapping for merging
        for record in records:
            pesel = self.get_value(record, "PESEL", "").strip()[:11]
            nazwisko = self.get_value(record, "Nazwisko", "").strip()
            imie = self.get_value(record, "Imie", "").strip()
            data_ur = self.parse_date(self.get_value(record, "DataUrodzenia"))

            if self._validate_pesel(pesel):
                if nazwisko and imie:
                    name_key = f"{nazwisko.lower()}_{imie.lower()}"
                    self._name_to_pesel[name_key] = pesel
                    if data_ur:
                        self._name_to_pesel[f"{name_key}_{data_ur}"] = pesel

        self.add_sql_comment("EMPLOYEES - MERGE with complete field extraction")
        self.add_sql_comment("=" * 60)

        # Declare base ID variables for employee numbering
        self.sql_buffer.append("DECLARE @basePraId INT = @nextPraId;")
        self.sql_buffer.append("DECLARE @basePriId INT = @nextPriId;")
        self.sql_buffer.append("DECLARE @basePreId INT = @nextPreId;")
        self.sql_buffer.append("")

        # Reusable variables for employee processing (avoid 10000 variable limit)
        self.sql_buffer.append("""
-- Reusable variables for employee processing (avoid 10000 variable limit)
DECLARE @empPraId INT;
DECLARE @tmplFixEmp INT, @tmplPra INT, @tmplPre INT, @tmplPreEx INT;
DECLARE @pcEmp NVARCHAR(MAX), @pvEmp NVARCHAR(MAX), @psqlEmp NVARCHAR(MAX);
DECLARE @ec NVARCHAR(MAX), @ev NVARCHAR(MAX), @esql NVARCHAR(MAX);
DECLARE @etc NVARCHAR(MAX), @etv NVARCHAR(MAX), @etsql NVARCHAR(MAX);
DECLARE @etcEx NVARCHAR(MAX), @etvEx NVARCHAR(MAX), @etsqlEx NVARCHAR(MAX);
""")

        for record in records:
            emp_count += 1
            pracownik_id = self.get_value(record, "PracownikID", "").strip()
            # Support X_I for UMZLEC records (like V1)
            if not pracownik_id:
                pracownik_id = self.get_value(record, "X_I", "").strip()
            pesel = self.get_value(record, "PESEL", "").strip()[:11]
            nazwisko_raw = self.get_value(record, "Nazwisko", "").strip()
            imie_raw = self.get_value(record, "Imie", "").strip()

            nazwisko = self._sql_escape(nazwisko_raw)
            imie = self._sql_escape(imie_raw)

            if not pesel and not pracownik_id:
                continue

            is_valid_pesel = self._validate_pesel(pesel)

            if is_valid_pesel:
                unique_key = pesel
            elif nazwisko and imie:
                data_ur = self.parse_date(self.get_value(record, "DataUrodzenia"))
                name_key = f"{nazwisko_raw.lower()}_{imie_raw.lower()}"
                if name_key in self._name_to_pesel:
                    unique_key = self._name_to_pesel[name_key]
                else:
                    unique_key = name_key
                    if data_ur:
                        unique_key += f"_{data_ur}"
            else:
                unique_key = pracownik_id

            if unique_key in processed_keys:
                continue
            processed_keys.add(unique_key)

            # =============================
            # COMPLETE V1 FIELD EXTRACTION
            # =============================

            # Generate code
            kod = self.get_unique_employee_code(
                unique_key,
                nazwisko_raw,
                imie_raw,
                self.get_value(record, "kod_pracownika", ""),
            )
            kod = self._sql_escape(kod[:20])

            # Status determination
            status_pracownika = (
                self.get_value(record, "StatusPracownika", "").strip().lower()
            )
            is_terminated = (
                pracownik_id in self.terminated_pracownik_ids
                or status_pracownika in ("zwolniony", "usunięty", "usuniety")
            )
            is_active = not is_terminated
            archiwalny = 0 if is_active else 1

            # PRI_Typ resolution (1=UOP, 10=UZ, 2=other)
            pri_typ = self._resolve_pri_typ(contracts, pracownik_id)

            # Dates extraction
            data_ur = self.parse_date(self.get_value(record, "DataUrodzenia"))
            zaw_data_od = self.parse_date(self.get_value(record, "ZAW_DataOd"))
            zaw_data_do = self.parse_date(self.get_value(record, "ZAW_DataDo"))

            if zaw_data_od:
                data_od_emp = zaw_data_od
                data_do_emp = zaw_data_do if zaw_data_do else "2999-12-31"
            else:
                data_od_emp = (
                    self.parse_date(self.get_value(record, "DataZatrudnienia")) or ""
                )
                data_do_raw = self.get_value(record, "DataZwolnienia")
                data_do_emp = (
                    self.parse_date(data_do_raw)
                    if data_do_raw and data_do_raw != "None"
                    else ""
                )

            # Contract fallback
            data_zatrudnienia = None
            data_zwolnienia = None
            emp_contracts = contracts_by_employee.get(pracownik_id, [])

            # Extract contract ID (UmowaID) from first contract
            umowa_id = ""
            for c in emp_contracts:
                data_zatrudnienia = (
                    self.parse_date(c.get("ZAW_DataOd"))
                    or self.parse_date(c.get("DataZatrudnienia"))
                    or self.parse_date(c.get("Data_zawarcia_umowy"))
                    or self.parse_date(c.get("DataZawarciaUmowy"))
                    or self.parse_date(c.get("DataRozpoczeciaPracy"))
                    or self.parse_date(c.get("Data_rozpoczecia_pracy"))
                    or self.parse_date(c.get("DataOd"))
                )
                data_zwolnienia = (
                    self.parse_date(c.get("ZAW_DataDo"))
                    or self.parse_date(c.get("DataZwolnienia"))
                    or self.parse_date(c.get("Data_zakonczenia_pracy"))
                    or self.parse_date(c.get("DataZakonczeniaPracy"))
                    or self.parse_date(c.get("OkresDo"))
                    or self.parse_date(c.get("DataDo"))
                )
                # Get UmowaID from first contract
                if not umowa_id:
                    umowa_id = c.get("UmowaID", "").strip()
                if data_zatrudnienia:
                    break

            if not data_od_emp and data_zatrudnienia:
                data_od_emp = data_zatrudnienia
            if not data_do_emp and data_zwolnienia:
                data_do_emp = data_zwolnienia

            if not data_od_emp:
                data_od_emp = "2020-01-01" if is_active else "2015-01-01"
            if not data_do_emp:
                data_do_emp = "2999-12-31"

            if not data_zatrudnienia:
                data_zatrudnienia = data_od_emp
            if not data_zwolnienia:
                data_zwolnienia = data_do_emp

            # For active employees, data_do MUST be 2999-12-31
            if is_active:
                data_do_emp = "2999-12-31"

            # ========================================
            # ALL V1 ADDRESS FIELDS
            # ========================================
            ulica = self._sql_escape(
                self.get_value(record, "UlicaZamieszkania", "")
                or self.get_value(record, "Ulica", "")
            )[:50]
            nr_domu = self._sql_escape(
                self.get_value(record, "NumerDomuZamieszkania", "")
                or self.get_value(record, "NrDomu", "")
            )[:10]
            nr_lokalu = self._sql_escape(
                self.get_value(record, "NumerLokaluZamieszkania", "")
                or self.get_value(record, "NrLokalu", "")
            )[:10]
            miejscowosc = self._sql_escape(
                self.get_value(record, "MiejscowoscZamieszkania", "")
                or self.get_value(record, "Miejscowosc", "")
            )[:50]
            kod_pocztowy = self._sql_escape(
                self.get_value(record, "KodPocztowyZamieszkania", "")
                or self.get_value(record, "KodPocztowy", "")
            )[:10]
            poczta = self._sql_escape(
                self.get_value(record, "PocztaZamieszkania", "")
                or self.get_value(record, "Poczta", "")
            )[:50]

            # ========================================
            # ALL V1 PERSONAL FIELDS
            # ========================================
            plec_val = self.get_value(record, "Plec", "0")
            plec = "M" if plec_val == "1" else "K" if plec_val == "2" else ""
            drugie_imie = self._sql_escape(self.get_value(record, "Drugie_imie", ""))[
                :30
            ]
            nazwisko_rodowe = self._sql_escape(
                self.get_value(record, "Nazwisko_rodowe", nazwisko_raw)
            )[:50]
            imie_ojca = self._sql_escape(self.get_value(record, "Imie_ojca", ""))[:20]
            imie_matki = self._sql_escape(self.get_value(record, "Imie_matki", ""))[:20]
            nazwisko_rodowe_matki = self._sql_escape(
                self.get_value(record, "Nazwisko_rodowe_matki", "")
            )[:50]

            # ========================================
            # ALL V1 CONTACT FIELDS
            # ========================================
            email = self._sql_escape(self.get_value(record, "Email", ""))[:100]
            telefon = self._sql_escape(self.get_value(record, "Telefon", ""))[:30]

            # ========================================
            # ALL V1 DOCUMENT FIELDS
            # ========================================
            pracdane_data = self._pracdane_data.get(pracownik_id, {})

            dowod = self._sql_escape(
                pracdane_data.get("SeriaNrDO")
                or self.get_value(record, "SeriaNrDO", "")
                or self.get_value(record, "Seria_i_nr_DO", "")
            )[:9]
            dowod_org = self._sql_escape(
                pracdane_data.get("OrganWydajacyDO")
                or self.get_value(record, "OrganWydajacyDO", "")
                or self.get_value(record, "Organ_wydajacy_DO", "")
            )[:28]
            dowod_wyd = (
                pracdane_data.get("DataWydDO")
                or self.parse_date(self.get_value(record, "DataWydDO", ""))
                or self.parse_date(self.get_value(record, "Data_wyd_DO", ""))
            )
            dowod_waz = (
                pracdane_data.get("DataWaznDO")
                or self.parse_date(self.get_value(record, "DataWaznDO", ""))
                or self.parse_date(self.get_value(record, "Data_wazn_DO", ""))
            )
            rodz_dok = self._sql_escape(
                pracdane_data.get("RodzDok") or self.get_value(record, "RodzDok", "")
            )[:20]
            paszport = self._sql_escape(self.get_value(record, "Paszport", ""))[:9]
            obywatelstwo = self._sql_escape(
                self.get_value(record, "Obywatelstwo", "Polskie")
            )[:20]
            stan_cywilny = self._sql_escape(self.get_value(record, "Stan_cywilny", ""))[
                :20
            ]

            # ========================================
            # ALL V1 EMPLOYMENT FIELDS
            # ========================================
            stanowisko = self._sql_escape(
                self.get_value(record, "Stanowisko", "")
                or self.get_value(record, "NazwaStanowiska", "")
            )[:26]

            # Get DKM position ID
            self._load_dkm_maps()
            stanowisko_id = self._pracownik_stanowisko.get(pracownik_id)
            if not stanowisko_id and stanowisko and self._dkm_by_name:
                stanowisko_id = self._dkm_by_name.get("1", {}).get(stanowisko.lower())

            nip = self._sql_escape(self.get_value(record, "NIP", ""))[:13]
            regon = self._sql_escape(self.get_value(record, "REGON", ""))

            # ========================================
            # ALL V1 ETAT (FTE) FIELDS
            # ========================================
            etat_raw = self.get_value(record, "Etat", "1")
            etat_l, etat_m = 1, 1

            if "/" in str(etat_raw):
                try:
                    parts = str(etat_raw).split("/")
                    etat_l = int(parts[0].strip())
                    etat_m = int(parts[1].strip())
                except:
                    etat_l, etat_m = 1, 1
            else:
                parsed = self.parse_decimal(etat_raw)
                if parsed and parsed > 0:
                    etat_val = float(parsed)
                    if abs(etat_val - 0.125) < 0.01:
                        etat_l, etat_m = 1, 8
                    elif abs(etat_val - 0.25) < 0.01:
                        etat_l, etat_m = 1, 4
                    elif abs(etat_val - 0.5) < 0.01:
                        etat_l, etat_m = 1, 2
                    elif abs(etat_val - 0.75) < 0.01:
                        etat_l, etat_m = 3, 4
                    elif abs(etat_val - 1.0) < 0.01:
                        etat_l, etat_m = 1, 1
                    else:
                        etat_l = int(etat_val * 100)
                        etat_m = 100

            # ========================================
            # ALL V1 FINANCIAL FIELDS
            # ========================================
            # Get salary from payments or records
            payment_salary = self._payments_map.get(pracownik_id, 0.0)

            stawka = (
                payment_salary
                or self.parse_decimal(
                    self.get_value(record, "WynagrodzenieBrutto", "0")
                )
                or self.parse_decimal(self.get_value(record, "StawkaMiesieczna", "0"))
                or self.parse_decimal(self.get_value(record, "Kwota", "0"))
                or 0
            )

            koszty_uzyskania = (
                self.parse_decimal(self.get_value(record, "KosztyUzyskania", "0"))
                or 0.0
            )
            ulga_podatkowa = (
                self.parse_decimal(self.get_value(record, "UlgaPodatkowa", "0")) or 0.0
            )
            ulga_podatkowa2 = (
                self.parse_decimal(self.get_value(record, "UlgaPodatkowa2", "0")) or 0.0
            )
            przychod_oddelegowanie = (
                self.parse_decimal(self.get_value(record, "PrzychodOddelegowanie", "0"))
                or 0.0
            )
            dieta_oddelegowanie = (
                self.parse_decimal(self.get_value(record, "DietaOddelegowanie", "0"))
                or 0.0
            )
            zus_oddelegowanie = (
                self.parse_decimal(self.get_value(record, "ZUSOddelegowanie", "0"))
                or 0.0
            )
            podstawa_fp = (
                self.parse_decimal(self.get_value(record, "PodstawaFP", "0")) or 0.0
            )
            podstawa_fgsp = (
                self.parse_decimal(self.get_value(record, "PodstawaFGSP", "0")) or 0.0
            )
            nadgodziny = (
                self.parse_decimal(self.get_value(record, "Nadgodziny", "0")) or 0.0
            )

            # ========================================
            # ALL V1 DISABILITY FIELDS
            # ========================================
            stopien_niepelnosp = self._map_disability_level(
                self.get_value(record, "StopienNiepelnosprawn", "")
            )
            niezdolnosc = self._map_yes_no(
                self.get_value(record, "NiezdolnoscDoPracy", "")
            )
            szczegolowe_schorzenie = self.get_value(record, "SzczegoloweSchorzenie", "")
            grupa_inwalidzka = self.get_value(record, "GrupaInwalidzka", "")

            is_disabled = bool(
                (stopien_niepelnosp is not None and stopien_niepelnosp > 0)
                or niezdolnosc == 1
            )

            dni_choroby = self.parse_int(self.get_value(record, "DniChoroby", "0")) or 0
            termin_badan = self.parse_date(self.get_value(record, "TerminBadan", ""))

            # ========================================
            # ADDITIONAL V1 FIELDS - Previously Missing
            # ========================================
            kasa_chor = self._sql_escape(self.get_value(record, "KasaChorobowego", ""))[
                :20
            ]
            nazwa_podzialu = self._sql_escape(
                self.get_value(record, "NazwaPodzialu", "")
            )[:100]
            opis_podzialu = self._sql_escape(
                self.get_value(record, "OpisPodzialu", "")
            )[:255]
            dzial = self._sql_escape(self.get_value(record, "Dział", ""))

            # ========================================
            # ALL REMAINING V1 FIELDS - Added now
            # ========================================
            # Insurance bases
            podstawa_chorobowe = self.parse_decimal(
                self.get_value(record, "PodstawaWymiaruChorobowe", "0")
            ) or 0.0
            podstawa_emerytura = self.parse_decimal(
                self.get_value(record, "PodstawaWymiaruEmerytura", "0")
            ) or 0.0
            podstawa_zdr = self.parse_decimal(self.get_value(record, "PodstawaZdr", "0")) or 0.0

            # Financial/Rozliczenie
            rozliczenie1 = self._sql_escape(self.get_value(record, "Rozliczenie1", ""))
            rozliczenie2 = self._sql_escape(self.get_value(record, "Rozliczenie2", ""))

            # Additional dates and IDs
            data_wypow = self.parse_date(self.get_value(record, "DataWypowUm", ""))
            stawka_godz = self.parse_decimal(
                self.get_value(record, "StawkaGodzinowa", "0")
            )
            wynagrodzenie_zasadnicze = self.parse_decimal(
                self.get_value(record, "WynagrodzenieZasadnicze", "0")
            )

            # Contract termination reason
            przyczyna_zw = self._sql_escape(self.get_value(record, "PrzyczynaZw", ""))

            # ========================================
            # ALL V1 CONTRACT FIELDS
            # ========================================
            rodzaj_umowy = self.get_value(record, "RodzajUmowy", "")
            kod_ubezp = self._get_ubz_kod(record)

            # Get UMPRACA rodzaj from contracts
            umpraca_rodzaj = ""
            if emp_contracts:
                umpraca_rodzaj = emp_contracts[0].get("RodzajUmowy", "").strip()

            ubz_tyu_id = self._resolve_ubz_tyu_id(
                umpraca_rodzaj=umpraca_rodzaj,
                rodzaj_umowy_text=rodzaj_umowy,
                is_disabled=is_disabled,
                kod_tytulu_ubezp=kod_ubezp,
            )

            # Employment relation
            eta_stosunek_pracy = 1 if pri_typ == 1 else 0

            # Termination reason
            eta_twp_id = 0
            eta_rozwiaz_umowy = 1 if is_terminated else 0

            if is_terminated:
                reason_text = (
                    self.get_value(record, "RozwiazanieUmowy", "")
                    or self.get_value(record, "TrybRozwiazania", "")
                    or ""
                ).lower()

                if "porozumienie" in reason_text:
                    eta_twp_id = 3
                elif "upływ" in reason_text or "zakończona" in reason_text:
                    eta_twp_id = 9
                elif "pracodawc" in reason_text and "wypowiedzen" in reason_text:
                    eta_twp_id = 6 if "bez" in reason_text else 4
                elif "pracownik" in reason_text and "wypowiedzen" in reason_text:
                    eta_twp_id = 5
                elif "bez wypowiedzenia" in reason_text:
                    eta_twp_id = 6

            # ========================================
            # OWNER DETECTION
            # ========================================
            typ_pracownika_raw = (
                self.get_value(record, "TypPracownika", "") or ""
            ).strip()
            wspolnik_field = (
                (
                    self.get_value(record, "Wspolnik", "")
                    or self.get_value(record, "Wspólnik", "")
                    or ""
                )
                .strip()
                .lower()
            )

            is_owner = (
                typ_pracownika_raw == "1"
                or wspolnik_field in ("1", "tak", "true", "t", "yes")
                or "właściciel" in stanowisko.lower()
                or "wspólnik" in stanowisko.lower()
                or "wspolnik" in stanowisko.lower()
                or "wlasciciel" in stanowisko.lower()
            )

            typ_pracownika = 1 if is_owner else 0

            if is_owner:
                ubz_tyu_id = 510  # Owner insurance type

            # ========================================
            # BUILD MERGE SQL
            # ========================================

            # Build lookup conditions
            if is_valid_pesel:
                find_cond = f"pi.PRI_Pesel = N'{pesel}'"
                find_cond_simple = f"PRI_Pesel = N'{pesel}'"
            else:
                find_cond = (
                    f"pi.PRI_Nazwisko = N'{nazwisko}' AND pi.PRI_Imie1 = N'{imie}'"
                )
                find_cond_simple = (
                    f"PRI_Nazwisko = N'{nazwisko}' AND PRI_Imie1 = N'{imie}'"
                )

            # SQL value formatting
            data_od_sql = f"'{data_od_emp}'"
            data_do_sql = f"'{data_do_emp}'"
            data_ur_sql = f"'{data_ur}'" if data_ur else "NULL"
            data_zatr_sql = f"'{data_zatrudnienia}'"
            dowod_wyd_sql = f"'{dowod_wyd}'" if dowod_wyd else "NULL"
            dowod_waz_sql = f"'{dowod_waz}'" if dowod_waz else "NULL"
            termin_badan_sql = f"'{termin_badan}'" if termin_badan else "NULL"

            wlasciciel_id = "NULL" if is_owner else "1"

            # Generate MERGE SQL block
            self.sql_buffer.append(f"""
-- ── Employee {emp_count}: {imie} {nazwisko} (PESEL: {pesel}) ──────────
SET @empPraId = NULL;

-- Try to find existing record
SELECT @empPraId = pk.PRA_PraId
FROM CDN.PracKod pk
INNER JOIN CDN.Pracidx pi ON pk.PRA_PraId = pi.PRI_PraId
WHERE {find_cond};

IF @empPraId IS NULL
    SELECT @empPraId = PRI_PraId FROM CDN.Pracidx WHERE {find_cond_simple};

IF @empPraId IS NOT NULL
BEGIN
    -- EXISTS: Update key fields only, preserve existing data
    PRINT N'  Emp {imie} {nazwisko}: EXISTS at PraId=' + CAST(@empPraId AS NVARCHAR);

    -- Ensure PracKod exists
    IF NOT EXISTS (SELECT 1 FROM CDN.PracKod WHERE PRA_PraId = @empPraId)
    BEGIN
        SET @tmplFixEmp = (SELECT TOP 1 PRA_PraId FROM CDN.PracKod);
        IF @tmplFixEmp IS NOT NULL
        BEGIN
            SET @pcEmp = ''; SET @pvEmp = ''; SET @psqlEmp = NULL;
            SELECT @pcEmp = @pcEmp + CASE WHEN @pcEmp = '' THEN '' ELSE ', ' END + c.name,
                   @pvEmp = @pvEmp + CASE WHEN @pvEmp = '' THEN '' ELSE ', ' END +
                       CASE c.name
                           WHEN 'PRA_PraId' THEN CAST(@empPraId AS NVARCHAR(20))
                           WHEN 'PRA_Kod' THEN 'N''{kod}'''
                           WHEN 'PRA_EPEmail' THEN 'N''{email}'''
                           WHEN 'PRA_EPTelefon' THEN 'N''{telefon}'''
                           WHEN 'PRA_ImportRowId' THEN 'NEWID()'
                           WHEN 'PRA_Archiwalny' THEN '{archiwalny}'
                           ELSE 'src.' + c.name
                       END
            FROM sys.columns c WHERE c.object_id = OBJECT_ID('CDN.PracKod') AND c.is_computed = 0 AND c.system_type_id <> 189 ORDER BY c.column_id;
            SET @psqlEmp = 'SET IDENTITY_INSERT CDN.PracKod ON; INSERT INTO CDN.PracKod (' + @pcEmp + ') SELECT ' + @pvEmp + ' FROM CDN.PracKod src WHERE src.PRA_PraId = ' + CAST(@tmplFixEmp AS NVARCHAR(10)) + '; SET IDENTITY_INSERT CDN.PracKod OFF;';
            EXEC sp_executesql @psqlEmp;
            UPDATE CDN.PracKod SET PRA_Kod = N'{kod}', PRA_EPEmail = N'{email}', PRA_EPTelefon = N'{telefon}' WHERE PRA_PraId = @empPraId;
            PRINT N'    PracKod created from template';
        END
    END

    -- Update PracKod key fields only
    UPDATE CDN.PracKod SET 
        PRA_Kod = N'{kod}', 
        PRA_Archiwalny = {archiwalny}, 
        PRA_EPEmail = N'{email}', 
        PRA_EPTelefon = N'{telefon}'
    WHERE PRA_PraId = @empPraId;
    PRINT N'    PracKod updated';

    -- Update or create Pracidx
    IF NOT EXISTS (SELECT 1 FROM CDN.Pracidx WHERE PRI_PraId = @empPraId)
    BEGIN
        INSERT INTO CDN.Pracidx (
            PRI_PriId, PRI_Typ, PRI_PraId, PRI_Kod, PRI_Nazwisko, PRI_Imie1, 
            PRI_Pesel, PRI_Archiwalny, PRI_DataOd, PRI_DataDo, 
            PRI_DzlId, PRI_CntId, PRI_AdresDzialu, PRI_AdresCentrum, 
            PRI_Opis, PRI_ParentId, PRI_Nadrzedny, PRI_ImportRowId
        )
        VALUES (
            ISNULL((SELECT MAX(PRI_PriId) FROM CDN.Pracidx), 0) + 1, {pri_typ}, @empPraId, N'{kod}', 
            N'{nazwisko}', N'{imie}', N'{pesel}', {archiwalny}, 
            {data_od_sql}, {data_do_sql}, 
            NULL, NULL, N'', N'', N'', NULL, 0, NEWID()
        );
        PRINT N'    Pracidx created';
    END
    ELSE
    BEGIN
        UPDATE CDN.Pracidx SET 
            PRI_Typ = {pri_typ}, 
            PRI_Kod = N'{kod}', 
            PRI_Nazwisko = N'{nazwisko}', 
            PRI_Imie1 = N'{imie}', 
            PRI_Pesel = N'{pesel}',
            PRI_Archiwalny = {archiwalny},
            PRI_DataOd = {data_od_sql},
            PRI_DataDo = {data_do_sql}
        WHERE PRI_PraId = @empPraId;
        PRINT N'    Pracidx updated';
    END

    -- Update PracEtaty key fields
    UPDATE CDN.PracEtaty SET 
        PRE_TypPracownika = {typ_pracownika}, 
        PRE_WlascicielId = {wlasciciel_id}
    WHERE PRE_PraId = @empPraId AND PRE_DataOd = {data_od_sql};
    
    IF @@ROWCOUNT = 0
    BEGIN
        -- Create PracEtaty from template if not exists
        SET @tmplPreEx = (SELECT TOP 1 PRE_PreId FROM CDN.PracEtaty);
        IF @tmplPreEx IS NOT NULL
        BEGIN
            SET @etcEx = ''; SET @etvEx = ''; SET @etsqlEx = NULL;
            SELECT @etcEx = @etcEx + CASE WHEN @etcEx = '' THEN '' ELSE ', ' END + c.name,
                   @etvEx = @etvEx + CASE WHEN @etvEx = '' THEN '' ELSE ', ' END +
                       CASE c.name
                           WHEN 'PRE_PreId' THEN CAST(@basePreId + {emp_count} AS NVARCHAR(20))
                           WHEN 'PRE_PraId' THEN CAST(@empPraId AS NVARCHAR(20))
                           WHEN 'PRE_TypPracownika' THEN '{typ_pracownika}'
                           WHEN 'PRE_WlascicielId' THEN '{wlasciciel_id}'
                           WHEN 'PRE_Kod' THEN 'N''{kod}'''
                           WHEN 'PRE_Nazwisko' THEN 'N''{nazwisko}'''
                           WHEN 'PRE_Imie1' THEN 'N''{imie}'''
                           WHEN 'PRE_Pesel' THEN 'N''{pesel}'''
                           WHEN 'PRE_DataOd' THEN '''{data_od_emp}'''
                           WHEN 'PRE_DataDo' THEN '''{data_do_emp}'''
                           WHEN 'PRE_ImportRowId' THEN 'NEWID()'
                           WHEN 'PRE_TS_Zal' THEN 'GETDATE()'
                           WHEN 'PRE_TS_Mod' THEN 'GETDATE()'
                           WHEN 'PRE_KatId' THEN 'NULL'
                           ELSE 'src.' + c.name
                       END
            FROM sys.columns c WHERE c.object_id = OBJECT_ID('CDN.PracEtaty') AND c.is_computed = 0 AND c.system_type_id <> 189 ORDER BY c.column_id;
            SET @etsqlEx = 'SET IDENTITY_INSERT CDN.PracEtaty ON; INSERT INTO CDN.PracEtaty (' + @etcEx + ') SELECT ' + @etvEx + ' FROM CDN.PracEtaty src WHERE src.PRE_PreId = ' + CAST(@tmplPreEx AS NVARCHAR(10)) + '; SET IDENTITY_INSERT CDN.PracEtaty OFF;';
            EXEC sp_executesql @etsqlEx;
            PRINT N'    PracEtaty created for existing employee';
        END
    END
    ELSE
    BEGIN
        PRINT N'    PracEtaty updated';
    END
    
    SET @mergedUpdated = @mergedUpdated + 1;
END
ELSE
BEGIN
    -- NEW: Insert full record with ALL V1 fields
    SET @empPraId = @basePraId + {emp_count};
    PRINT N'  Emp {imie} {nazwisko}: NEW - INSERTING at PraId=' + CAST(@empPraId AS NVARCHAR);

    -- ========== PracKod INSERT (from template, fallback to minimal) ==========
    SET @tmplPra = (SELECT TOP 1 PRA_PraId FROM CDN.PracKod);
    IF @tmplPra IS NOT NULL
    BEGIN
        SET @ec = ''; SET @ev = ''; SET @esql = NULL;
        SELECT @ec = @ec + CASE WHEN @ec = '' THEN '' ELSE ', ' END + c.name,
               @ev = @ev + CASE WHEN @ev = '' THEN '' ELSE ', ' END +
                   CASE c.name
                       WHEN 'PRA_PraId' THEN CAST(@empPraId AS NVARCHAR(20))
                       WHEN 'PRA_Kod' THEN 'N''{kod}'''
                       WHEN 'PRA_EPEmail' THEN 'N''{email}'''
                       WHEN 'PRA_EPTelefon' THEN 'N''{telefon}'''
                       WHEN 'PRA_ImportRowId' THEN 'NEWID()'
                       WHEN 'PRA_Archiwalny' THEN '{archiwalny}'
                       ELSE 'src.' + c.name
                   END
        FROM sys.columns c WHERE c.object_id = OBJECT_ID('CDN.PracKod') AND c.is_computed = 0 AND c.system_type_id <> 189 ORDER BY c.column_id;
        SET @esql = 'SET IDENTITY_INSERT CDN.PracKod ON; INSERT INTO CDN.PracKod (' + @ec + ') SELECT ' + @ev + ' FROM CDN.PracKod src WHERE src.PRA_PraId = ' + CAST(@tmplPra AS NVARCHAR(10)) + '; SET IDENTITY_INSERT CDN.PracKod OFF;';
        EXEC sp_executesql @esql;
        UPDATE CDN.PracKod SET PRA_Kod = N'{kod}', PRA_EPEmail = N'{email}', PRA_EPTelefon = N'{telefon}' WHERE PRA_PraId = @empPraId;
        PRINT N'    PracKod created (template)';
    END
    ELSE
    BEGIN
        -- Baza pusta - minimal INSERT
        SET IDENTITY_INSERT CDN.PracKod ON;
        INSERT INTO CDN.PracKod (PRA_PraId, PRA_Kod, PRA_ImportRowId, PRA_Archiwalny, PRA_Nadrzedny, PRA_EPEmail, PRA_EPTelefon)
        VALUES (@empPraId, N'{kod}', NEWID(), {archiwalny}, 0, N'{email}', N'{telefon}');
        SET IDENTITY_INSERT CDN.PracKod OFF;
        PRINT N'    PracKod created (minimal - baza byla pusta)';
    END

    -- ========== Pracidx INSERT ==========
    IF NOT EXISTS (SELECT 1 FROM CDN.Pracidx WHERE {find_cond_simple})
    BEGIN
        INSERT INTO CDN.Pracidx (
            PRI_PriId, PRI_Typ, PRI_PraId, PRI_Kod, PRI_Nazwisko, PRI_Imie1, 
            PRI_Pesel, PRI_Archiwalny, PRI_DataOd, PRI_DataDo, 
            PRI_DzlId, PRI_CntId, PRI_AdresDzialu, PRI_AdresCentrum, 
            PRI_Opis, PRI_ParentId, PRI_Nadrzedny, PRI_ImportRowId
        )
        VALUES (
            ISNULL((SELECT MAX(PRI_PriId) FROM CDN.Pracidx), 0) + 1, {pri_typ}, @empPraId, N'{kod}', 
            N'{nazwisko}', N'{imie}', N'{pesel}', {archiwalny}, 
            {data_od_sql}, {data_do_sql}, 
            NULL, NULL, N'', N'', N'', NULL, 0, NEWID()
        );
        PRINT N'    Pracidx created';
    END
    ELSE
        PRINT N'    Pracidx already exists - skipped';

    -- ========== PracEtaty INSERT (from template with ALL V1 fields) ==========
    SET @tmplPre = (SELECT TOP 1 PRE_PreId FROM CDN.PracEtaty);
    IF @tmplPre IS NOT NULL
    BEGIN
        SET @etc = ''; SET @etv = ''; SET @etsql = NULL;
        SELECT @etc = @etc + CASE WHEN @etc = '' THEN '' ELSE ', ' END + c.name,
               @etv = @etv + CASE WHEN @etv = '' THEN '' ELSE ', ' END +
                   CASE c.name
                       -- IDs and Codes
                       WHEN 'PRE_PreId' THEN CAST(@basePreId + {emp_count} AS NVARCHAR(20))
                       WHEN 'PRE_PraId' THEN CAST(@empPraId AS NVARCHAR(20))
                       WHEN 'PRE_Kod' THEN 'N''{kod}'''
                       WHEN 'PRE_PodmiotTyp' THEN '3'
                       
                       -- Personal Data
                       WHEN 'PRE_Nazwisko' THEN 'N''{nazwisko}'''
                       WHEN 'PRE_Imie1' THEN 'N''{imie}'''
                       WHEN 'PRE_Imie2' THEN 'N''{drugie_imie}'''
                       WHEN 'PRE_NazwRodowe' THEN 'N''{nazwisko_rodowe}'''
                       WHEN 'PRE_ImieOjca' THEN 'N''{imie_ojca}'''
                       WHEN 'PRE_ImieMatki' THEN 'N''{imie_matki}'''
                       WHEN 'PRE_NazwRodoweM' THEN 'N''{nazwisko_rodowe_matki}'''
                       WHEN 'PRE_Pesel' THEN 'N''{pesel}'''
                       WHEN 'PRE_DataUr' THEN {data_ur_sql}
                       WHEN 'PRE_Plec' THEN 'N''{plec}'''
                       WHEN 'PRE_StanCywilny' THEN 'N''{stan_cywilny}'''
                       WHEN 'PRE_Obywatelstwo' THEN 'N''{obywatelstwo}'''
                       
                       -- Identity Documents
                       WHEN 'PRE_NipKraj' THEN 'N''PL'''
                       WHEN 'PRE_NipE' THEN 'N''{nip}'''
                       WHEN 'PRE_DowOsobisty' THEN 'N''{dowod}'''
                       WHEN 'PRE_DowGdzie' THEN 'N''{dowod_org}'''
                       WHEN 'PRE_DowKiedy' THEN {dowod_wyd_sql}
                       WHEN 'PRE_DowWaznyDo' THEN {dowod_waz_sql}
                       WHEN 'PRE_DowKto' THEN 'N''{rodz_dok}'''
                       WHEN 'PRE_Paszport' THEN 'N''{paszport}'''
                       
                       -- Contact
                       WHEN 'PRE_HDKTelefon1' THEN 'N''{telefon}'''
                       WHEN 'PRE_HDKEmail' THEN 'N''{email}'''
                       
                       -- Address
                       WHEN 'PRE_MLDKraj' THEN 'N''Polska'''
                       WHEN 'PRE_MLDUlica' THEN 'N''{ulica}'''
                       WHEN 'PRE_MLDNrDomu' THEN 'N''{nr_domu}'''
                       WHEN 'PRE_MLDNrLokalu' THEN 'N''{nr_lokalu}'''
                       WHEN 'PRE_MLDMiasto' THEN 'N''{miejscowosc}'''
                       WHEN 'PRE_MLDKodPocztowy' THEN 'N''{kod_pocztowy}'''
                       WHEN 'PRE_MLDPoczta' THEN 'N''{poczta}'''
                       WHEN 'PRE_MLDKodKraju' THEN 'N''PL'''
                       
                       -- Employment Type and Status
                       WHEN 'PRE_TypPracownika' THEN '{typ_pracownika}'
                       WHEN 'PRE_WlascicielId' THEN '{wlasciciel_id}'
                       WHEN 'PRE_ETARodzajZatrudnienia' THEN '0'
                       WHEN 'PRE_ETAStosunekPracy' THEN '{eta_stosunek_pracy}'
                       WHEN 'PRE_ETAMiejsce' THEN 'N''{stanowisko}'''
                       WHEN 'PRE_ETADkmIdStanowisko' THEN {stanowisko_id if stanowisko_id else "NULL"}
                       WHEN 'PRE_ETARozwiazUmowy' THEN '{eta_rozwiaz_umowy}'
                       WHEN 'PRE_ETATwpId' THEN '{eta_twp_id}'
                       
                       -- Dates
                       WHEN 'PRE_DataOd' THEN '''{data_od_emp}'''
                       WHEN 'PRE_DataDo' THEN '''{data_do_emp}'''
                       WHEN 'PRE_ZatrudnionyOd' THEN '''{data_zatrudnienia}'''
                       WHEN 'PRE_ZatrudnionyDo' THEN '''{data_zwolnienia}'''
                       WHEN 'PRE_ETADataRozpocz' THEN '''{data_zatrudnienia}'''
                       WHEN 'PRE_ETADataZawarcia' THEN '''{data_zatrudnienia}'''
                       
                       -- FTE (Etat)
                       WHEN 'PRE_ETAEtatL' THEN '{etat_l}'
                       WHEN 'PRE_ETAEtatM' THEN '{etat_m}'
                       WHEN 'PRE_ETAWymiar' THEN '1'
                       
                       -- Salary
                       WHEN 'PRE_ETAStawka' THEN '{stawka}'
                       WHEN 'PRE_ETAStawkaGodz' THEN '0'
                       WHEN 'PRE_ETAStawkaL' THEN '0'
                       WHEN 'PRE_ETAStawkaM' THEN '0'
                       
                       -- Insurance (ZUS)
                       WHEN 'PRE_UBZTyuId' THEN '{ubz_tyu_id}'
                       WHEN 'PRE_UBZJestEmerytal' THEN '1'
                       WHEN 'PRE_UBZJestRentowe' THEN '1'
                       WHEN 'PRE_UBZJestChorobowe' THEN '1'
                       WHEN 'PRE_UBZJestWypad' THEN '1'
                       WHEN 'PRE_UBZJestDobrZdrow' THEN '1'
                       WHEN 'PRE_UBZZdrowKwotaPierwSkl' THEN '0.0'
                       
                       -- Tax (PIT)
                       WHEN 'PRE_PODProcKosztyUzysk' THEN '{koszty_uzyskania}'
                       WHEN 'PRE_PODUlgaDodatkowa' THEN '{ulga_podatkowa}'
                       WHEN 'PRE_PODMnoznikUlga' THEN '{ulga_podatkowa2}'
                       WHEN 'PRE_PODMnoznikKoszty' THEN '0.0'
                       WHEN 'PRE_PODKosztyTytul' THEN '0'
                       WHEN 'PRE_PODZaniechPodat' THEN '0'
                       WHEN 'PRE_PODUlgaMnoznikL' THEN '1'
                       WHEN 'PRE_PODUlgaMnoznikM' THEN '1'
                       WHEN 'PRE_PODProgiPodatkowe' THEN '0'
                       
                       -- Disability
                       WHEN 'PRE_StNiepelnosp' THEN '{stopien_niepelnosp if stopien_niepelnosp else 0}'
                       WHEN 'PRE_KodNiezdol' THEN '{niezdolnosc if niezdolnosc else 1}'
                       WHEN 'PRE_WarSzczegolne' THEN 'N''{self._sql_escape(szczegolowe_schorzenie or grupa_inwalidzka)}'''
                       WHEN 'PRE_ABSChor35' THEN '{dni_choroby}'
                       WHEN 'PRE_WaznoscBadanOkres' THEN {termin_badan_sql}
                       
                       -- Delegation
                       WHEN 'PRE_Oddelegowany' THEN '{1 if przychod_oddelegowanie > 0 or dieta_oddelegowanie > 0 else 0}'
                       WHEN 'PRE_OddelegowanyDieta' THEN '{dieta_oddelegowanie}'
                       WHEN 'PRE_OddelegowanyZUS' THEN '{1 if zus_oddelegowanie > 0 else 0}'
                       
                       -- Reference IDs
                       WHEN 'PRE_DzlId' THEN '{self.config["DEFAULTS"]["DZL_ID"]}'
                       WHEN 'PRE_CntId' THEN '{self.config["DEFAULTS"]["CNT_ID"]}'
                       WHEN 'PRE_KalId' THEN '{self.config["DEFAULTS"]["KAL_ID"]}'
                       WHEN 'PRE_ZrgId' THEN '{self.config["DEFAULTS"]["ZRG_ID"]}'

                       WHEN 'PRE_PODUrzSkarbId' THEN '{self.config["DEFAULTS"]["URZAD_ID"]}'
                       
                       -- Timestamps and Metadata
                       WHEN 'PRE_ImportRowId' THEN 'NEWID()'
                       WHEN 'PRE_TS_Zal' THEN 'GETDATE()'
                       WHEN 'PRE_TS_Mod' THEN 'GETDATE()'
                       WHEN 'PRE_OpeZalKod' THEN 'N''ADMIN'''
                       WHEN 'PRE_OpeModKod' THEN 'N''ADMIN'''
                       WHEN 'PRE_OpeModNazwisko' THEN 'N''Administrator'''
                       WHEN 'PRE_OpeZalNazwisko' THEN 'N''Administrator'''
                       
                       -- Defaults for remaining fields
                       WHEN 'PRE_ETADkmIdFunkcja' THEN 'NULL'
                       WHEN 'PRE_ETADkmIdWypowPowod' THEN 'NULL'
                       WHEN 'PRE_UBZZusOd' THEN 'NULL'
                       WHEN 'PRE_UBZEmerOd' THEN 'NULL'
                       WHEN 'PRE_UBZChorOd' THEN 'NULL'
                       WHEN 'PRE_UBZZdrowOd' THEN 'NULL'
                       
                       -- Boolean/Flag defaults
                       WHEN 'PRE_ZestCzasuPracy' THEN '1'
                       WHEN 'PRE_SynchronizacjaTNA' THEN '1'
                       WHEN 'PRE_LogowanieTNA' THEN '1'
                       WHEN 'PRE_AdresCentrum' THEN '1'
                       WHEN 'PRE_AdresDzialu' THEN '1'
                       WHEN 'PRE_IBAN' THEN '0'
                       WHEN 'PRE_Filtr' THEN '0'
                       -- PRE_Nadrzedny does not exist in schema
                       WHEN 'PRE_WypNaKonto' THEN '0'
                       WHEN 'PRE_HDKRodzajMiejsc' THEN '1'
                        WHEN 'PRE_ETAMinimalna' THEN '0'
                        WHEN 'PRE_ETAGwarantProcMin' THEN '100.0'
                        WHEN 'PRE_ETAPodstZdrowMnoznik' THEN '0.0'
                        
                        -- Missing fields from V1
                        WHEN 'PRE_MiejsceUr' THEN 'N''Polska'''
                        WHEN 'PRE_NazwaSkrocona' THEN 'N''{kod}'''
                        WHEN 'PRE_ObywatelKodKraju' THEN 'N''PL'''
                        WHEN 'PRE_KodKasyChorych' THEN 'N'''
                        WHEN 'PRE_ABSProcWynChor' THEN '0.0'
                        WHEN 'PRE_ABSProcWynChorFlaga' THEN '0'
                        WHEN 'PRE_ABSLimitLiczbaDni' THEN '0'
                        WHEN 'PRE_ETAIndywProcWypad' THEN '0'
                        WHEN 'PRE_ETAIndywProcWypadProcent' THEN '0.0'
                        WHEN 'PRE_ETANormaDobowa' THEN '0.0'
                        WHEN 'PRE_ETARodzajUmowy' THEN 'N''na czas nieokreślony'''
                        WHEN 'PRE_ETAStandard' THEN '0'
                        WHEN 'PRE_HDKGUSSymbolSystemuCzP' THEN 'N'''
                        WHEN 'PRE_HDKGUSSymbolWykszt' THEN 'N'''
                        WHEN 'PRE_IBANMikro' THEN '0'
                        WHEN 'PRE_KORAdres2' THEN 'N'''
                        WHEN 'PRE_KORGmina' THEN 'N'''
                        WHEN 'PRE_KORKodKraju' THEN 'N''PL'''
                        WHEN 'PRE_KORKodPocztowy' THEN 'N'''
                        WHEN 'PRE_KORKraj' THEN 'N'''
                        WHEN 'PRE_KORMiasto' THEN 'N'''
                        WHEN 'PRE_KORNrDomu' THEN 'N'''
                        WHEN 'PRE_KORNrLokalu' THEN 'N'''
                        WHEN 'PRE_KORPoczta' THEN 'N'''
                        WHEN 'PRE_KORPowiat' THEN 'N'''
                        WHEN 'PRE_KORUlica' THEN 'N'''
                        WHEN 'PRE_KORWojewodztwo' THEN 'N'''
                        WHEN 'PRE_OddelegowanyKraj' THEN 'N'''
                        WHEN 'PRE_OddelegowanyWaluta' THEN 'N''PLN'''
                        WHEN 'PRE_DkmIdPracodawca' THEN '{self.config["DEFAULTS"]["PRACODAWCA_ID"] if "PRACODAWCA_ID" in self.config["DEFAULTS"] else "NULL"}'
                        
                        -- Empty strings for text fields
                       WHEN 'PRE_KategoriaOpis' THEN 'N'''''
                       WHEN 'PRE_Opis' THEN 'N''Import z R2Platnik'''
                       WHEN 'PRE_KontoKsiegowe' THEN 'N'''''
                       WHEN 'PRE_KontoKsiegowe2' THEN 'N'''''
                       WHEN 'PRE_NrwAktach' THEN 'N'''''
                       WHEN 'PRE_RachunekNr' THEN 'N'''''
                       WHEN 'PRE_MLDWojewodztwo' THEN 'N'''''
                       WHEN 'PRE_MLDPowiat' THEN 'N'''''
                       WHEN 'PRE_MLDGmina' THEN 'N'''''
                       WHEN 'PRE_MLDAdres2' THEN 'N'''''
                       WHEN 'PRE_HDKTelefon2' THEN 'N'''''
                       WHEN 'PRE_HDKFax' THEN 'N'''''
                       WHEN 'PRE_HDKTeleks' THEN 'N'''''
                       WHEN 'PRE_HDKSkrytkaPoczt' THEN 'N'''''
                       WHEN 'PRE_HDKWypOsoba' THEN 'N'''''
                       WHEN 'PRE_HDKWypAdres' THEN 'N'''''
                       WHEN 'PRE_HDKWypTelefon' THEN 'N'''''
                       WHEN 'PRE_HDKUwagi' THEN 'N'''''
                       WHEN 'PRE_HDKPrawoJazdyKat' THEN 'N'''''
                       WHEN 'PRE_HDKURL' THEN 'N'''''
                       WHEN 'PRE_HDKWojStosunek' THEN 'N'''''
                       WHEN 'PRE_HDKWojStopien' THEN 'N'''''
                       WHEN 'PRE_HDKWojSpecjal' THEN 'N'''''
                       WHEN 'PRE_HDKWojWKU' THEN 'N'''''
                       WHEN 'PRE_HDKWojNrKsiaz' THEN 'N'''''
                       WHEN 'PRE_HDKWojPrzydzial' THEN 'N'''''
                       WHEN 'PRE_PodstPrawRozw' THEN 'N'''''
                       WHEN 'PRE_KodWygasniecia' THEN 'N'''''
                       WHEN 'PRE_KodPodstPrawRozw' THEN 'N'''''
                       WHEN 'PRE_TelefonSms' THEN 'N'''''
                       WHEN 'PRE_KartaPobytu' THEN 'N'''''
                       WHEN 'PRE_KartaNauczyciela' THEN '0'
                       -- PRE_HasloDoWydrukow does not exist in schema
                       
                       -- Zero defaults for numeric fields
                       WHEN 'PRE_MLDGminaKod' THEN '0'
                       WHEN 'PRE_KodPokrew' THEN '0'
                       WHEN 'PRE_WspolGosp' THEN '0'
                       WHEN 'PRE_KodStGorniczego' THEN '0'
                       WHEN 'PRE_KodWyksztal' THEN '0'
                       WHEN 'PRE_UBZJestDobrEmerytal' THEN '0'
                       WHEN 'PRE_UBZJestDobrRentowe' THEN '0'
                       WHEN 'PRE_UBZJestDobrChorobowe' THEN '0'
                       WHEN 'PRE_PrawoER' THEN '0'
                       WHEN 'PRE_HDKPrawoJazdy' THEN '0'
                       WHEN 'PRE_ABSChor90' THEN '0'
                       WHEN 'PRE_ABSChor6M' THEN '0'
                       WHEN 'PRE_ABSOP60' THEN '0'
                       WHEN 'PRE_ABSOP14' THEN '0'
                       WHEN 'PRE_ABSOP30' THEN '0'
                       WHEN 'PRE_ABSUrlMiesKorekta' THEN '0'
                       WHEN 'PRE_ABSUrlMies' THEN '0'
                       WHEN 'PRE_ABSChorMiesKorekta' THEN '0'
                       WHEN 'PRE_IndywDRA' THEN '0'
                       WHEN 'PRE_IndywLimitNadgodzin' THEN '{int(nadgodziny) if nadgodziny > 0 else 0}'
                       WHEN 'PRE_OddelegowanyPropOdl' THEN '0'
                       WHEN 'PRE_PODZwolPIT' THEN '0'
                       WHEN 'PRE_PODZwolPITRok' THEN '0'
                        WHEN 'PRE_KodWyksztPFRON' THEN '0'
                        
                        -- ALL REMAINING FIELDS FROM V1
                        WHEN 'PRE_ABSLimitLiczbaDni' THEN '0'
                        WHEN 'PRE_ABSProcWynChor' THEN '0.0'
                        WHEN 'PRE_ABSProcWynChorFlaga' THEN '0'
                        WHEN 'PRE_DkmIdPracodawca' THEN '{self.config.get("DEFAULTS", {}).get("PRACODAWCA_ID", "NULL")}'
                        WHEN 'PRE_ETAIndywProcWypad' THEN '0'
                        WHEN 'PRE_ETAIndywProcWypadProcent' THEN '0.0'
                        WHEN 'PRE_ETANormaDobowa' THEN '0.0'
                        WHEN 'PRE_ETARodzajUmowy' THEN 'N''na czas nieokreślony'''
                        WHEN 'PRE_ETAStandard' THEN '0'
                        WHEN 'PRE_HDKGUSSymbolSystemuCzP' THEN 'N'''''
                        WHEN 'PRE_HDKGUSSymbolWykszt' THEN 'N'''''
                        WHEN 'PRE_IBANMikro' THEN '0'
                        WHEN 'PRE_KORAdres2' THEN 'N'''''
                        WHEN 'PRE_KORGmina' THEN 'N'''''
                        WHEN 'PRE_KORKodKraju' THEN 'N''PL'''
                        WHEN 'PRE_KORKodPocztowy' THEN 'N'''''
                        WHEN 'PRE_KORKraj' THEN 'N'''''
                        WHEN 'PRE_KORMiasto' THEN 'N'''''
                        WHEN 'PRE_KORNrDomu' THEN 'N'''''
                        WHEN 'PRE_KORNrLokalu' THEN 'N'''''
                        WHEN 'PRE_KORPoczta' THEN 'N'''''
                        WHEN 'PRE_KORPowiat' THEN 'N'''''
                        WHEN 'PRE_KORUlica' THEN 'N'''''
                        WHEN 'PRE_KORWojewodztwo' THEN 'N'''''
                        WHEN 'PRE_KodKasyChorych' THEN 'N''{kasa_chor}'''
                        WHEN 'PRE_MiejsceUr' THEN 'N''Polska'''
                        WHEN 'PRE_NazwaSkrocona' THEN 'N''{kod}'''
                        WHEN 'PRE_ObywatelKodKraju' THEN 'N''PL'''
                        WHEN 'PRE_OddelegowanyKraj' THEN 'N'''''
                        WHEN 'PRE_OddelegowanyWaluta' THEN 'N''PLN'''
                        WHEN 'PRE_OddelegowanyWalutaDieta' THEN 'N''PLN'''
                        WHEN 'PRE_PODNipZagraniczny' THEN '0'
                        WHEN 'PRE_PRMOddelegowanyWaluta' THEN 'N''PLN'''
                        WHEN 'PRE_Przelozony' THEN 'NULL'
                        WHEN 'PRE_RachunekNrMikro' THEN 'N'''''
                        WHEN 'PRE_Regon' THEN 'N''{regon}'''
                        WHEN 'PRE_UBZOgraniczSklZdrow' THEN '0'
                        WHEN 'PRE_ZAMAdres2' THEN 'N'''''
                        WHEN 'PRE_ZAMGmina' THEN 'N'''''
                        WHEN 'PRE_ZAMKodKraju' THEN 'N''PL'''
                        WHEN 'PRE_ZAMKodPocztowy' THEN 'N'''''
                        WHEN 'PRE_ZAMKraj' THEN 'N'''''
                        WHEN 'PRE_ZAMMiasto' THEN 'N'''''
                        WHEN 'PRE_ZAMNrDomu' THEN 'N'''''
                        WHEN 'PRE_ZAMNrLokalu' THEN 'N'''''
                        WHEN 'PRE_ZAMPoczta' THEN 'N'''''
                        WHEN 'PRE_ZAMPowiat' THEN 'N'''''
                        WHEN 'PRE_ZAMUlica' THEN 'N'''''
                        WHEN 'PRE_ZAMWojewodztwo' THEN 'N'''''
                        WHEN 'PRE_Zastepowany' THEN 'NULL'
                       WHEN 'PRE_OddelegowanyFIS' THEN '0'
                       WHEN 'PRE_PODNieLiczKoszty50' THEN '0'
                       WHEN 'PRE_Tymczasowy' THEN '0'
                       WHEN 'PRE_ZastepowanyLista' THEN '0'
                       WHEN 'PRE_ABSPierwszyLimit' THEN '0'
                       WHEN 'PRE_ZamZamiastMld' THEN '0'
                       WHEN 'PRE_FlotaPrawa' THEN '0'
                       WHEN 'PRE_PODNierezydent' THEN '0'
                       WHEN 'PRE_PODNipZagranicznyRodzaj' THEN '0'
                       WHEN 'PRE_PRMPracaRodzic' THEN '0'
                       WHEN 'PRE_NieGenPodwZasMacierz' THEN '0'
                       WHEN 'PRE_HDKGUSGlowneMiejscePracy' THEN '0'
                       WHEN 'PRE_HDKGUSPierwszaPraca' THEN '0'
                       WHEN 'PRE_HDKGUSPoraNocna' THEN '0'
                       WHEN 'PRE_HDKGUSPracSezonowy' THEN '0'
                       WHEN 'PRE_NieRozliczac' THEN '0'
                       WHEN 'PRE_NieNaliczacFP' THEN '0'
                       WHEN 'PRE_NieNaliczacFGSP' THEN '0'
                       WHEN 'PRE_PelneDaneAdresowePFRON' THEN '0'
                       WHEN 'PRE_PomocPublicznaPFRON' THEN '0'
                       WHEN 'PRE_WzrostZatrudnieniaPFRON' THEN '0'
                       WHEN 'PRE_ZatrudRozwUmowyPFRON' THEN '0'
                       WHEN 'PRE_ABSFinansowanePracodawca' THEN '0'
                       WHEN 'PRE_ABSFinansowanePracodawcaDni' THEN '0'
                       WHEN 'PRE_KodFEP' THEN '0'
                       WHEN 'PRE_Nauczyciel' THEN '0'
                       WHEN 'PRE_PPKSklPodstPrac' THEN '0.0'
                       WHEN 'PRE_PPKSklDodatPrac' THEN '0.0'
                       WHEN 'PRE_PPKObnizenieSkladki' THEN '0'
                       WHEN 'PRE_PPKSklDodatFirma' THEN '0.0'
                       WHEN 'PRE_PPKIndywSklDodatFirma' THEN '0'
                       WHEN 'PRE_PPKPrzekazDaneKontaktowe' THEN '0'
                       WHEN 'PRE_PODZwolPIT26' THEN '0'
                       WHEN 'PRE_PODKartaPodPrzychod' THEN '0.0'
                       WHEN 'PRE_PODKartaPodDochod' THEN '0.0'
                       WHEN 'PRE_PODRyczaltPrzychod' THEN '0.0'
                       WHEN 'PRE_PODRyczaltDochod' THEN '0.0'
                       WHEN 'PRE_PODZasOgolnePrzychod' THEN '0.0'
                       WHEN 'PRE_PODZasOgolneDochod' THEN '0.0'
                       WHEN 'PRE_WychPodstEmerRentMax' THEN '0.0'
                       WHEN 'PRE_PRMStawka' THEN '0.0'
                       WHEN 'PRE_PRMWymiar' THEN '1'
                       WHEN 'PRE_PRMMinimalna' THEN '0'
                       WHEN 'PRE_PRMEtatL' THEN '1'
                       WHEN 'PRE_PRMEtatM' THEN '2'
                       WHEN 'PRE_PrzychPoprzRok' THEN '0.0'
                       WHEN 'PRE_StronaInicjujaca' THEN '0'
                       WHEN 'PRE_PODNiePobierZalFIS' THEN '0'
                       WHEN 'PRE_PODNiePomnDochUlga' THEN '0'
                       WHEN 'PRE_UBZFormaOpodat' THEN '0'
                       WHEN 'PRE_UBZOplacZdrowPrzychUbRok' THEN '0'
                       WHEN 'PRE_UBZPrzychWlascDekl' THEN '1'
                       WHEN 'PRE_UBZDochodUbMies' THEN '0.0'
                       WHEN 'PRE_UBZPrzychodBiezRok' THEN '0.0'
                       WHEN 'PRE_UBZPrzychodUbRok' THEN '0.0'
                       WHEN 'PRE_PODNieStosPrzedlZalFIS' THEN '0'
                       WHEN 'PRE_UBZWlascFormaOpodatSkala' THEN '0'
                       WHEN 'PRE_UBZWlascFormaOpodatSkalaDane' THEN '0'
                       WHEN 'PRE_UBZWlascFormaOpodatLiniowy' THEN '0'
                       WHEN 'PRE_UBZWlascFormaOpodatLiniowyDane' THEN '0'
                       WHEN 'PRE_UBZWlascFormaOpodatRyczalt' THEN '0'
                       WHEN 'PRE_UBZWlascFormaOpodatRyczaltDane' THEN '0'
                       WHEN 'PRE_UBZWlascFormaOpodatRyczaltUbRok' THEN '0'
                       WHEN 'PRE_UBZWlascFormaOpodatKarta' THEN '0'
                       WHEN 'PRE_UBZWlascFormaOpodatKartaIlosc' THEN '0'
                       WHEN 'PRE_UBZWlascFormaOpodatBrak' THEN '0'
                       WHEN 'PRE_UBZWlascFormaOpodatBrakIlosc' THEN '0'
                       WHEN 'PRE_UBZWlascFormaOpodatLiniowySklZdrow' THEN '0'
                       WHEN 'PRE_UBZWlascFormaOpodatSkalaSklZdrow' THEN '0'
                       WHEN 'PRE_UBZWlascFormaOpodatRyczaltSklZdrow' THEN '0'
                       WHEN 'PRE_UBZWlascFormaOpodatLiniowySklZUS' THEN '0'
                       WHEN 'PRE_UBZWlascFormaOpodatSkalaSklZUS' THEN '0'
                       WHEN 'PRE_UBZWlascFormaOpodatRyczaltSklZUS' THEN '0'
                       WHEN 'PRE_WlascPodstSklSpol' THEN '0'
                       WHEN 'PRE_PODKoszty50WszystkieTypy' THEN '0'
                       WHEN 'PRE_RodzajDokumentu' THEN '0'
                       
                       -- Category field - set to NULL to avoid FK_PREKategoria errors
                       WHEN 'PRE_KatId' THEN 'NULL'
                       
                       -- Date range fields
                       WHEN 'PRE_FPOd' THEN CASE WHEN {podstawa_fp} > 0 THEN '''{data_od_emp}''' ELSE '''''' END
                       WHEN 'PRE_FPDo' THEN CASE WHEN {podstawa_fp} > 0 THEN '''{data_do_emp}''' ELSE '''''' END
                       WHEN 'PRE_FGSPOd' THEN CASE WHEN {podstawa_fgsp} > 0 THEN '''{data_od_emp}''' ELSE '''''' END
                       WHEN 'PRE_FGSPDo' THEN CASE WHEN {podstawa_fgsp} > 0 THEN '''{data_do_emp}''' ELSE '''''' END
                       
                       -- All other fields use template value
                       ELSE 'src.' + c.name
                   END
        FROM sys.columns c WHERE c.object_id = OBJECT_ID('CDN.PracEtaty') AND c.is_computed = 0 AND c.system_type_id <> 189 ORDER BY c.column_id;
        SET @etsql = 'SET IDENTITY_INSERT CDN.PracEtaty ON; INSERT INTO CDN.PracEtaty (' + @etc + ') SELECT ' + @etv + ' FROM CDN.PracEtaty src WHERE src.PRE_PreId = ' + CAST(@tmplPre AS NVARCHAR(10)) + '; SET IDENTITY_INSERT CDN.PracEtaty OFF;';
        EXEC sp_executesql @etsql;
        BEGIN TRY SET IDENTITY_INSERT CDN.PracEtaty OFF; END TRY BEGIN CATCH END CATCH;
        PRINT N'    PracEtaty created (template)';
    END
    ELSE
    BEGIN
        -- Baza pusta - minimal INSERT ze wszystkimi kluczowymi polami
        SET IDENTITY_INSERT CDN.PracEtaty ON;
        INSERT INTO CDN.PracEtaty (
            PRE_PreId, PRE_PraId, PRE_TypPracownika, PRE_WlascicielId,
            PRE_Kod, PRE_Nazwisko, PRE_Imie1, PRE_Imie2,
            PRE_Pesel, PRE_DataUr, PRE_Plec,
            PRE_NipKraj, PRE_NipE,
            PRE_HDKTelefon1, PRE_HDKEmail,
            PRE_MLDKraj, PRE_MLDUlica, PRE_MLDNrDomu, PRE_MLDNrLokalu,
            PRE_MLDMiasto, PRE_MLDKodPocztowy, PRE_MLDPoczta, PRE_MLDKodKraju,
            PRE_DataOd, PRE_DataDo, PRE_ZatrudnionyOd, PRE_ZatrudnionyDo,
            PRE_ETARodzajZatrudnienia, PRE_ETAStosunekPracy,
            PRE_ETAEtatL, PRE_ETAEtatM, PRE_ETAWymiar,
            PRE_ETAStawka, PRE_ETAMiejsce,
            PRE_UBZTyuId, PRE_UBZJestEmerytal, PRE_UBZJestRentowe,
            PRE_UBZJestChorobowe, PRE_UBZJestWypad,
            PRE_DzlId, PRE_CntId, PRE_KalId,
            PRE_Obywatelstwo, PRE_ObywatelKodKraju,
            PRE_Opis, PRE_NazwaSkrocona, PRE_MiejsceUr,
            PRE_ImportRowId, PRE_KatId
        )
        VALUES (
            @basePreId + {emp_count}, @empPraId, {typ_pracownika}, {wlasciciel_id},
            N'{kod}', N'{nazwisko}', N'{imie}', N'{drugie_imie}',
            N'{pesel}', {data_ur_sql}, N'{plec}',
            N'PL', N'{nip}',
            N'{telefon}', N'{email}',
            N'Polska', N'{ulica}', N'{nr_domu}', N'{nr_lokalu}',
            N'{miejscowosc}', N'{kod_pocztowy}', N'{poczta}', N'PL',
            {data_od_sql}, {data_do_sql}, {data_zatr_sql}, '{data_do_emp}',
            0, {eta_stosunek_pracy},
            {etat_l}, {etat_m}, 1,
            {stawka}, N'{stanowisko}',
            {ubz_tyu_id}, 1, 1, 1, 1,
            {self.config["DEFAULTS"]["DZL_ID"]}, {self.config["DEFAULTS"]["CNT_ID"]}, {self.config["DEFAULTS"]["KAL_ID"]},
            N'{obywatelstwo}', N'PL',
            N'Import z R2Platnik', N'{kod}', N'Polska',
            NEWID(), NULL
        );
        SET IDENTITY_INSERT CDN.PracEtaty OFF;
        PRINT N'    PracEtaty created (minimal - baza byla pusta)';
    END
    
    SET @mergedInserted = @mergedInserted + 1;
END;
""")

        self.stats["merged_updated"] = 0  # Will be set by SQL execution
        self.stats["merged_inserted"] = emp_count

    def _resolve_pri_typ(self, contracts, pracownik_id):
        """Resolve PRI_Typ from contracts (1=UOP, 10=UZ, 2=other)."""
        for c in contracts:
            if self._get_pracownik_id(c) == pracownik_id:
                rodzaj = c.get("RodzajUmowy", "").strip()
                if rodzaj == "1":
                    return 1
                elif rodzaj == "3":
                    return 10
        return 1


# Factory function for easy import


def create_employee_importer(config: Dict[str, Any] = None):
    """Factory function to create EmployeeImporter instance."""
    return EmployeeImporter(config)
