"""
Import sick leave and allowance records from EXPORT files.
Maps R2P KART_ZAS data to CDN.PracNieobec
"""

import sys
from pathlib import Path
from typing import List, Dict, Optional
from datetime import datetime

sys.path.insert(0, str(Path(__file__).parent.parent))
from base_importer import BaseImporter, console


class SickLeaveImporter(BaseImporter):
    """Generate SQL for sick leave records from KART_ZAS data"""

    def generate_sql(self, sick_leave_records: List[Dict[str, str]]):
        """Generate SQL INSERT statements for sick leave records"""
        if not sick_leave_records:
            return
            
        console.rule("[bold yellow]Generating Sick Leave SQL[/bold yellow]")
        console.print(f"[cyan]Processing {len(sick_leave_records)} sick leave records[/cyan]\n")
        
        self.add_sql_comment("=" * 60)
        self.add_sql_comment("SICK LEAVE RECORDS - CDN.PracNieobec")
        self.add_sql_comment("Source: KART_ZAS (sick leave/allowances)")
        self.add_sql_comment("=" * 60)
        
        count = 0
        for record in sick_leave_records:
            if self._process_record(record):
                count += 1
        
        console.print(f"[green]Generated {count} sick leave records[/green]")
    
    def _process_record(self, record: Dict[str, str]) -> bool:
        """Process a single sick leave record"""
        
        pesel = self.get_value(record, "PESEL", "").strip()[:11]
        nazwisko = self.get_value(record, "Nazwisko", "").strip()
        imie = self.get_value(record, "Imie", "").strip()
        
        name_key = f"{nazwisko.lower()}_{imie.lower()}" if nazwisko and imie else None
        pra_id = self.pra_id_cache.get(pesel) or self.pra_id_cache.get(name_key)
        
        if not pra_id:
            self.add_sql_comment(f"WARNING: Cannot find employee {nazwisko} {imie}")
            return False
        
        data_od = self._parse_date(self.get_value(record, "DataOd"))
        data_do = self._parse_date(self.get_value(record, "DataDo"))
        
        if not data_od:
            return False
        
        ilosc_dni = self.parse_int(self.get_value(record, "IloscDni", "0")) or 1
        kod_choroby = self.get_value(record, "KodChoroby", "")
        procent = self.parse_int(self.get_value(record, "Procent", "100")) or 100
        
        data = {
            "PNB_PnbId": self.get_next_id("pnb_id"),
            "PNB_PraId": pra_id,
            "PNB_TnbId": 1,  # Default sick leave type
            "PNB_TyuId": 1,  # Default insurance title
            "PNB_Tryb": 0,
            "PNB_OkresOd": data_od,
            "PNB_OkresDo": data_do or data_od,
            "PNB_Opis": f"Zwolnienie lekarskie - {kod_choroby}"[:253] if kod_choroby else "Zwolnienie lekarskie",
            "PNB_Seria": self.get_value(record, "Seria", "")[:10],
            "PNB_Numer": self.get_value(record, "Numer", "")[:50],
            "PNB_KodNieobecnosci": kod_choroby[:20] if kod_choroby else None,
            "PNB_DniPracy": ilosc_dni,
            "PNB_DniKalend": ilosc_dni,
            "PNB_Calodzienna": 1,
            "PNB_PomnZasilek": 1 if self.get_value(record, "ZUS") == "1" else 0,
            "PNB_TS_Zal": datetime.now(),
            "PNB_TS_Mod": datetime.now(),
            "PNB_OpeModKod": "ADMIN",
            "PNB_OpeZalKod": "ADMIN",
            "PNB_Zrodlo": 0,
        }
        
        comment = f"Sick leave: {nazwisko} {imie} ({data_od} - {data_do})"
        self.insert_record("CDN.PracNieobec", data, comment)
        return True
    
    def _parse_date(self, date_str: str) -> Optional[str]:
        """Parse date string to YYYY-MM-DD format"""
        if not date_str:
            return None
        
        date_str = str(date_str).strip()
        
        for fmt in ("%Y-%m-%d", "%d.%m.%Y", "%m/%d/%Y"):
            try:
                dt = datetime.strptime(date_str, fmt)
                return dt.strftime("%Y-%m-%d")
            except ValueError:
                continue
        
        return None
