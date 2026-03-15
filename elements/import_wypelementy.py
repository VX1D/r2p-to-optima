"""WypElementy importer - generates standalone SQL with dynamic IDs."""

import sys
from pathlib import Path
from typing import List, Dict
from datetime import datetime

sys.path.insert(0, str(Path(__file__).parent.parent))
from base_importer import BaseImporter, console


class WypElementyImporter(BaseImporter):
    """Generate SQL for WypElementy (payment elements)."""

    def generate_sql(self, all_records: List[Dict[str, str]]):
        """Generate SQL for WypElementy from NPOZLIST records in export"""
        
        npozlist_records = [r for r in all_records if r.get('TypRekordu') == 'NPOZLIST']
        
        if not npozlist_records:
            console.print("[yellow]No NPOZLIST records found for WypElementy[/yellow]")
            return
        
        console.rule("[bold yellow]Generating WypElementy SQL[/bold yellow]")
        console.print(f"[cyan]Processing {len(npozlist_records)} NPOZLIST records[/cyan]\n")
        
        self.add_sql_comment("=" * 60)
        self.add_sql_comment("WYPLEMENTY (Payment Elements) from NPOZLIST")
        self.add_sql_comment("=" * 60)
        
        self.sql_buffer.append("")
        self.sql_buffer.append("-- Generate WypElementy from NPOZLIST data")
        self.sql_buffer.append("-- This links ZUS contributions and taxes to payments")
        self.sql_buffer.append("")
        
        count = 0
        for record in npozlist_records:
            if self._process_npozlist_record(record):
                count += 1
        
        console.print(f"[green]Generated {count} WypElementy records[/green]")
    
    def _process_npozlist_record(self, record: Dict[str, str]) -> bool:
        """Process a single NPOZLIST record"""

        pracownik_id = record.get('PracownikID', '').strip()
        if not pracownik_id:
            return False

        nazwisko = record.get('Nazwisko', '').strip().replace("'", "''")
        imie = record.get('Imie', '').strip().replace("'", "''")

        self.sql_buffer.append("")
        self.sql_buffer.append(f"-- WypElementy for: {imie} {nazwisko} (PracownikID: {pracownik_id})")

        insert_sql = f"""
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
    w.WPL_WplId,  -- Link to existing payment
    p.PRA_PraId,  -- Link to employee
    1,  -- Default TwpId
    N'Składki ZUS i podatki',
    0,  -- Wartosc
    {self.parse_decimal(record.get('UlgaPodat', '0')) or 0},  -- Ulga
    {self.parse_decimal(record.get('KosztyUzysku', '0')) or 0},  -- Koszty
    {self.parse_decimal(record.get('PodatekDochodowy', '0')) or 0},  -- ZalFis
    {self.parse_decimal(record.get('PodatekDochodowy', '0')) or 0},  -- NalFis
    {self.parse_decimal(record.get('PodstWymEmer', '0')) or 0},  -- PodstEmer
    {self.parse_decimal(record.get('PodstWymRent', '0')) or 0},  -- PodstRent
    {self.parse_decimal(record.get('PodstWymChor', '0')) or 0},  -- PodstChor
    {self.parse_decimal(record.get('PodstWymWypad', '0')) or 0},  -- PodstWypad
    {self.parse_decimal(record.get('PodstFP', '0')) or 0},  -- PodstFP
    {self.parse_decimal(record.get('PodstFGSP', '0')) or 0},  -- PodstFGSP
    {self.parse_decimal(record.get('PodstWymZdr', '0')) or 0},  -- PodstZdrow
    {self.parse_decimal(record.get('PodstFEP', '0')) or 0},  -- PodstFEP
    {self.parse_decimal(record.get('SklPracEmer', '0')) or 0},  -- SklEmerPrac
    {self.parse_decimal(record.get('SklPracRent', '0')) or 0},  -- SklRentPrac
    {self.parse_decimal(record.get('SklPracChor', '0')) or 0},  -- SklChorPrac
    {self.parse_decimal(record.get('SklZaklEmer', '0')) or 0},  -- SklEmerFirma
    {self.parse_decimal(record.get('SklZaklRent', '0')) or 0},  -- SklRentFirma
    {self.parse_decimal(record.get('SklZaklWypad', '0')) or 0},  -- SklWypadFirma
    {self.parse_decimal(record.get('SklZdrowPrac', '0')) or 0},  -- SklZdrowPrac
    0,  -- SklZdrowFirma
    {self.parse_decimal(record.get('SklZdrowSuma', '0')) or 0},  -- SklZdrowSuma
    {self.parse_decimal(record.get('SklFP', '0')) or 0},  -- SklFP
    {self.parse_decimal(record.get('SklFGSP', '0')) or 0},  -- SklFGSP
    {self.parse_decimal(record.get('SklFEP', '0')) or 0},  -- SklFEP
    {self.parse_decimal(record.get('PPKPracPodst', '0')) or 0},  -- SklPPKPrac1
    {self.parse_decimal(record.get('PPKPracDodat', '0')) or 0},  -- SklPPKPrac2
    {self.parse_decimal(record.get('PPKZaklPodst', '0')) or 0},  -- SklPPKFirma1
    {self.parse_decimal(record.get('PPKZaklDodat', '0')) or 0},  -- SklPPKFirma2
    191,  -- NrZUS
    11000,  -- TyUb
    '',  -- KategoriaOpis
    0,  -- Temp
    'PLN',  -- Waluta
    0,  -- WartoscWal
    0,  -- Netto
    0,  -- NettoWal
    0,  -- Archiwalny
    0,  -- KosztyBezFIS
    GETDATE(),  -- TS_Zal
    GETDATE(),  -- TS_Mod
    'ADMIN',  -- OpeModKod
    'Administrator',  -- OpeModNazwisko
    'ADMIN',  -- OpeZalKod
    'Administrator'  -- OpeZalNazwisko
FROM CDN.Wyplaty w
JOIN CDN.PracKod p ON w.WPL_PraId = p.PRA_PraId
WHERE p.PRA_Kod LIKE N'%{nazwisko}_{imie}%'
   OR (w.WPL_Nazwa LIKE N'%{nazwisko}%' AND w.WPL_Nazwa LIKE N'%{imie}%')
   AND NOT EXISTS (
       SELECT 1 FROM CDN.WypElementy we
       WHERE we.WPE_WplId = w.WPL_WplId
       AND we.WPE_Nazwa = N'Składki ZUS i podatki'
   );
"""

        self.sql_buffer.append(insert_sql)
        return True
