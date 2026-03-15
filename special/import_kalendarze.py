"""Import Kalendarze (Calendars) from dumped data."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from base_importer import BaseImporter, console


class KalendarzeImporter(BaseImporter):
    """Import calendar definitions"""

    def import_data(self, csv_path: Path):
        """Import calendars from CSV"""
        if not csv_path.exists():
            console.print(f"[bold red]File not found: {csv_path}[/bold red]")
            return

        console.rule(f"[bold blue]Importing Kalendarze[/bold blue]")
        records = self.read_csv_file(csv_path)
        console.print(f"Found [bold cyan]{len(records)}[/bold cyan] records")

        for record in records:
            kal_id = self.parse_int(self.get_value(record, "KAL_KalId"))
            if not kal_id:
                continue

            check_query = text("SELECT 1 FROM CDN.Kalendarze WHERE KAL_KalId = :kal_id")
            if self.connection.execute(check_query, {"kal_id": kal_id}).fetchone():
                self.stats["skipped"] += 1
                continue

            data = {
                "KAL_KalId": kal_id,
                "KAL_Akronim": self.get_value(record, "KAL_Akronim")[:20],
                "KAL_Nazwa": self.get_value(record, "KAL_Nazwa")[:50],
                "KAL_Opis": self.get_value(record, "KAL_Opis")[:255],
                "KAL_UwzglWymiarEtatu": self.parse_int(
                    self.get_value(record, "KAL_UwzglWymiarEtatu")
                )
                or 1,
                "KAL_NadgodzRozlicz": self.parse_int(
                    self.get_value(record, "KAL_NadgodzRozlicz")
                )
                or 1,
                "KAL_LiczOdchylkiOdZasad": self.parse_int(
                    self.get_value(record, "KAL_LiczOdchylkiOdZasad")
                )
                or 1,
                "KAL_LiczStdDopNadg": self.parse_int(
                    self.get_value(record, "KAL_LiczStdDopNadg")
                )
                or 1,
                "KAL_LiczStdDopNadgNoc": self.parse_int(
                    self.get_value(record, "KAL_LiczStdDopNadgNoc")
                )
                or 1,
                "KAL_UwzglDobowWymPlan": self.parse_int(
                    self.get_value(record, "KAL_UwzglDobowWymPlan")
                )
                or 0,
                "KAL_NormaKalendarz": self.parse_int(
                    self.get_value(record, "KAL_NormaKalendarz")
                )
                or 1,
                "KAL_NormaDobowa": self.parse_decimal(
                    self.get_value(record, "KAL_NormaDobowa")
                ),
                "KAL_NormaTygodniowa": self.parse_decimal(
                    self.get_value(record, "KAL_NormaTygodniowa")
                ),
                "KAL_NadgodzOkres": self.parse_int(
                    self.get_value(record, "KAL_NadgodzOkres")
                )
                or 0,
                "KAL_Nieaktywny": self.parse_int(
                    self.get_value(record, "KAL_Nieaktywny")
                )
                or 0,
                "KAL_EdycjaNocne": self.parse_int(
                    self.get_value(record, "KAL_EdycjaNocne")
                )
                or 0,
                "KAL_NocOd": self.parse_decimal(self.get_value(record, "KAL_NocOd")),
                "KAL_NocDo": self.parse_decimal(self.get_value(record, "KAL_NocDo")),
                "KAL_NocProcent": self.parse_decimal(
                    self.get_value(record, "KAL_NocProcent")
                ),
                "KAL_DoplataZaPraceWNocy": self.parse_int(
                    self.get_value(record, "KAL_DoplataZaPraceWNocy")
                )
                or 0,
                "KAL_EdycjaNadgodz": self.parse_int(
                    self.get_value(record, "KAL_EdycjaNadgodz")
                )
                or 0,
                "KAL_Procent50": self.parse_decimal(
                    self.get_value(record, "KAL_Procent50")
                ),
                "KAL_Procent100": self.parse_decimal(
                    self.get_value(record, "KAL_Procent100")
                ),
                "KAL_UwzglStandSwieta": self.parse_int(
                    self.get_value(record, "KAL_UwzglStandSwieta")
                )
                or 0,
                "KAL_Bilansowanie": self.parse_int(
                    self.get_value(record, "KAL_Bilansowanie")
                )
                or 0,
            }

            data = self.truncate_data(data, "CDN.Kalendarze")

            try:
                cols = list(data.keys())
                placeholders = [f":{c}" for c in cols]
                query = text(
                    f"INSERT INTO CDN.Kalendarze ({', '.join(cols)}) VALUES ({', '.join(placeholders)})"
                )
                self.connection.execute(query, data)
                self.stats["imported"] += 1
            except Exception as e:
                if "2601" in str(e):
                    self.stats["skipped"] += 1
                else:
                    self.log_unique_error(f"Error importing KAL_KalId {kal_id}: {e}")
                    self.stats["errors"] += 1

        self.commit()
        self.print_stats("Kalendarze")
