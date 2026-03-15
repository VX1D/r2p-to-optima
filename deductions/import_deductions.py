"""
Import deductions/enforcement data from EXPORT files.
Maps R2P ODLICZ data to CDN.ZajeciaWynagr (Employee Enforcement)
"""

import sys
from pathlib import Path
from typing import List, Dict
from datetime import datetime

sys.path.insert(0, str(Path(__file__).parent.parent))
from base_importer import BaseImporter, console


class DeductionsImporter(BaseImporter):
    """Generate SQL for deductions/enforcement records from ODLICZ data"""

    def generate_sql(self, deductions_records: List[Dict[str, str]]):
        """Generate SQL INSERT statements for deductions/enforcement records"""
        if not deductions_records:
            console.print("[yellow]No deduction records to process[/yellow]")
            return
            
        console.rule("[bold yellow]Generating Deductions SQL[/bold yellow]")
        console.print(f"[cyan]Processing {len(deductions_records)} deduction records[/cyan]\n")
        
        self.add_sql_comment("=" * 60)
        self.add_sql_comment("DEDUCTIONS/ENFORCEMENT RECORDS - CDN.ZajeciaWynagr")
        self.add_sql_comment("Source: ODLICZ (deductions/potracenia/komornik)")
        self.add_sql_comment("=" * 60)
        
        count = 0
        for record in deductions_records:
            if self._process_record(record):
                count += 1
        
        console.print(f"[green]Generated {count} deduction/enforcement records[/green]")
    
    def _process_record(self, record: Dict[str, str]) -> bool:
        """Process a single deduction/enforcement record"""
        
        pesel = self.get_value(record, "PESEL", "").strip()[:11]
        nazwisko = self.get_value(record, "Nazwisko", "").strip()
        imie = self.get_value(record, "Imie", "").strip()
        pracownik_id = self.get_value(record, "PracownikID", "").strip()
        
        name_key = f"{nazwisko.lower()}_{imie.lower()}" if nazwisko and imie else None
        pra_id = self.pra_id_cache.get(pesel) or self.pra_id_cache.get(name_key) or self.pra_id_cache.get(pracownik_id)
        
        if not pra_id:
            self.add_sql_comment(f"WARNING: Cannot find employee {nazwisko} {imie} (PESEL: {pesel}) for deduction")
            return False
        
        data = self.get_value(record, "Data", "")
        opis = self.get_value(record, "Opis", "")
        kwota_str = self.get_value(record, "Kwota", "0")
        kwota = self.parse_decimal(kwota_str) or 0.0
        
        odbiorca11 = self.get_value(record, "Odbiorca11", "")
        odbiorca12 = self.get_value(record, "Odbiorca12", "")
        odbiorca21 = self.get_value(record, "Odbiorca21", "")
        odbiorca22 = self.get_value(record, "Odbiorca22", "")
        
        enforcement_data = {
            "ZAW_ZawId": self.get_next_id("zaw_id"),
            "ZAW_PraId": pra_id,
            "ZAW_KntId": 0,  # Will be linked to contractor if available
            "ZAW_TwpId": 0,  # Type of enforcement
            "ZAW_Sygnatura": "",  # Case number if available
            "ZAW_DataDecyzji": self.parse_date(data) if data else datetime.now().strftime("%Y-%m-%d"),
            "ZAW_Nieaktywne": 0,
            "ZAW_BnaId": None,
            "ZAW_RachunekNr": odbiorca11[:50] if odbiorca11 else None,
            "ZAW_RachunekNr0": odbiorca12[:50] if odbiorca12 else None,
            "ZAW_IBAN": 0,
            "ZAW_Nazwa": odbiorca21[:100] if odbiorca21 else (opis[:100] if opis else "Potrącenie"),
            "ZAW_Opis": opis[:255] if opis else "",
            "ZAW_Rodzaj": 1,  # Default type
            "ZAW_Wartosc": kwota,
            "ZAW_Splacono": 0.0,
            "ZAW_DataOd": self.parse_date(data) if data else datetime.now().strftime("%Y-%m-%d"),
            "ZAW_DataDo": None,
            "ZAW_Umowa": 0,
            "ZAW_UmowaOgranicz": 0,
            "ZAW_UmowaOgraniczKwota": None,
            "ZAW_UmowaOgraniczProcent": None,
            "ZAW_Priorytet": 0,
            "ZAW_Splacone": 0,
            "ZAW_SplaconeCale": 0,
            "ZAW_IloscGodzin": None,
            "ZAW_RodzajCzasuPracy": 0,
            "ZAW_ProcWynZgodnyGrupa": 0,
            "ZAW_OpeZalId": 0,
            "ZAW_StaZalId": 0,
            "ZAW_TS_Zal": datetime.now(),
            "ZAW_OpeModId": 0,
            "ZAW_StaModId": 0,
            "ZAW_TS_Mod": datetime.now(),
            "ZAW_OpeModKod": "ADMIN",
            "ZAW_OpeModNazwisko": "Administrator",
            "ZAW_OpeZalKod": "ADMIN",
            "ZAW_OpeZalNazwisko": "Administrator",
            "ZAW_ImportRowId": self.generate_guid(),
        }
        
        comment = f"Deduction: {nazwisko} {imie} - {opis} ({kwota} PLN)"
        self.insert_record("CDN.ZajeciaWynagr", enforcement_data, comment)
        return True
