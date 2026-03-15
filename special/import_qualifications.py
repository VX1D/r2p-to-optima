"""Import Uprawnienia (Qualifications) from dumped data."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from base_importer import BaseImporter, console


class QualificationsImporter(BaseImporter):
    """Import employee qualifications"""

    def import_data(self, csv_path: Path):
        """Import qualifications from CSV"""
        if not csv_path.exists():
            console.print(f"[bold red]File not found: {csv_path}[/bold red]")
            return

        console.rule(f"[bold blue]Importing Uprawnienia[/bold blue]")
        records = self.read_csv_file(csv_path)
        console.print(f"Found [bold cyan]{len(records)}[/bold cyan] records")

        for record in records:
            upr_id = self.parse_int(self.get_value(record, "UPR_UprId"))
            pra_id = self.parse_int(self.get_value(record, "UPR_PraId"))
            if not upr_id or not pra_id:
                continue

            check_pra = text("SELECT 1 FROM CDN.PracKod WHERE PRA_PraId = :pra_id")
            if not self.connection.execute(check_pra, {"pra_id": pra_id}).fetchone():
                console.print(
                    f"[yellow]Warning: PRA_PraId {pra_id} not found, skipping[/yellow]"
                )
                self.stats["skipped"] += 1
                continue

            check_query = text(
                "SELECT 1 FROM CDN.Uprawnienia WHERE UPR_UprId = :upr_id"
            )
            if self.connection.execute(check_query, {"upr_id": upr_id}).fetchone():
                self.stats["skipped"] += 1
                continue

            data = {
                "UPR_UprId": upr_id,
                "UPR_PraId": pra_id,
                "UPR_DkmId": self.parse_int(self.get_value(record, "UPR_DkmId")),
                "UPR_Rodzaj": self.parse_int(self.get_value(record, "UPR_Rodzaj")) or 1,
                "UPR_Nazwa": self.get_value(record, "UPR_Nazwa")[:100],
                "UPR_WymagLubMowa": self.parse_int(
                    self.get_value(record, "UPR_WymagLubMowa")
                )
                or 0,
                "UPR_UkonLubPismo": self.parse_int(
                    self.get_value(record, "UPR_UkonLubPismo")
                )
                or 0,
                "UPR_StMowa": self.parse_int(self.get_value(record, "UPR_StMowa")) or 0,
                "UPR_StPismo": self.parse_int(self.get_value(record, "UPR_StPismo"))
                or 0,
                "UPR_KursOd": self.parse_date(self.get_value(record, "UPR_KursOd")),
                "UPR_KursDo": self.parse_date(self.get_value(record, "UPR_KursDo")),
                "UPR_KursTermin": self.parse_date(
                    self.get_value(record, "UPR_KursTermin")
                ),
                "UPR_Opis": self.get_value(record, "UPR_Opis")[:255],
                "UPR_Przypomnienie": self.parse_int(
                    self.get_value(record, "UPR_Przypomnienie")
                )
                or 0,
                "UPR_Zrodlo": self.parse_int(self.get_value(record, "UPR_Zrodlo")) or 0,
                "UPR_OpeZalId": self.parse_int(self.get_value(record, "UPR_OpeZalId"))
                or 0,
                "UPR_StaZalId": self.parse_int(self.get_value(record, "UPR_StaZalId"))
                or 0,
                "UPR_TS_Zal": self.parse_date(self.get_value(record, "UPR_TS_Zal")),
                "UPR_OpeModId": self.parse_int(self.get_value(record, "UPR_OpeModId"))
                or 0,
                "UPR_StaModId": self.parse_int(self.get_value(record, "UPR_StaModId"))
                or 0,
                "UPR_TS_Mod": self.parse_date(self.get_value(record, "UPR_TS_Mod")),
                "UPR_OpeModKod": self.get_value(record, "UPR_OpeModKod")[:20],
                "UPR_OpeModNazwisko": self.get_value(record, "UPR_OpeModNazwisko")[:50],
                "UPR_OpeZalKod": self.get_value(record, "UPR_OpeZalKod")[:20],
                "UPR_OpeZalNazwisko": self.get_value(record, "UPR_OpeZalNazwisko")[:50],
                "UPR_ImportRowId": self.get_value(record, "UPR_ImportRowId")[:50],
                "UPR_Nieaktywne": self.parse_int(
                    self.get_value(record, "UPR_Nieaktywne")
                )
                or 0,
            }

            data = self.truncate_data(data, "CDN.Uprawnienia")

            try:
                cols = list(data.keys())
                placeholders = [f":{c}" for c in cols]
                query = text(
                    f"INSERT INTO CDN.Uprawnienia ({', '.join(cols)}) VALUES ({', '.join(placeholders)})"
                )
                self.connection.execute(query, data)
                self.stats["imported"] += 1
            except Exception as e:
                if "2601" in str(e):
                    self.stats["skipped"] += 1
                else:
                    self.log_unique_error(f"Error importing UPR_UprId {upr_id}: {e}")
                    self.stats["errors"] += 1

        self.commit()
        self.print_stats("Uprawnienia")
