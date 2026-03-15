"""Import categories from reference CSV."""

import csv
from pathlib import Path
from typing import List, Dict
from base_importer import BaseImporter, console


class KategorieImporter(BaseImporter):
    """Generate SQL for categories from reference CSV"""

    def generate_sql(self, filepath: Path):
        """Generate SQL for categories (skipped — uses existing accounting data)."""
        console.print(f"[cyan]Generating Kategorie SQL from {filepath.name}...[/cyan]")

        if not filepath.exists():
            console.print(f"[red]Category file not found: {filepath}[/red]")
            return

        self.add_sql_comment(
            "Section: Kategorie - SKIPPED (using existing accounting categories)"
        )

        count = 0
        with open(filepath, "r", encoding="utf-8-sig") as f:
            first_line = f.readline()
            f.seek(0)
            delimiter = ";" if ";" in first_line else ","
            reader = csv.DictReader(f, delimiter=delimiter)
            for row in reader:
                if row.get("Kat_KatID"):
                    count += 1

        console.print(
            f"  [yellow]Skipped {count} Kategorie records (using existing)[/yellow]"
        )
        return 0
