"""
Import PracNieobec (Employee Absences) from dumped data
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from base_importer import BaseImporter, console


class AbsencesImporter(BaseImporter):
    """Import employee absences"""

    def import_data(self, csv_path: Path):
        """Import absences from CSV"""
        if not csv_path.exists():
            console.print(f"[bold red]File not found: {csv_path}[/bold red]")
            return

        console.rule(f"[bold blue]Importing PracNieobec[/bold blue]")
        records = self.read_csv_file(csv_path)
        console.print(f"Found [bold cyan]{len(records)}[/bold cyan] records")

        for record in records:
            pnb_id = self.parse_int(self.get_value(record, "PNB_PnbId"))
            pra_id = self.parse_int(self.get_value(record, "PNB_PraId"))
            if not pnb_id or not pra_id:
                continue

            check_pra = text("SELECT 1 FROM CDN.PracKod WHERE PRA_PraId = :pra_id")
            if not self.connection.execute(check_pra, {"pra_id": pra_id}).fetchone():
                console.print(
                    f"[yellow]Warning: PRA_PraId {pra_id} not found, skipping[/yellow]"
                )
                self.stats["skipped"] += 1
                continue

            check_query = text(
                "SELECT 1 FROM CDN.PracNieobec WHERE PNB_PnbId = :pnb_id"
            )
            if self.connection.execute(check_query, {"pnb_id": pnb_id}).fetchone():
                self.stats["skipped"] += 1
                continue

            data = {
                "PNB_PnbId": pnb_id,
                "PNB_PraId": pra_id,
                "PNB_TnbId": self.parse_int(self.get_value(record, "PNB_TnbId")),
                "PNB_TyuId": self.parse_int(self.get_value(record, "PNB_TyuId"))
                or 99999,
                "PNB_ParentId": self.parse_int(self.get_value(record, "PNB_ParentId"))
                or 0,
                "PNB_Tryb": self.parse_int(self.get_value(record, "PNB_Tryb")) or 0,
                "PNB_NaPodstPoprzNB": self.parse_int(
                    self.get_value(record, "PNB_NaPodstPoprzNB")
                )
                or 0,
                "PNB_OkresOd": self.parse_date(self.get_value(record, "PNB_OkresOd")),
                "PNB_Seria": self.get_value(record, "PNB_Seria")[:20],
                "PNB_Numer": self.get_value(record, "PNB_Numer")[:50],
                "PNB_OkresDo": self.parse_date(self.get_value(record, "PNB_OkresDo")),
                "PNB_Opis": self.get_value(record, "PNB_Opis")[:255],
                "PNB_RozliczWDniu": self.parse_int(
                    self.get_value(record, "PNB_RozliczWDniu")
                )
                or 0,
                "PNB_RozliczData": self.parse_date(
                    self.get_value(record, "PNB_RozliczData")
                ),
                "PNB_KodNieobecnosci": self.get_value(record, "PNB_KodNieobecnosci")[
                    :20
                ],
                "PNB_ZwolnWystawione": self.parse_int(
                    self.get_value(record, "PNB_ZwolnWystawione")
                )
                or 0,
                "PNB_ZwolnDostarczone": self.parse_int(
                    self.get_value(record, "PNB_ZwolnDostarczone")
                )
                or 0,
                "PNB_PomnZasilek": self.parse_int(
                    self.get_value(record, "PNB_PomnZasilek")
                )
                or 0,
                "PNB_PrzedluzenieOZ": self.parse_int(
                    self.get_value(record, "PNB_PrzedluzenieOZ")
                )
                or 0,
                "PNB_KontynuacjaOZ": self.parse_int(
                    self.get_value(record, "PNB_KontynuacjaOZ")
                )
                or 0,
                "PNB_PierwszyDzienChor": self.parse_int(
                    self.get_value(record, "PNB_PierwszyDzienChor")
                )
                or 0,
                "PNB_UrlopNaZadanie": self.parse_int(
                    self.get_value(record, "PNB_UrlopNaZadanie")
                )
                or 0,
                "PNB_Przyczyna": self.get_value(record, "PNB_Przyczyna")[:255],
                "PNB_DniPracy": self.parse_int(self.get_value(record, "PNB_DniPracy"))
                or 0,
                "PNB_DniKalend": self.parse_int(self.get_value(record, "PNB_DniKalend"))
                or 0,
                "PNB_Calodzienna": self.parse_int(
                    self.get_value(record, "PNB_Calodzienna")
                )
                or 0,
                "PNB_Godz": self.parse_int(self.get_value(record, "PNB_Godz")) or 0,
                "PNB_WymiarL": self.parse_decimal(
                    self.get_value(record, "PNB_WymiarL")
                ),
                "PNB_WymiarM": self.parse_decimal(
                    self.get_value(record, "PNB_WymiarM")
                ),
                "PNB_ZlecZasilekPIT": self.parse_int(
                    self.get_value(record, "PNB_ZlecZasilekPIT")
                )
                or 0,
                "PNB_PracaRodzic": self.parse_int(
                    self.get_value(record, "PNB_PracaRodzic")
                )
                or 0,
                "PNB_Dziecko": self.get_value(record, "PNB_Dziecko")[:100],
                "PNB_OpeZalId": self.parse_int(self.get_value(record, "PNB_OpeZalId"))
                or 0,
                "PNB_StaZalId": self.parse_int(self.get_value(record, "PNB_StaZalId"))
                or 0,
                "PNB_TS_Zal": self.parse_date(self.get_value(record, "PNB_TS_Zal")),
                "PNB_OpeModId": self.parse_int(self.get_value(record, "PNB_OpeModId"))
                or 0,
                "PNB_StaModId": self.parse_int(self.get_value(record, "PNB_StaModId"))
                or 0,
                "PNB_TS_Mod": self.parse_date(self.get_value(record, "PNB_TS_Mod")),
                "PNB_OpeModKod": self.get_value(record, "PNB_OpeModKod")[:20],
                "PNB_OpeModNazwisko": self.get_value(record, "PNB_OpeModNazwisko")[:50],
                "PNB_OpeZalKod": self.get_value(record, "PNB_OpeZalKod")[:20],
                "PNB_OpeZalNazwisko": self.get_value(record, "PNB_OpeZalNazwisko")[:50],
                "PNB_Zrodlo": self.parse_int(self.get_value(record, "PNB_Zrodlo")) or 0,
                "PNB_RdzId": self.parse_int(self.get_value(record, "PNB_RdzId")) or 0,
                "PNB_ImportRowId": self.get_value(record, "PNB_ImportRowId")[:50],
                "PNB_ZwolFPFGSP": self.parse_int(
                    self.get_value(record, "PNB_ZwolFPFGSP")
                )
                or 0,
                "PNB_Rozliczona": self.parse_int(
                    self.get_value(record, "PNB_Rozliczona")
                )
                or 0,
                "PNB_Zastepca": self.parse_int(self.get_value(record, "PNB_Zastepca"))
                or 0,
            }

            data = self.truncate_data(data, "CDN.PracNieobec")

            try:
                cols = list(data.keys())
                placeholders = [f":{c}" for c in cols]
                query = text(
                    f"INSERT INTO CDN.PracNieobec ({', '.join(cols)}) VALUES ({', '.join(placeholders)})"
                )
                self.connection.execute(query, data)
                self.stats["imported"] += 1
            except Exception as e:
                if "2601" in str(e):
                    self.stats["skipped"] += 1
                else:
                    self.log_unique_error(f"Error importing PNB_PnbId {pnb_id}: {e}")
                    self.stats["errors"] += 1

        self.commit()
        self.print_stats("PracNieobec")
