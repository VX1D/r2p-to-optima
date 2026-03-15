"""Import WypElementy (Payment Elements) from dumped data."""

import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from base_importer import BaseImporter, console


class PaymentElementsImporter(BaseImporter):
    """Import payment elements (salary breakdown)"""

    def import_data(self, csv_path: Path):
        """Import payment elements from CSV"""
        if not csv_path.exists():
            console.print(f"[bold red]File not found: {csv_path}[/bold red]")
            return

        console.rule(f"[bold blue]Importing WypElementy[/bold blue]")
        records = self.read_csv_file(csv_path)
        console.print(f"Found [bold cyan]{len(records)}[/bold cyan] records")

        for record in records:
            wpe_id = self.parse_int(self.get_value(record, "WPE_WpeId"))
            wpl_id = self.parse_int(self.get_value(record, "WPE_WplId"))
            pra_id = self.parse_int(self.get_value(record, "WPE_PraId"))
            if not wpe_id or not wpl_id or not pra_id:
                continue

            check_wpl = text("SELECT 1 FROM CDN.Wyplaty WHERE WPL_WplId = :wpl_id")
            if not self.connection.execute(check_wpl, {"wpl_id": wpl_id}).fetchone():
                console.print(
                    f"[yellow]Warning: WPL_WplId {wpl_id} not found, skipping[/yellow]"
                )
                self.stats["skipped"] += 1
                continue

            check_pra = text("SELECT 1 FROM CDN.PracKod WHERE PRA_PraId = :pra_id")
            if not self.connection.execute(check_pra, {"pra_id": pra_id}).fetchone():
                self.stats["skipped"] += 1
                continue

            check_query = text(
                "SELECT 1 FROM CDN.WypElementy WHERE WPE_WpeId = :wpe_id"
            )
            if self.connection.execute(check_query, {"wpe_id": wpe_id}).fetchone():
                self.stats["skipped"] += 1
                continue

            twp_id = self.parse_int(self.get_value(record, "WPE_TwpId")) or 1
            data = {
                "WPE_WpeId": wpe_id,
                "WPE_WplId": wpl_id,
                "WPE_PraId": pra_id,
                "WPE_TwpId": twp_id,
                "WPE_Nazwa": self.get_value(record, "WPE_Nazwa")[:100],
                "WPE_Wartosc": self.parse_decimal(self.get_value(record, "WPE_Wartosc"))
                or 0,
                "WPE_Ulga": self.parse_decimal(self.get_value(record, "WPE_Ulga")) or 0,
                "WPE_Koszty": self.parse_decimal(self.get_value(record, "WPE_Koszty"))
                or 0,
                "WPE_ZalFis": self.parse_decimal(self.get_value(record, "WPE_ZalFis"))
                or 0,
                "WPE_NalFis": self.parse_decimal(self.get_value(record, "WPE_NalFis"))
                or 0,
                "WPE_PodstEmer": self.parse_decimal(
                    self.get_value(record, "WPE_PodstEmer")
                )
                or 0,
                "WPE_PodstRent": self.parse_decimal(
                    self.get_value(record, "WPE_PodstRent")
                )
                or 0,
                "WPE_PodstChor": self.parse_decimal(
                    self.get_value(record, "WPE_PodstChor")
                )
                or 0,
                "WPE_PodstWypad": self.parse_decimal(
                    self.get_value(record, "WPE_PodstWypad")
                )
                or 0,
                "WPE_PodstFP": self.parse_decimal(self.get_value(record, "WPE_PodstFP"))
                or 0,
                "WPE_PodstFGSP": self.parse_decimal(
                    self.get_value(record, "WPE_PodstFGSP")
                )
                or 0,
                "WPE_PodstZdrow": self.parse_decimal(
                    self.get_value(record, "WPE_PodstZdrow")
                )
                or 0,
                "WPE_SklEmerPrac": self.parse_decimal(
                    self.get_value(record, "WPE_SklEmerPrac")
                )
                or 0,
                "WPE_SklEmerFirma": self.parse_decimal(
                    self.get_value(record, "WPE_SklEmerFirma")
                )
                or 0,
                "WPE_SklRentPrac": self.parse_decimal(
                    self.get_value(record, "WPE_SklRentPrac")
                )
                or 0,
                "WPE_SklRentFirma": self.parse_decimal(
                    self.get_value(record, "WPE_SklRentFirma")
                )
                or 0,
                "WPE_SklChorPrac": self.parse_decimal(
                    self.get_value(record, "WPE_SklChorPrac")
                )
                or 0,
                "WPE_SklChorFirma": self.parse_decimal(
                    self.get_value(record, "WPE_SklChorFirma")
                )
                or 0,
                "WPE_SklWypadPrac": self.parse_decimal(
                    self.get_value(record, "WPE_SklWypadPrac")
                )
                or 0,
                "WPE_SklWypadFirma": self.parse_decimal(
                    self.get_value(record, "WPE_SklWypadFirma")
                )
                or 0,
                "WPE_SklFP": self.parse_decimal(self.get_value(record, "WPE_SklFP"))
                or 0,
                "WPE_SklFGSP": self.parse_decimal(self.get_value(record, "WPE_SklFGSP"))
                or 0,
                "WPE_Korekta": self.parse_int(self.get_value(record, "WPE_Korekta"))
                or 0,
                "WPE_Brutto50": self.parse_decimal(
                    self.get_value(record, "WPE_Brutto50")
                )
                or 0,
                "WPE_Koszty50": self.parse_decimal(
                    self.get_value(record, "WPE_Koszty50")
                )
                or 0,
                "WPE_NrZUS": self.get_value(record, "WPE_NrZUS")[:30],
                "WPE_TyUb": self.parse_int(self.get_value(record, "WPE_TyUb")),
                "WPE_SklZdrowPrac": self.parse_decimal(
                    self.get_value(record, "WPE_SklZdrowPrac")
                )
                or 0,
                "WPE_SklZdrowFirma": self.parse_decimal(
                    self.get_value(record, "WPE_SklZdrowFirma")
                )
                or 0,
                "WPE_SklZdrowSuma": self.parse_decimal(
                    self.get_value(record, "WPE_SklZdrowSuma")
                )
                or 0,
                "WPE_KatId": self.parse_int(self.get_value(record, "WPE_KatId")) or 0,
                "WPE_KategoriaOpis": self.get_value(record, "WPE_KategoriaOpis")[:255],
                "WPE_Temp": self.parse_int(self.get_value(record, "WPE_Temp")) or 0,
                "WPE_PodstFEP": self.parse_decimal(
                    self.get_value(record, "WPE_PodstFEP")
                )
                or 0,
                "WPE_SklFEP": self.parse_decimal(self.get_value(record, "WPE_SklFEP"))
                or 0,
                "WPE_Waluta": self.get_value(record, "WPE_Waluta")[:4],
                "WPE_WartoscWal": self.parse_decimal(
                    self.get_value(record, "WPE_WartoscWal")
                )
                or 0,
                "WPE_Netto": self.parse_decimal(self.get_value(record, "WPE_Netto"))
                or 0,
                "WPE_NettoWal": self.parse_decimal(
                    self.get_value(record, "WPE_NettoWal")
                )
                or 0,
                "WPE_Przychod50": self.parse_decimal(
                    self.get_value(record, "WPE_Przychod50")
                )
                or 0,
                "WPE_Archiwalny": self.parse_int(
                    self.get_value(record, "WPE_Archiwalny")
                )
                or 0,
                "WPE_KosztyBezFIS": self.parse_decimal(
                    self.get_value(record, "WPE_KosztyBezFIS")
                )
                or 0,
                "WPE_OpeZalId": self.parse_int(self.get_value(record, "WPE_OpeZalId"))
                or 0,
                "WPE_StaZalId": self.parse_int(self.get_value(record, "WPE_StaZalId"))
                or 0,
                "WPE_TS_Zal": self.parse_date(self.get_value(record, "WPE_TS_Zal"))
                or datetime.now(),
                "WPE_OpeModId": self.parse_int(self.get_value(record, "WPE_OpeModId"))
                or 0,
                "WPE_StaModId": self.parse_int(self.get_value(record, "WPE_StaModId"))
                or 0,
                "WPE_TS_Mod": self.parse_date(self.get_value(record, "WPE_TS_Mod"))
                or datetime.now(),
                "WPE_OpeModKod": self.get_value(record, "WPE_OpeModKod")[:20],
                "WPE_OpeModNazwisko": self.get_value(record, "WPE_OpeModNazwisko")[:50],
                "WPE_OpeZalKod": self.get_value(record, "WPE_OpeZalKod")[:20],
                "WPE_OpeZalNazwisko": self.get_value(record, "WPE_OpeZalNazwisko")[:50],
            }

            data = self.truncate_data(data, "CDN.WypElementy")

            try:
                cols = list(data.keys())
                placeholders = [f":{c}" for c in cols]
                query = text(
                    f"INSERT INTO CDN.WypElementy ({', '.join(cols)}) VALUES ({', '.join(placeholders)})"
                )
                self.connection.execute(query, data)
                self.stats["imported"] += 1
            except Exception as e:
                if "2601" in str(e):
                    self.stats["skipped"] += 1
                else:
                    self.log_unique_error(f"Error importing WPE_WpeId {wpe_id}: {e}")
                    self.stats["errors"] += 1

        self.commit()
        self.print_stats("WypElementy")
