"""
Import TypNieobecKartaPracy (Absence Types) from dumped data
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from base_importer import BaseImporter, console


class AbsenceTypesImporter(BaseImporter):
    """Import absence type definitions"""

    def import_data(self, csv_path: Path):
        """Import absence types from CSV"""
        if not csv_path.exists():
            console.print(f"[bold red]File not found: {csv_path}[/bold red]")
            return

        console.rule(f"[bold blue]Importing TypNieobecKartaPracy[/bold blue]")
        records = self.read_csv_file(csv_path)
        console.print(f"Found [bold cyan]{len(records)}[/bold cyan] records")

        for record in records:
            tnk_id = self.parse_int(self.get_value(record, "TNK_TnkId"))
            if not tnk_id:
                continue

            check_query = text(
                "SELECT 1 FROM CDN.TypNieobecKartaPracy WHERE TNK_TnkId = :tnk_id"
            )
            if self.connection.execute(check_query, {"tnk_id": tnk_id}).fetchone():
                self.stats["skipped"] += 1
                continue

            data = {
                "TNK_TnkId": tnk_id,
                "TNK_Akronim": self.get_value(record, "TNK_Akronim")[:20],
                "TNK_Nazwa": self.get_value(record, "TNK_Nazwa")[:50],
                "TNK_SortOrder": self.parse_int(self.get_value(record, "TNK_SortOrder"))
                or 0,
            }

            data = self.truncate_data(data, "CDN.TypNieobecKartaPracy")

            try:
                cols = list(data.keys())
                placeholders = [f":{c}" for c in cols]
                query = text(
                    f"INSERT INTO CDN.TypNieobecKartaPracy ({', '.join(cols)}) VALUES ({', '.join(placeholders)})"
                )
                self.connection.execute(query, data)
                self.stats["imported"] += 1
            except Exception as e:
                if "2601" in str(e):
                    self.stats["skipped"] += 1
                else:
                    self.log_unique_error(f"Error importing TNK_TnkId {tnk_id}: {e}")
                    self.stats["errors"] += 1

        self.commit()
        self.print_stats("TypNieobecKartaPracy")
