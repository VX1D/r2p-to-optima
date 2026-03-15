"""
Import PIT-related tables from dumped data
Includes: PracPitMies, PracPitDzialalnosci, PracPitKwoty, PracPitUdzialy
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from base_importer import BaseImporter, console


class PitImporter(BaseImporter):
    """Import PIT (tax) related data"""

    def import_pit_mies(self, csv_path: Path):
        """Import PIT months (PracPitMies)"""
        if not csv_path.exists():
            console.print(f"[bold red]File not found: {csv_path}[/bold red]")
            return False

        console.rule(f"[bold blue]Importing PracPitMies[/bold blue]")
        records = self.read_csv_file(csv_path)
        console.print(f"Found [bold cyan]{len(records)}[/bold cyan] records")

        for record in records:
            ppm_id = self.parse_int(self.get_value(record, "PPM_PPMId"))
            pra_id = self.parse_int(self.get_value(record, "PPM_PraId"))
            if not ppm_id or not pra_id:
                continue

            check_pra = text("SELECT 1 FROM CDN.PracKod WHERE PRA_PraId = :pra_id")
            if not self.connection.execute(check_pra, {"pra_id": pra_id}).fetchone():
                self.stats["skipped"] += 1
                continue

            check_query = text(
                "SELECT 1 FROM CDN.PracPitMies WHERE PPM_PPMId = :ppm_id"
            )
            if self.connection.execute(check_query, {"ppm_id": ppm_id}).fetchone():
                self.stats["skipped"] += 1
                continue

            data = {
                "PPM_PPMId": ppm_id,
                "PPM_PraId": pra_id,
                "PPM_Rok": self.parse_int(self.get_value(record, "PPM_Rok")),
                "PPM_Miesiac": self.parse_int(self.get_value(record, "PPM_Miesiac")),
                "PPM_Zablokowane": self.parse_int(
                    self.get_value(record, "PPM_Zablokowane")
                )
                or 0,
            }

            data = self.truncate_data(data, "CDN.PracPitMies")

            try:
                cols = list(data.keys())
                placeholders = [f":{c}" for c in cols]
                query = text(
                    f"INSERT INTO CDN.PracPitMies ({', '.join(cols)}) VALUES ({', '.join(placeholders)})"
                )
                self.connection.execute(query, data)
                self.stats["imported"] += 1
            except Exception as e:
                if "2601" in str(e):
                    self.stats["skipped"] += 1
                else:
                    self.log_unique_error(f"Error importing PPM_PPMId {ppm_id}: {e}")
                    self.stats["errors"] += 1

        self.commit()
        self.print_stats("PracPitMies")
        return True

    def import_pit_dzialalnosci(self, csv_path: Path):
        """Import PIT business activities (PracPitDzialalnosci)"""
        if not csv_path.exists():
            console.print(f"[bold red]File not found: {csv_path}[/bold red]")
            return False

        console.rule(f"[bold blue]Importing PracPitDzialalnosci[/bold blue]")
        records = self.read_csv_file(csv_path)
        console.print(f"Found [bold cyan]{len(records)}[/bold cyan] records")

        for record in records:
            ppd_id = self.parse_int(self.get_value(record, "PPD_PPDId"))
            ppm_id = self.parse_int(self.get_value(record, "PPD_PPMID"))
            if not ppd_id or not ppm_id:
                continue

            check_ppm = text("SELECT 1 FROM CDN.PracPitMies WHERE PPM_PPMId = :ppm_id")
            if not self.connection.execute(check_ppm, {"ppm_id": ppm_id}).fetchone():
                console.print(
                    f"[yellow]Warning: PPM_PPMId {ppm_id} not found, skipping[/yellow]"
                )
                self.stats["skipped"] += 1
                continue

            check_query = text(
                "SELECT 1 FROM CDN.PracPitDzialalnosci WHERE PPD_PPDId = :ppd_id"
            )
            if self.connection.execute(check_query, {"ppd_id": ppd_id}).fetchone():
                self.stats["skipped"] += 1
                continue

            data = {
                "PPD_PPDId": ppd_id,
                "PPD_PPMID": ppm_id,
                "PPD_DkNID": self.parse_int(self.get_value(record, "PPD_DkNID")),
                "PPD_Typ": self.parse_int(self.get_value(record, "PPD_Typ")) or 1,
                "PPD_Glowna": self.parse_int(self.get_value(record, "PPD_Glowna")) or 1,
                "PPD_Wygenerowana": self.parse_int(
                    self.get_value(record, "PPD_Wygenerowana")
                )
                or 0,
                "PPD_Numer": self.parse_int(self.get_value(record, "PPD_Numer")),
                "PPD_Lp": self.parse_int(self.get_value(record, "PPD_Lp")) or 0,
                "PPD_Nazwa": self.get_value(record, "PPD_Nazwa")[:100],
                "PPD_Miejsce": self.get_value(record, "PPD_Miejsce")[:100],
                "PPD_NIP": self.get_value(record, "PPD_NIP")[:20],
                "PPD_REGON": self.get_value(record, "PPD_REGON")[:20],
                "PPD_Rodzaj": self.get_value(record, "PPD_Rodzaj")[:50],
                "PPD_ZezwNr": self.get_value(record, "PPD_ZezwNr")[:50],
                "PPD_ZezwData": self.parse_date(self.get_value(record, "PPD_ZezwData")),
                "PPD_ZezwDataOLD": self.parse_date(
                    self.get_value(record, "PPD_ZezwDataOLD")
                ),
                "PPD_DataRozpocz": self.parse_date(
                    self.get_value(record, "PPD_DataRozpocz")
                ),
                "PPD_DataRozpoczOLD": self.parse_date(
                    self.get_value(record, "PPD_DataRozpoczOLD")
                ),
                "PPD_Zasady": self.get_value(record, "PPD_Zasady")[:255],
                "PPD_ZBazy": self.get_value(record, "PPD_ZBazy")[:255],
                "PPD_BazaID": self.get_value(record, "PPD_BazaID")[:50],
                "PPD_UdzialL": self.parse_decimal(
                    self.get_value(record, "PPD_UdzialL")
                ),
                "PPD_UdzialM": self.parse_decimal(
                    self.get_value(record, "PPD_UdzialM")
                ),
                "PPD_Przychody": self.parse_decimal(
                    self.get_value(record, "PPD_Przychody")
                ),
                "PPD_Koszty": self.parse_decimal(self.get_value(record, "PPD_Koszty")),
                "PPD_Dochod": self.parse_decimal(self.get_value(record, "PPD_Dochod")),
                "PPD_Strata": self.parse_decimal(self.get_value(record, "PPD_Strata")),
                "PPD_DochodZwolniony": self.parse_decimal(
                    self.get_value(record, "PPD_DochodZwolniony")
                ),
                "PPD_ZwiekszenieDochodu": self.parse_decimal(
                    self.get_value(record, "PPD_ZwiekszenieDochodu")
                ),
                "PPD_DodatkowePrzychody": self.parse_decimal(
                    self.get_value(record, "PPD_DodatkowePrzychody")
                ),
                "PPD_DodatkoweKoszty": self.parse_decimal(
                    self.get_value(record, "PPD_DodatkoweKoszty")
                ),
                "PPD_OkresOd": self.parse_date(self.get_value(record, "PPD_OkresOd")),
                "PPD_OkresDo": self.parse_date(self.get_value(record, "PPD_OkresDo")),
                "PPD_Malzonek": self.parse_int(self.get_value(record, "PPD_Malzonek"))
                or 0,
            }

            data = self.truncate_data(data, "CDN.PracPitDzialalnosci")

            try:
                cols = list(data.keys())
                placeholders = [f":{c}" for c in cols]
                query = text(
                    f"INSERT INTO CDN.PracPitDzialalnosci ({', '.join(cols)}) VALUES ({', '.join(placeholders)})"
                )
                self.connection.execute(query, data)
                self.stats["imported"] += 1
            except Exception as e:
                if "2601" in str(e):
                    self.stats["skipped"] += 1
                else:
                    self.log_unique_error(f"Error importing PPD_PPDId {ppd_id}: {e}")
                    self.stats["errors"] += 1

        self.commit()
        self.print_stats("PracPitDzialalnosci")
        return True

    def import_pit_kwoty(self, csv_path: Path):
        """Import PIT amounts (PracPitKwoty)"""
        if not csv_path.exists():
            console.print(f"[bold red]File not found: {csv_path}[/bold red]")
            return False

        console.rule(f"[bold blue]Importing PracPitKwoty[/bold blue]")
        records = self.read_csv_file(csv_path)
        console.print(f"Found [bold cyan]{len(records)}[/bold cyan] records")

        for record in records:
            ppk_id = self.parse_int(self.get_value(record, "PPK_PPKId"))
            ppm_id = self.parse_int(self.get_value(record, "PPK_PPMId"))
            if not ppk_id or not ppm_id:
                continue

            check_ppm = text("SELECT 1 FROM CDN.PracPitMies WHERE PPM_PPMId = :ppm_id")
            if not self.connection.execute(check_ppm, {"ppm_id": ppm_id}).fetchone():
                self.stats["skipped"] += 1
                continue

            check_query = text(
                "SELECT 1 FROM CDN.PracPitKwoty WHERE PPK_PPKId = :ppk_id"
            )
            if self.connection.execute(check_query, {"ppk_id": ppk_id}).fetchone():
                self.stats["skipped"] += 1
                continue

            data = {
                "PPK_PPKId": ppk_id,
                "PPK_PPMId": ppm_id,
                "PPK_Numer": self.parse_int(self.get_value(record, "PPK_Numer")),
                "PPK_Wartosc": self.get_value(record, "PPK_Wartosc")[:50],
            }

            data = self.truncate_data(data, "CDN.PracPitKwoty")

            try:
                cols = list(data.keys())
                placeholders = [f":{c}" for c in cols]
                query = text(
                    f"INSERT INTO CDN.PracPitKwoty ({', '.join(cols)}) VALUES ({', '.join(placeholders)})"
                )
                self.connection.execute(query, data)
                self.stats["imported"] += 1
            except Exception as e:
                if "2601" in str(e):
                    self.stats["skipped"] += 1
                else:
                    self.log_unique_error(f"Error importing PPK_PPKId {ppk_id}: {e}")
                    self.stats["errors"] += 1

        self.commit()
        self.print_stats("PracPitKwoty")
        return True

    def import_pit_udzialy(self, csv_path: Path):
        """Import PIT shares (PracPitUdzialy)"""
        if not csv_path.exists():
            console.print(f"[bold red]File not found: {csv_path}[/bold red]")
            return False

        console.rule(f"[bold blue]Importing PracPitUdzialy[/bold blue]")
        records = self.read_csv_file(csv_path)
        console.print(f"Found [bold cyan]{len(records)}[/bold cyan] records")

        for record in records:
            ppu_id = self.parse_int(self.get_value(record, "PPU_PPUID"))
            ppd_id = self.parse_int(self.get_value(record, "PPU_PPDID"))
            if not ppu_id or not ppd_id:
                continue

            check_ppd = text(
                "SELECT 1 FROM CDN.PracPitDzialalnosci WHERE PPD_PPDId = :ppd_id"
            )
            if not self.connection.execute(check_ppd, {"ppd_id": ppd_id}).fetchone():
                self.stats["skipped"] += 1
                continue

            check_query = text(
                "SELECT 1 FROM CDN.PracPitUdzialy WHERE PPU_PPUID = :ppu_id"
            )
            if self.connection.execute(check_query, {"ppu_id": ppu_id}).fetchone():
                self.stats["skipped"] += 1
                continue

            data = {
                "PPU_PPUID": ppu_id,
                "PPU_PPDID": ppd_id,
                "PPU_UdzialL": self.parse_decimal(
                    self.get_value(record, "PPU_UdzialL")
                ),
                "PPU_UdzialM": self.parse_decimal(
                    self.get_value(record, "PPU_UdzialM")
                ),
                "PPU_DataOd": self.parse_date(self.get_value(record, "PPU_DataOd")),
                "PPU_DataDo": self.parse_date(self.get_value(record, "PPU_DataDo")),
                "PPU_Przychody": self.parse_decimal(
                    self.get_value(record, "PPU_Przychody")
                ),
                "PPU_Koszty": self.parse_decimal(self.get_value(record, "PPU_Koszty")),
                "PPU_Stawka1Przychod": self.parse_decimal(
                    self.get_value(record, "PPU_Stawka1Przychod")
                ),
                "PPU_Stawka2Przychod": self.parse_decimal(
                    self.get_value(record, "PPU_Stawka2Przychod")
                ),
                "PPU_Stawka3Przychod": self.parse_decimal(
                    self.get_value(record, "PPU_Stawka3Przychod")
                ),
                "PPU_Stawka4Przychod": self.parse_decimal(
                    self.get_value(record, "PPU_Stawka4Przychod")
                ),
                "PPU_Stawka5Przychod": self.parse_decimal(
                    self.get_value(record, "PPU_Stawka5Przychod")
                ),
                "PPU_Stawka6Przychod": self.parse_decimal(
                    self.get_value(record, "PPU_Stawka6Przychod")
                ),
                "PPU_Stawka7Przychod": self.parse_decimal(
                    self.get_value(record, "PPU_Stawka7Przychod")
                ),
                "PPU_Stawka8Przychod": self.parse_decimal(
                    self.get_value(record, "PPU_Stawka8Przychod")
                ),
                "PPU_Stawka9Przychod": self.parse_decimal(
                    self.get_value(record, "PPU_Stawka9Przychod")
                ),
                "PPU_Stawka10Przychod": self.parse_decimal(
                    self.get_value(record, "PPU_Stawka10Przychod")
                ),
                "PPU_Stawka11Przychod": self.parse_decimal(
                    self.get_value(record, "PPU_Stawka11Przychod")
                ),
            }

            data = self.truncate_data(data, "CDN.PracPitUdzialy")

            try:
                cols = list(data.keys())
                placeholders = [f":{c}" for c in cols]
                query = text(
                    f"INSERT INTO CDN.PracPitUdzialy ({', '.join(cols)}) VALUES ({', '.join(placeholders)})"
                )
                self.connection.execute(query, data)
                self.stats["imported"] += 1
            except Exception as e:
                if "2601" in str(e):
                    self.stats["skipped"] += 1
                else:
                    self.log_unique_error(f"Error importing PPU_PPUID {ppu_id}: {e}")
                    self.stats["errors"] += 1

        self.commit()
        self.print_stats("PracPitUdzialy")
        return True
