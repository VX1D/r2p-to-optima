"""Import PracaSzczeg (Special Work Conditions) from dumped data."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from base_importer import BaseImporter, console


class SpecialWorkImporter(BaseImporter):
    """Import special work condition definitions"""

    def import_data(self, csv_path: Path):
        """Import special work conditions from CSV"""
        if not csv_path.exists():
            console.print(f"[bold red]File not found: {csv_path}[/bold red]")
            return

        console.rule(f"[bold blue]Importing PracaSzczeg[/bold blue]")
        records = self.read_csv_file(csv_path)
        console.print(f"Found [bold cyan]{len(records)}[/bold cyan] records")

        for record in records:
            szp_id = self.parse_int(self.get_value(record, "SZP_SZPId"))
            if not szp_id:
                continue

            check_query = text(
                "SELECT 1 FROM CDN.PracaSzczeg WHERE SZP_SZPId = :szp_id"
            )
            if self.connection.execute(check_query, {"szp_id": szp_id}).fetchone():
                self.stats["skipped"] += 1
                continue

            data = {
                "SZP_SZPId": szp_id,
                "SZP_Szczeg2": self.parse_int(self.get_value(record, "SZP_Szczeg2")),
                "SZP_Poziom": self.parse_int(self.get_value(record, "SZP_Poziom")) or 1,
                "SZP_Wybieralny": self.parse_int(
                    self.get_value(record, "SZP_Wybieralny")
                )
                or 0,
                "SZP_Opis": self.get_value(record, "SZP_Opis")[:255],
                "SZP_ZjeId": self.get_value(record, "SZP_ZjeId")[:50],
            }

            data = self.truncate_data(data, "CDN.PracaSzczeg")

            try:
                cols = list(data.keys())
                placeholders = [f":{c}" for c in cols]
                query = text(
                    f"INSERT INTO CDN.PracaSzczeg ({', '.join(cols)}) VALUES ({', '.join(placeholders)})"
                )
                self.connection.execute(query, data)
                self.stats["imported"] += 1
            except Exception as e:
                if "2601" in str(e):
                    self.stats["skipped"] += 1
                else:
                    self.log_unique_error(f"Error importing SZP_SZPId {szp_id}: {e}")
                    self.stats["errors"] += 1

        self.commit()
        self.print_stats("PracaSzczeg")
