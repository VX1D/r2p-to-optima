"""
Stanowisko (Position) Importer - safe MERGE version (no DELETE).
"""

import sys
import csv
from pathlib import Path
from typing import Tuple, Dict

sys.path.insert(0, str(Path(__file__).parent.parent))
from base_importer import BaseImporter, console


class StanowiskoImporter(BaseImporter):
    """Generate SQL for Stanowisko (Position) records in DaneKadMod - safe MERGE version"""

    stanowisko_map: Dict[str, int] = {}
    dkm_id_to_name: Dict[int, str] = {}

    def generate_sql(self, csv_filepath: Path) -> Tuple[Dict[str, int], Dict[int, str]]:
        """Generate SQL for Stanowisko (position) codes. Updates existing, inserts missing."""
        console.rule("[bold yellow]Generating Stanowisko SQL[/bold yellow]")

        stanowiska = self._extract_stanowiska(csv_filepath)
        console.print(
            f"[cyan]Found {len(stanowiska)} unique Stanowisko values[/cyan]\n"
        )

        if not stanowiska:
            console.print("[yellow]No Stanowisko values found in CSV[/yellow]")
            self.stanowisko_map = {}
            self.dkm_id_to_name = {}
            return {}, {}

        self.add_sql_comment("=" * 60)
        self.add_sql_comment("STANOWISKO (POSITION) - DaneKadMod")
        self.add_sql_comment("IF EXISTS UPDATE ELSE INSERT")
        self.add_sql_comment("=" * 60)

        count = 0
        stanowisko_map = {}
        dkm_id_to_name = {}

        max_existing_id = 0
        danekmod_path = Path(__file__).parent / "sch" / "DaneKadMod.csv"
        if danekmod_path.exists():
            with open(danekmod_path, "r", encoding="utf-8", newline="") as f:
                reader = csv.reader(f, delimiter=",")
                next(reader, None)
                for row in reader:
                    if len(row) < 3:
                        continue
                    dkm_id = self.parse_int(row[0])
                    rodzaj = row[1].strip()
                    if dkm_id and rodzaj == "1":
                        max_existing_id = max(max_existing_id, dkm_id)

        next_id = max(max_existing_id + 1, 43)
        console.print(
            f"[cyan]Max existing DaneKadMod ID: {max_existing_id}, Starting from: {next_id}[/cyan]"
        )

        # NO DELETE - only safe MERGE
        self.sql_buffer.append("SET IDENTITY_INSERT CDN.DaneKadMod ON;")
        self.sql_buffer.append("")

        for stanowisko_id, nazwa in sorted(stanowiska.items()):
            if not nazwa:
                continue

            dkm_id = next_id
            next_id += 1

            nazwa_escaped = nazwa[:40].replace("'", "''")
            prefix = f"StanowiskoID {stanowisko_id}: "
            max_opis_length = 50
            max_nazwa_length = max(1, max_opis_length - len(prefix))  # Ensure at least 1 char
            nazwa_short_escaped = nazwa[:max_nazwa_length].replace("'", "''")

            sql = (
                f"IF EXISTS (SELECT 1 FROM CDN.DaneKadMod WHERE DKM_DkmId = {dkm_id}) "
                f"BEGIN "
                f"  UPDATE CDN.DaneKadMod SET "
                f"    DKM_Rodzaj = 1, "
                f"    DKM_Nazwa = N'{nazwa_escaped}', "
                f"    DKM_Opis = N'{prefix}{nazwa_short_escaped}' "
                f"  WHERE DKM_DkmId = {dkm_id}; "
                f"END "
                f"ELSE "
                f"BEGIN "
                f"  INSERT INTO CDN.DaneKadMod (DKM_DkmId, DKM_Rodzaj, DKM_Nazwa, DKM_Opis, DKM_Robotnicze, DKM_ZjeId, DKM_ImportRowId) "
                f"  VALUES ({dkm_id}, 1, N'{nazwa_escaped}', "
                f"  N'{prefix}{nazwa_short_escaped}', 0, 0, N'{self.generate_guid()}'); "
                f"END"
            )

            comment = f"StanowiskoID {stanowisko_id}: {nazwa} (DKM_DkmId: {dkm_id})"
            self.sql_buffer.append(f"\n-- {comment}")
            self.sql_buffer.append(sql)
            self.stats["inserted"] = self.stats.get("inserted", 0) + 1

            stanowisko_map[str(stanowisko_id)] = dkm_id
            dkm_id_to_name[dkm_id] = nazwa
            count += 1

        self.sql_buffer.append("")
        self.sql_buffer.append("SET IDENTITY_INSERT CDN.DaneKadMod OFF;")
        self.sql_buffer.append("")

        console.print(
            f"[green]Generated {count} Stanowisko records in DaneKadMod (safe merge)[/green]"
        )

        self.stanowisko_map = stanowisko_map
        self.dkm_id_to_name = dkm_id_to_name
        return stanowisko_map, dkm_id_to_name

    def _extract_stanowiska(self, csv_filepath: Path) -> dict:
        """Extract unique StanowiskoID codes and descriptions from CSV file"""
        stanowiska = {}
        with open(csv_filepath, "r", encoding="utf-8-sig") as f:
            reader = csv.DictReader(f, delimiter=",")
            for row in reader:
                if row.get("TypRekordu") == "STANOW":
                    stanowisko_id = row.get("StanowiskoID", "").strip()
                    nazwa_stanowiska = row.get("NazwaStanowiska", "").strip()
                    if stanowisko_id and stanowisko_id != "-1" and nazwa_stanowiska:
                        stanowisko_id_int = self.parse_int(stanowisko_id)
                        if stanowisko_id_int:
                            stanowiska[stanowisko_id_int] = nazwa_stanowiska
        return stanowiska
