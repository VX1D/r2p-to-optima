"""
Import Wyplaty (Payments) from NPOZLIST records.

Handles companies that have:
- NPOZLIST records (ZUS contributions and taxes) with period data (Okres, NumerListyPlac)
- No WYPLATA_SZCZEGOLY records

DATE LOGIC:
  - Okres from CSV = payment month (e.g. 2025/12 = December payment)
  - DataOd/DataDo = work month = Okres - 1 (e.g. November)
  - WPL_Miesiac/Rok = Okres (payment month)
  - WPL_DataDok = 10th of Okres
  - WPL_NumerString = E/YYYY/MM/@numerS where YYYY/MM = Okres
"""

import sys
from pathlib import Path
from datetime import datetime
from typing import List, Dict
from calendar import monthrange

sys.path.insert(0, str(Path(__file__).parent.parent))
from base_importer import BaseImporter, console


class PaymentsFromNPOZLISTImporter(BaseImporter):
    """Generate SQL for Wyplaty (payments) from NPOZLIST records"""

    def generate_sql(self, npozlist_records: List[Dict[str, str]]):
        """Generate SQL INSERT statements for Wyplaty from NPOZLIST records

        Args:
            npozlist_records: NPOZLIST records containing ZUS contributions and tax data
        """
        console.rule("[bold yellow]Generating Wyplaty from NPOZLIST[/bold yellow]")

        if not npozlist_records:
            console.print("[yellow]No NPOZLIST records for Wyplaty generation[/yellow]")
            return

        console.print(
            f"[cyan]Processing {len(npozlist_records)} NPOZLIST records[/cyan]\n"
        )

        self.add_sql_comment("=" * 60)
        self.add_sql_comment("PAYMENTS FROM NPOZLIST (Wyplaty)")
        self.add_sql_comment("=" * 60)

        period_groups = self._group_by_employee_period(npozlist_records)

        if not period_groups:
            console.print(
                "[yellow]No valid period groups found in NPOZLIST records[/yellow]"
            )
            return

        console.print(
            f"[cyan]Grouped into {len(period_groups)} unique (PracownikID, Okres) combinations[/cyan]\n"
        )

        wyplaty_records = []
        global_sequence = 0

        for key, records in period_groups.items():
            pracownik_id, okres = key

            sample_record = records[0]

            try:
                parts = okres.split("/")
                if len(parts) == 2:
                    wyplata_rok = int(parts[0])
                    wyplata_miesiac = int(parts[1])
                else:
                    console.print(f"[red]Invalid Okres format: {okres}[/red]")
                    continue
            except (ValueError, IndexError) as e:
                console.print(f"[red]Error parsing Okres '{okres}': {e}[/red]")
                continue

            if wyplata_miesiac == 1:
                praca_rok = wyplata_rok - 1
                praca_miesiac = 12
            else:
                praca_rok = wyplata_rok
                praca_miesiac = wyplata_miesiac - 1

            last_day = monthrange(praca_rok, praca_miesiac)[1]
            data_od = f"{praca_rok}-{praca_miesiac:02d}-01"
            data_do = f"{praca_rok}-{praca_miesiac:02d}-{last_day}"

            data_dok = datetime(wyplata_rok, wyplata_miesiac, 10)

            pra_id = self.pra_id_cache.get(pracownik_id)
            if not pra_id:
                pesel = sample_record.get("PESEL", "").strip()[:11]
                nazwisko = sample_record.get("Nazwisko", "").strip()
                imie = sample_record.get("Imie", "").strip()

                if pesel:
                    pra_id = self.pra_id_cache.get(pesel)

                if not pra_id and nazwisko and imie:
                    name_key = f"{nazwisko.lower()}_{imie.lower()}"
                    pra_id = self.pra_id_cache.get(name_key)

                if not pra_id:
                    self.log_error(
                        f"No PRA_PraId found for PracownikID: {pracownik_id}"
                    )
                    continue

            numer_listy = sample_record.get("NumerListyPlac", "").strip()
            lpl_id = None

            if numer_listy:
                lpl_key = (numer_listy, data_od, data_do)
                lpl_id = self.lpl_id_cache.get(lpl_key)

            if not lpl_id:
                okres_key = f"OKRES_{wyplata_rok}_{wyplata_miesiac:02d}"
                lpl_id = self.lpl_id_cache.get(okres_key)

            if not lpl_id:
                self.log_error(
                    f"No LPL_LplId found for PracownikID {pracownik_id}, Okres {okres}"
                )
                continue

            global_sequence += 1
            numer_nr = global_sequence

            numer_string = f"E/{wyplata_rok}/{wyplata_miesiac:02d}/@numerS"

            wpl_id = self.get_next_id("wpl_id")

            total_wartosc = 0
            total_brutto = 0

            for record in records:
                netto = self.normalize_money(record.get("WynagrodzenieNetto", "0"))
                if netto > 0:
                    total_wartosc += netto

                brutto = self.normalize_money(record.get("WynagrodzenieBrutto", "0"))
                if brutto > 0:
                    total_brutto += brutto

            if total_wartosc == 0:
                for record in records:
                    skl_zdrow = self.parse_decimal(record.get("kasa_chor", "0")) or 0
                    skl_emer = (
                        self.parse_decimal(record.get("skl_prac_zus_e", "0")) or 0
                    )
                    skl_rent = (
                        self.parse_decimal(record.get("skl_prac_zus_r", "0")) or 0
                    )
                    skl_chor = (
                        self.parse_decimal(record.get("skl_prac_zus_c", "0")) or 0
                    )
                    podatek = (
                        self.parse_decimal(record.get("podat_doch_nalicz", "0")) or 0
                    )

                    # ROUGH HEURISTIC: No explicit netto salary in NPOZLIST, so estimate from contributions
                    # ZUS contributions ≈ 22% of gross salary. Multiplying by 2 is a rough approximation.
                    # THIS IS INACCURATE - ideally need actual salary figures from a different source.
                    total_wartosc += (
                        skl_zdrow + skl_emer + skl_rent + skl_chor + podatek
                    ) * 2

            if total_brutto == 0:
                total_brutto = total_wartosc

            total_wartosc = self.normalize_money(total_wartosc)
            total_brutto = self.normalize_money(total_brutto)

            wyplata = {
                "WPL_WplId": wpl_id,
                "WPL_PraId": pra_id,
                "WPL_LplId": lpl_id,
                "WPL_DzlId": self.config["DEFAULTS"]["DZL_ID"],
                "WPL_DdfId": self.config["DEFAULTS"]["DDF_ID"],
                "WPL_Tryb": 0,
                "WPL_ParentId": None,
                "WPL_NumerString": numer_string,
                "WPL_NumerNr": numer_nr,
                "WPL_DataDok": data_dok,
                "WPL_Wartosc": total_wartosc,
                "WPL_Miesiac": wyplata_miesiac,
                "WPL_Rok": wyplata_rok,
                "WPL_DataOd": data_od,
                "WPL_DataDo": data_do,
                "WPL_Nazwa": f"Wypłata za {praca_rok}/{praca_miesiac:02d}",
                "WPL_Zamknieta": 1,
                "WPL_KategoriaOpis": "",
                "WPL_KorektaPlatnosci": 0,
                "WPL_KorektaPola": 0,
                "WPL_Korekta": 0,
                "WPL_Archiwalna": 0,
                "WPL_UmowaDodZas": 0,
                "WPL_KursLNal": 1.0,
                "WPL_KursMNal": 1.0,
                "WPL_OddelegowanyDieta": 0,
                "WPL_KursLNalDieta": 1.0,
                "WPL_KursMNalDieta": 1.0,
                "WPL_ObnizSklPPK": 0,
                "WPL_KorektaPola2": 0,
                "WPL_PodstawaPodat1": 0,
                "WPL_PodstawaPodat2": 0,
                "WPL_ProcentPodat1": 0,
                "WPL_ProcentPodat2": 0,
                "WPL_FormaOpodatZdrow": 0,
                "WPL_DochodUbMiesZdrow": 0,
                "WPL_PrzychodBiezRokZdrow": 0,
                "WPL_PrzychodUbRokZdrow": 0,
                "WPL_Kompensata": 0,
                "WPL_WlascDochodSkala": 0,
                "WPL_WlascDochodLiniowy": 0,
                "WPL_WlascPrzychodBiezRyczalt": 0,
                "WPL_WlascPrzychodUbRyczalt": 0,
                "WPL_WlascDochodKarta": 0,
                "WPL_WlascDochodBrak": 0,
                "WPL_OddelegowanyKierowca": 0,
                "WPL_WlascKwotaPoprzRokSkala": 0,
                "WPL_WlascKwotaPoprzRokLiniowy": 0,
                "WPL_WlascKwotaPoprzRokRyczalt": 0,
                "WPL_WlascPodstZdrowRokSkala": 0,
                "WPL_WlascPodstZdrowRokLiniowy": 0,
                "WPL_WlascPodstZdrowRokRyczalt": 0,
                "WPL_WlascSumaSklZdrowSkala": 0,
                "WPL_WlascSumaSklZdrowLiniowy": 0,
                "WPL_WlascSumaSklZdrowRyczalt": 0,
                "WPL_WlascSklZdrowRokSkala": 0,
                "WPL_WlascSklZdrowRokLiniowy": 0,
                "WPL_WlascSklZdrowRokRyczalt": 0,
                "WPL_WlascDoplataSkala": 0,
                "WPL_WlascDoplataLiniowy": 0,
                "WPL_WlascDoplataRyczalt": 0,
                "WPL_WlascZwrotSkala": 0,
                "WPL_WlascZwrotLiniowy": 0,
                "WPL_WlascZwrotRyczalt": 0,
                "WPL_WlascZmianaFormyOpodat1": 0,
                "WPL_WlascZmianaFormyOpodat7": 0,
                "WPL_WlascDoplata": 0,
                "WPL_WlascZwrot": 0,
                "WPL_WlascPodlZdrowMiesSkala": 0,
                "WPL_WlascPodlZdrowMiesLiniowy": 0,
                "WPL_WlascPodlZdrowMiesRyczalt": 0,
                "WPL_WlascMinPodstZdrowSkala": 0,
                "WPL_WlascMinPodstZdrowLiniowy": 0,
                "WPL_WlascMinPodstZdrowRyczalt": 0,
                "WPL_StornId": 0,
                "WPL_ZwolZUS": 0,
                "WPL_Brutto": total_brutto,
                "WPL_WartoscWal": total_wartosc,
                "WPL_TS_Zal": datetime.now(),
                "WPL_TS_Mod": datetime.now(),
                "WPL_OpeModKod": "ADMIN",
                "WPL_OpeModNazwisko": "Administrator",
                "WPL_OpeZalKod": "ADMIN",
                "WPL_OpeZalNazwisko": "Administrator",
                "WPL_ImportRowId": self.generate_guid(),
            }

            wyplaty_records.append(wyplata)

            wpl_key = f"{pracownik_id}_{okres}"
            self.wpl_id_cache[wpl_key] = wpl_id

        if wyplaty_records:
            self.sql_buffer.append("SET IDENTITY_INSERT CDN.Wyplaty ON")
            for data in wyplaty_records:
                self.insert_record(
                    "CDN.Wyplaty",
                    data,
                    f"Payment from NPOZLIST: PraId {data['WPL_PraId']}, Okres {data['WPL_Rok']}/{data['WPL_Miesiac']:02d}",
                )
            self.sql_buffer.append("SET IDENTITY_INSERT CDN.Wyplaty OFF")
            console.print(
                f"[green]Generated {len(wyplaty_records)} Wyplaty records from NPOZLIST[/green]"
            )
        else:
            console.print("[yellow]No Wyplaty records generated from NPOZLIST[/yellow]")

    def _group_by_employee_period(
        self, records: List[Dict[str, str]]
    ) -> Dict[tuple, List[Dict[str, str]]]:
        """Group NPOZLIST records by (PracownikID, Okres)

        Returns:
            Dictionary with (pracownik_id, okres) keys and list of records as values
        """
        period_groups = {}

        for record in records:
            pracownik_id = record.get("PracownikID", "").strip()
            okres = record.get("Okres", "").strip()

            if not pracownik_id or not okres:
                continue

            key = (pracownik_id, okres)
            if key not in period_groups:
                period_groups[key] = []

            period_groups[key].append(record)

        return period_groups
