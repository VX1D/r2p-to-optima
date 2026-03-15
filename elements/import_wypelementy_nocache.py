"""WypElementy importer - parses NPOZLIST and generates SQL INSERT statements."""

import sys
from pathlib import Path
from typing import List, Dict
from datetime import datetime

sys.path.insert(0, str(Path(__file__).parent.parent))
from base_importer import BaseImporter, console


class WypElementyNocacheImporter(BaseImporter):
    """Generate SQL for WypElementy (payment elements) from NPOZLIST records."""

    def generate_sql(self, npozlist_records: List[Dict[str, str]]):
        """Generate SQL INSERT statements for WypElementy"""
        
        if not npozlist_records:
            console.print("[yellow]No NPOZLIST records for WypElementy[/yellow]")
            return
        
        console.rule("[bold yellow]Generating WypElementy SQL[/bold yellow]")
        console.print(f"[cyan]Processing {len(npozlist_records)} NPOZLIST records[/cyan]\n")
        
        self.add_sql_comment("=" * 60)
        self.add_sql_comment("WYPLEMENTY (Payment Elements)")
        self.add_sql_comment("Source: NPOZLIST (ZUS contributions and taxes)")
        self.add_sql_comment("=" * 60)
        
        count = 0
        for record in npozlist_records:
            if self._process_record(record):
                count += 1
        
        console.print(f"[green]Generated {count} WypElementy records[/green]")
    
    def _process_record(self, record: Dict[str, str]) -> bool:
        """Process a single NPOZLIST record and generate SQL"""
        
        pracownik_id = record.get('PracownikID', '').strip()
        nazwisko = record.get('Nazwisko', '').strip().replace("'", "''")
        imie = record.get('Imie', '').strip().replace("'", "''")
        pesel = record.get('PESEL', '').strip()[:11]
        
        if not pracownik_id:
            return False
        
        sql = f"""
-- WypElementy for {imie} {nazwisko} (ID: {pracownik_id})
INSERT INTO CDN.WypElementy (
    WPE_WplId, WPE_PraId, WPE_TwpId, WPE_Nazwa,
    WPE_Wartosc, WPE_Ulga, WPE_Koszty, WPE_ZalFis, WPE_NalFis,
    WPE_PodstEmer, WPE_PodstRent, WPE_PodstChor, WPE_PodstWypad,
    WPE_PodstFP, WPE_PodstFGSP, WPE_PodstZdrow, WPE_PodstFEP,
    WPE_SklEmerPrac, WPE_SklRentPrac, WPE_SklChorPrac,
    WPE_SklEmerFirma, WPE_SklRentFirma, WPE_SklWypadFirma,
    WPE_SklZdrowPrac, WPE_SklZdrowFirma, WPE_SklZdrowSuma,
    WPE_SklFP, WPE_SklFGSP, WPE_SklFEP,
    WPE_SklPPKPrac1, WPE_SklPPKPrac2, WPE_SklPPKFirma1, WPE_SklPPKFirma2,
    WPE_NrZUS, WPE_TyUb, WPE_KategoriaOpis, WPE_Temp,
    WPE_Waluta, WPE_WartoscWal, WPE_Netto, WPE_NettoWal,
    WPE_Archiwalny, WPE_KosztyBezFIS,
    WPE_TS_Zal, WPE_TS_Mod,
    WPE_OpeModKod, WPE_OpeModNazwisko, WPE_OpeZalKod, WPE_OpeZalNazwisko
)
SELECT 
    w.WPL_WplId,
    p.PRA_PraId,
    1,
    N'Składki ZUS i podatki',
    0,
    {str(self.parse_decimal(record.get('UlgaPodat', '0')) or 0)},
    {str(self.parse_decimal(record.get('KosztyUzysku', '0')) or 0)},
    {str(self.parse_decimal(record.get('PodatekDochodowy', '0')) or 0)},
    {str(self.parse_decimal(record.get('PodatekDochodowy', '0')) or 0)},
    {str(self.parse_decimal(record.get('PodstWymEmer', '0')) or 0)},
    {str(self.parse_decimal(record.get('PodstWymRent', '0')) or 0)},
    {str(self.parse_decimal(record.get('PodstWymChor', '0')) or 0)},
    {str(self.parse_decimal(record.get('PodstWymWypad', '0')) or 0)},
    {str(self.parse_decimal(record.get('PodstFP', '0')) or 0)},
    {str(self.parse_decimal(record.get('PodstFGSP', '0')) or 0)},
    {str(self.parse_decimal(record.get('PodstWymZdr', '0')) or 0)},
    {str(self.parse_decimal(record.get('PodstFEP', '0')) or 0)},
    {str(self.parse_decimal(record.get('SklPracEmer', '0')) or 0)},
    {str(self.parse_decimal(record.get('SklPracRent', '0')) or 0)},
    {str(self.parse_decimal(record.get('SklPracChor', '0')) or 0)},
    {str(self.parse_decimal(record.get('SklZaklEmer', '0')) or 0)},
    {str(self.parse_decimal(record.get('SklZaklRent', '0')) or 0)},
    {str(self.parse_decimal(record.get('SklZaklWypad', '0')) or 0)},
    {str(self.parse_decimal(record.get('SklZdrowPrac', '0')) or 0)},
    0,
    {str(self.parse_decimal(record.get('SklZdrowSuma', '0')) or 0)},
    {str(self.parse_decimal(record.get('SklFP', '0')) or 0)},
    {str(self.parse_decimal(record.get('SklFGSP', '0')) or 0)},
    {str(self.parse_decimal(record.get('SklFEP', '0')) or 0)},
    {str(self.parse_decimal(record.get('PPKPracPodst', '0')) or 0)},
    {str(self.parse_decimal(record.get('PPKPracDodat', '0')) or 0)},
    {str(self.parse_decimal(record.get('PPKZaklPodst', '0')) or 0)},
    {str(self.parse_decimal(record.get('PPKZaklDodat', '0')) or 0)},
    191, 11000, N'', 0, N'PLN', 0, 0, 0, 0, 0,
    GETDATE(), GETDATE(), N'ADMIN', N'Administrator', N'ADMIN', N'Administrator'
FROM CDN.Wyplaty w
JOIN CDN.PracKod p ON w.WPL_PraId = p.PRA_PraId
WHERE p.PRA_Kod LIKE N'%{nazwisko}_{imie}%'
  AND NOT EXISTS (
      SELECT 1 FROM CDN.WypElementy we 
      WHERE we.WPE_WplId = w.WPL_WplId 
      AND we.WPE_Nazwa = N'Składki ZUS i podatki'
  );
"""
        
        self.sql_buffer.append(sql)
        return True
    
