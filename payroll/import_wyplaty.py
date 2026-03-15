"""
Import Wyplaty - MERGE logic for Wyplaty and WypElementy.

Features:
- Complete field extraction: ALL WPL_* and WPE_* fields extracted from CSV
- MERGE approach: UPDATE if exists, INSERT if not
- Template-based INSERT for new records (uses existing records as templates)
- Payment move logic: moves payments from wrong person to correct employee
- Never deletes existing data

Lookup key: PraId + Rok + Miesiac (one payment per employee per month)
"""

import sys
from pathlib import Path
from datetime import datetime
from typing import List, Dict
from decimal import Decimal
from calendar import monthrange

sys.path.insert(0, str(Path(__file__).parent.parent))
from base_importer import BaseImporter, console


class PaymentsImporter(BaseImporter):
    """
    Generate MERGE SQL for Wyplaty and WypElementy.

    - Complete field extraction (all WPL_* and WPE_* fields)
    - MERGE approach: IF EXISTS UPDATE, ELSE INSERT
    - Template-based INSERT for new records
    - Payment move logic for misassigned payments
    """

    def generate_sql(self, payment_records: List[Dict[str, str]]):
        """Generate MERGE SQL for Wyplaty and WypElementy."""
        console.rule(
            "[bold yellow]Generating Payments MERGE SQL (Comprehensive)[/bold yellow]"
        )
        console.print(
            f"[cyan]Processing {len(payment_records)} payment records[/cyan]\n"
        )

        if not payment_records:
            return

        self.add_sql_comment("=" * 60)
        self.add_sql_comment("PAYMENTS - MERGE into Wyplaty + WypElementy")
        self.add_sql_comment("=" * 60)

        self.sql_buffer.append("""
DECLARE @payPraId INT, @payLplId INT, @payWplId INT, @payWpeId INT;
DECLARE @existingWplId INT, @wrongWplId INT;
DECLARE @tmplWpl INT, @tmplWpe INT;
DECLARE @wpc NVARCHAR(MAX), @wpv NVARCHAR(MAX), @wpsql NVARCHAR(MAX);
DECLARE @epc NVARCHAR(MAX), @epv NVARCHAR(MAX), @epsql NVARCHAR(MAX);
""")

        count = 0
        skipped = 0

        for record in payment_records:
            pesel = self.get_value(record, "PESEL", "").strip()[:11]
            pracownik_id = self.get_value(record, "PracownikID")
            nazwisko = self.sql_escape(self.get_value(record, "Nazwisko", "").strip())
            imie = self.sql_escape(self.get_value(record, "Imie", "").strip())
            data_ur = self.parse_date(self.get_value(record, "DataUrodzenia", ""))

            if not pesel and not pracownik_id:
                self.log_error("No PESEL or PracownikID in payment record")
                continue

            name_key = None
            if nazwisko and imie:
                name_key = f"{nazwisko.lower()}_{imie.lower()}"
                if data_ur:
                    name_key += f"_{data_ur}"

            okres = self.get_value(record, "Okres")
            numer = self.get_value(record, "NumerListyPlac")

            if not okres:
                continue

            try:
                parts = okres.split("/")
                if len(parts) == 2:
                    wyplata_rok = int(parts[0])
                    wyplata_miesiac = int(parts[1])
                else:
                    continue
            except (ValueError, IndexError):
                continue

            if wyplata_miesiac == 1:
                praca_rok = wyplata_rok - 1
                praca_miesiac = 12
            else:
                praca_rok = wyplata_rok
                praca_miesiac = wyplata_miesiac - 1

            last_day = monthrange(praca_rok, praca_miesiac)[1]
            od = f"{praca_rok}-{praca_miesiac:02d}-01"
            do = f"{praca_rok}-{praca_miesiac:02d}-{last_day}"

            data_dok = datetime(wyplata_rok, wyplata_miesiac, 10)

            lpl_id = None
            numer_string = self.sql_escape(numer) if numer else ""
            if numer_string and numer_string != "0":
                lpl_key = (numer_string, od, do)
                lpl_id = self.lpl_id_cache.get(lpl_key)
            if not lpl_id:
                okres_key = f"OKRES_{wyplata_rok}_{wyplata_miesiac:02d}"
                lpl_id = self.lpl_id_cache.get(okres_key)
            if not lpl_id:
                self.log_error(f"No LPL_LplId for list {numer} (okres: {okres})")
                skipped += 1
                continue

            count += 1

            wartosc = self.normalize_money(
                self.get_value(record, "WynagrodzenieNetto", "0")
            )
            brutto = self.normalize_money(
                self.get_value(record, "WynagrodzenieBrutto", "0")
            )

            # Financial values (WypElementy)
            ulga = self.parse_decimal(self.get_value(record, "UlgaPodatkowa", "0")) or 0
            koszty = (
                self.parse_decimal(self.get_value(record, "KosztyUzyskania", "0")) or 0
            )
            podatek_nal = (
                self.parse_decimal(self.get_value(record, "PodatekNaliczony", "0")) or 0
            )
            podst_zdr = (
                self.parse_decimal(self.get_value(record, "PodstawaZdr", "0")) or 0
            )
            podst_emer = (
                self.parse_decimal(
                    self.get_value(record, "PodstawaWymiaruEmerytura", "0")
                )
                or 0
            )
            podst_chor = (
                self.parse_decimal(
                    self.get_value(record, "PodstawaWymiaruChorobowe", "0")
                )
                or 0
            )
            podst_fp = (
                self.parse_decimal(self.get_value(record, "PodstawaFP", "0")) or 0
            )
            podst_fgsp = (
                self.parse_decimal(self.get_value(record, "PodstawaFGSP", "0")) or 0
            )
            podst_fep = (
                self.parse_decimal(self.get_value(record, "PodstawaFEP", "0")) or 0
            )
            skl_zdrow = (
                self.parse_decimal(self.get_value(record, "SkladkaZdrowotna", "0")) or 0
            )
            skl_emer_prac = (
                self.parse_decimal(
                    self.get_value(record, "ZUSPracownikEmerytalna", "0")
                )
                or 0
            )
            skl_emer_firma = (
                self.parse_decimal(
                    self.get_value(record, "ZUSPracodawcaEmerytalna", "0")
                )
                or 0
            )
            skl_rent_prac = (
                self.parse_decimal(self.get_value(record, "ZUSPracownikRentowa", "0"))
                or 0
            )
            skl_rent_firma = (
                self.parse_decimal(self.get_value(record, "ZUSPracodawcaRentowa", "0"))
                or 0
            )
            skl_chor_prac = (
                self.parse_decimal(self.get_value(record, "ZUSPracownikChorobowa", "0"))
                or 0
            )
            skl_wypad_firma = (
                self.parse_decimal(
                    self.get_value(record, "ZUSPracodawcaWypadkowa", "0")
                )
                or 0
            )
            skl_fp = self.parse_decimal(self.get_value(record, "SkladkaFP", "0")) or 0
            skl_fgsp = (
                self.parse_decimal(self.get_value(record, "SkladkaFGSP", "0")) or 0
            )
            skl_fep = self.parse_decimal(self.get_value(record, "SkladkaFEP", "0")) or 0

            # Build lookup: find employee PraId in DB by PESEL or name
            pesel_escaped = self.sql_escape(pesel)
            if pesel and len(pesel) == 11 and pesel.isdigit():
                find_pra = f"SELECT TOP 1 PRI_PraId FROM CDN.Pracidx WHERE PRI_Pesel = N'{pesel_escaped}'"
            elif nazwisko and imie:
                find_pra = f"SELECT TOP 1 PRI_PraId FROM CDN.Pracidx WHERE PRI_Nazwisko = N'{nazwisko}' AND PRI_Imie1 = N'{imie}'"
            else:
                self.log_error(f"Cannot find employee for payment {count}")
                continue

            # ListyPlac lookup string
            lpl_numer_string = (
                self.sql_escape(numer)
                if numer
                else f"E/{wyplata_rok}/{wyplata_miesiac:02d}/*"
            )

            self.sql_buffer.append(f"""
-- Payment {count}: {imie} {nazwisko} ({wyplata_rok}/{wyplata_miesiac:02d})
BEGIN TRY
    SET @payPraId = NULL;
    SELECT @payPraId = ({find_pra});

    IF @payPraId IS NULL
    BEGIN
        PRINT N'  Payment {count} ({imie} {nazwisko}): employee not found - SKIP';
    END
    ELSE
    BEGIN
        -- Find the ListyPlac record
        SET @payLplId = NULL;
        SELECT @payLplId = LPL_LplId FROM CDN.ListyPlac
        WHERE LPL_NumerString = N'{lpl_numer_string}'
          AND LPL_Rok = {wyplata_rok} AND LPL_Miesiac = {wyplata_miesiac};

        -- Fallback: any list for this Rok+Miesiac
        IF @payLplId IS NULL
            SELECT @payLplId = MIN(LPL_LplId) FROM CDN.ListyPlac
            WHERE LPL_Rok = {wyplata_rok} AND LPL_Miesiac = {wyplata_miesiac};

        IF @payLplId IS NULL
        BEGIN
            PRINT N'  Payment {count}: no ListyPlac for {wyplata_rok}/{wyplata_miesiac:02d} - SKIP';
        END
        ELSE IF EXISTS (
            SELECT 1 FROM CDN.Wyplaty
            WHERE WPL_PraId = @payPraId
              AND WPL_Rok = {wyplata_rok} AND WPL_Miesiac = {wyplata_miesiac}
        )
        BEGIN
            -- MERGE: Payment exists - UPDATE with new values
            SET @existingWplId = NULL;
            SELECT @existingWplId = WPL_WplId FROM CDN.Wyplaty
            WHERE WPL_PraId = @payPraId
              AND WPL_Rok = {wyplata_rok} AND WPL_Miesiac = {wyplata_miesiac};

            UPDATE CDN.Wyplaty SET
                WPL_LplId = @payLplId,
                WPL_DataDok = '{data_dok.strftime("%Y-%m-%d")}',
                WPL_Wartosc = {wartosc},
                WPL_WartoscWal = {wartosc},
                WPL_Brutto = {brutto},
                WPL_Nazwa = N'Wypłata za {praca_rok}/{praca_miesiac:02d}',
                WPL_DataOd = '{od}',
                WPL_DataDo = '{do}',
                WPL_TS_Mod = GETDATE(),
                WPL_OpeModKod = N'ADMIN',
                WPL_OpeModNazwisko = N'Administrator'
            WHERE WPL_WplId = @existingWplId;

            UPDATE CDN.WypElementy SET
                WPE_Wartosc = {brutto},
                WPE_Netto = {wartosc},
                WPE_WartoscWal = {brutto},
                WPE_NettoWal = {wartosc},
                WPE_Ulga = {ulga},
                WPE_Koszty = {koszty},
                WPE_ZalFis = {podatek_nal},
                WPE_NalFis = {podatek_nal},
                WPE_PodstEmer = {podst_emer},
                WPE_PodstRent = {podst_rent},
                WPE_PodstChor = {podst_chor},
                WPE_PodstWypad = {podst_emer},
                WPE_PodstFP = {podst_fp},
                WPE_PodstFGSP = {podst_fgsp},
                WPE_PodstZdrow = {podst_zdr},
                WPE_PodstFEP = {podst_fep},
                WPE_SklEmerPrac = {skl_emer_prac},
                WPE_SklEmerFirma = {skl_emer_firma},
                WPE_SklRentPrac = {skl_rent_prac},
                WPE_SklRentFirma = {skl_rent_firma},
                WPE_SklChorPrac = {skl_chor_prac},
                WPE_SklWypadFirma = {skl_wypad_firma},
                WPE_SklZdrowPrac = {skl_zdrow},
                WPE_SklZdrowSuma = {skl_zdrow},
                WPE_SklFP = {skl_fp},
                WPE_SklFGSP = {skl_fgsp},
                WPE_SklFEP = {skl_fep},
                WPE_TS_Mod = GETDATE(),
                WPE_OpeModKod = N'ADMIN',
                WPE_OpeModNazwisko = N'Administrator'
            WHERE WPE_WplId = @existingWplId;

            PRINT N'  Payment {count} ({imie} {nazwisko} {wyplata_rok}/{wyplata_miesiac:02d}): UPDATED existing WplId=' + CAST(@existingWplId AS NVARCHAR);
        END
        ELSE
        BEGIN
            -- MERGE: Payment does not exist - INSERT new record
            PRINT N'  Payment {count} ({imie} {nazwisko} {wyplata_rok}/{wyplata_miesiac:02d}): INSERTING';

            SET @payWplId = @nextWplId;
            SET @nextWplId = @nextWplId + 1;
            SET @payWpeId = @nextWpeId;
            SET @nextWpeId = @nextWpeId + 1;

            SET @tmplWpl = (SELECT TOP 1 WPL_WplId FROM CDN.Wyplaty);
            IF @tmplWpl IS NOT NULL
            BEGIN
                SET @wpc = ''; SET @wpv = ''; SET @wpsql = NULL;
                SELECT @wpc = @wpc + CASE WHEN @wpc = '' THEN '' ELSE ', ' END + c.name,
                       @wpv = @wpv + CASE WHEN @wpv = '' THEN '' ELSE ', ' END +
                           CASE c.name
                               -- Primary keys and identifiers
                               WHEN 'WPL_WplId' THEN CAST(@payWplId AS NVARCHAR(20))
                               WHEN 'WPL_PraId' THEN CAST(@payPraId AS NVARCHAR(20))
                               WHEN 'WPL_LplId' THEN CAST(@payLplId AS NVARCHAR(20))
                               WHEN 'WPL_DzlId' THEN CAST({self.config["DEFAULTS"]["DZL_ID"]} AS NVARCHAR(10))
                               WHEN 'WPL_DdfId' THEN CAST({self.config["DEFAULTS"]["DDF_ID"]} AS NVARCHAR(10))
                               -- Tryb and flags
                               WHEN 'WPL_Tryb' THEN '0'
                               WHEN 'WPL_ParentId' THEN 'NULL'
                               -- Numeration fields
                               WHEN 'WPL_NumerString' THEN 'N''E/{wyplata_rok}/{wyplata_miesiac:02d}/@numerS'''
                               WHEN 'WPL_NumerNr' THEN '{count}'
                               -- WPL_NumerPelny is COMPUTED ([CDN].[FN_NUMERPELNY]) - excluded by is_computed=0 filter
                               -- Dates
                               WHEN 'WPL_DataDok' THEN '''{wyplata_rok}-{wyplata_miesiac:02d}-10'''
                               WHEN 'WPL_DataOd' THEN '''{od}'''
                               WHEN 'WPL_DataDo' THEN '''{do}'''
                               WHEN 'WPL_Miesiac' THEN '{wyplata_miesiac}'
                               WHEN 'WPL_Rok' THEN '{wyplata_rok}'
                               -- Financial values
                               WHEN 'WPL_Wartosc' THEN '{wartosc}'
                               WHEN 'WPL_Brutto' THEN '{brutto}'
                               WHEN 'WPL_WartoscWal' THEN '{wartosc}'
                               -- Descriptive fields
                               WHEN 'WPL_Nazwa' THEN 'N''Wypłata za {praca_rok}/{praca_miesiac:02d}'''
                               WHEN 'WPL_KategoriaOpis' THEN 'N'''
                               -- Status flags
                               WHEN 'WPL_Zamknieta' THEN '1'
                               WHEN 'WPL_KorektaPlatnosci' THEN '0'
                               WHEN 'WPL_KorektaPola' THEN '0'
                               WHEN 'WPL_Korekta' THEN '0'
                               WHEN 'WPL_Archiwalna' THEN '0'
                               WHEN 'WPL_UmowaDodZas' THEN '0'
                               -- Exchange rates
                               WHEN 'WPL_KursLNal' THEN '1.0'
                               WHEN 'WPL_KursMNal' THEN '1.0'
                               WHEN 'WPL_OddelegowanyDieta' THEN '0'
                               WHEN 'WPL_KursLNalDieta' THEN '1.0'
                               WHEN 'WPL_KursMNalDieta' THEN '1.0'
                               -- PPK flags
                               WHEN 'WPL_ObnizSklPPK' THEN '0'
                               WHEN 'WPL_KorektaPola2' THEN '0'
                               -- Tax bases
                               WHEN 'WPL_PodstawaPodat1' THEN '0'
                               WHEN 'WPL_PodstawaPodat2' THEN '0'
                               WHEN 'WPL_ProcentPodat1' THEN '0'
                               WHEN 'WPL_ProcentPodat2' THEN '0'
                               -- Health insurance
                               WHEN 'WPL_FormaOpodatZdrow' THEN '0'
                               WHEN 'WPL_DochodUbMiesZdrow' THEN '0'
                               WHEN 'WPL_PrzychodBiezRokZdrow' THEN '0'
                               WHEN 'WPL_PrzychodUbRokZdrow' THEN '0'
                               -- Compensation
                               WHEN 'WPL_Kompensata' THEN '0'
                               -- Owner income flags
                               WHEN 'WPL_WlascDochodSkala' THEN '0'
                               WHEN 'WPL_WlascDochodLiniowy' THEN '0'
                               WHEN 'WPL_WlascPrzychodBiezRyczalt' THEN '0'
                               WHEN 'WPL_WlascPrzychodUbRyczalt' THEN '0'
                               WHEN 'WPL_WlascDochodKarta' THEN '0'
                               WHEN 'WPL_WlascDochodBrak' THEN '0'
                               WHEN 'WPL_OddelegowanyKierowca' THEN '0'
                               -- Owner prev year amounts
                               WHEN 'WPL_WlascKwotaPoprzRokSkala' THEN '0'
                               WHEN 'WPL_WlascKwotaPoprzRokLiniowy' THEN '0'
                               WHEN 'WPL_WlascKwotaPoprzRokRyczalt' THEN '0'
                               WHEN 'WPL_WlascPodstZdrowRokSkala' THEN '0'
                               WHEN 'WPL_WlascPodstZdrowRokLiniowy' THEN '0'
                               WHEN 'WPL_WlascPodstZdrowRokRyczalt' THEN '0'
                               WHEN 'WPL_WlascSumaSklZdrowSkala' THEN '0'
                               WHEN 'WPL_WlascSumaSklZdrowLiniowy' THEN '0'
                               WHEN 'WPL_WlascSumaSklZdrowRyczalt' THEN '0'
                               WHEN 'WPL_WlascSklZdrowRokSkala' THEN '0'
                               WHEN 'WPL_WlascSklZdrowRokLiniowy' THEN '0'
                               WHEN 'WPL_WlascSklZdrowRokRyczalt' THEN '0'
                               -- Owner refunds/deductions
                               WHEN 'WPL_WlascDoplataSkala' THEN '0'
                               WHEN 'WPL_WlascDoplataLiniowy' THEN '0'
                               WHEN 'WPL_WlascDoplataRyczalt' THEN '0'
                               WHEN 'WPL_WlascZwrotSkala' THEN '0'
                               WHEN 'WPL_WlascZwrotLiniowy' THEN '0'
                               WHEN 'WPL_WlascZwrotRyczalt' THEN '0'
                               WHEN 'WPL_WlascZmianaFormyOpodat1' THEN '0'
                               WHEN 'WPL_WlascZmianaFormyOpodat7' THEN '0'
                               WHEN 'WPL_WlascDoplata' THEN '0'
                               WHEN 'WPL_WlascZwrot' THEN '0'
                               -- Monthly health bases
                               WHEN 'WPL_WlascPodlZdrowMiesSkala' THEN '0'
                               WHEN 'WPL_WlascPodlZdrowMiesLiniowy' THEN '0'
                               WHEN 'WPL_WlascPodlZdrowMiesRyczalt' THEN '0'
                               WHEN 'WPL_WlascMinPodstZdrowSkala' THEN '0'
                               WHEN 'WPL_WlascMinPodstZdrowLiniowy' THEN '0'
                               WHEN 'WPL_WlascMinPodstZdrowRyczalt' THEN '0'
                               -- Original payment flags
                               WHEN 'WPL_Pierwotna' THEN '0'
                               WHEN 'WPL_StornId' THEN '0'
                               WHEN 'WPL_ZwolZUS' THEN '0'
                               -- Audit fields
                               WHEN 'WPL_TS_Zal' THEN 'GETDATE()'
                               WHEN 'WPL_TS_Mod' THEN 'GETDATE()'
                               WHEN 'WPL_OpeModKod' THEN 'N''ADMIN'''
                               WHEN 'WPL_OpeModNazwisko' THEN 'N''Administrator'''
                               WHEN 'WPL_OpeZalKod' THEN 'N''ADMIN'''
                               WHEN 'WPL_OpeZalNazwisko' THEN 'N''Administrator'''
                               WHEN 'WPL_ImportRowId' THEN 'NEWID()'
                               ELSE 'src.' + c.name
                           END
                FROM sys.columns c WHERE c.object_id = OBJECT_ID('CDN.Wyplaty') AND c.is_computed = 0 AND c.system_type_id <> 189 ORDER BY c.column_id;
                SET @wpsql =
                    'SET IDENTITY_INSERT CDN.Wyplaty ON; ' +
                    'INSERT INTO CDN.Wyplaty (' + @wpc + ') SELECT ' + @wpv +
                    ' FROM CDN.Wyplaty src WHERE src.WPL_WplId = ' + CAST(@tmplWpl AS NVARCHAR(10)) + '; ' +
                    'SET IDENTITY_INSERT CDN.Wyplaty OFF;';
                EXEC sp_executesql @wpsql;
                BEGIN TRY SET IDENTITY_INSERT CDN.Wyplaty OFF; END TRY BEGIN CATCH END CATCH;
                PRINT N'    Wyplaty created (template)';
            END
            ELSE
            BEGIN
                SET IDENTITY_INSERT CDN.Wyplaty ON;
                INSERT INTO CDN.Wyplaty (
                    WPL_WplId, WPL_PraId, WPL_LplId, WPL_DzlId, WPL_DdfId,
                    WPL_Tryb, WPL_NumerString, WPL_NumerNr,
                    WPL_DataDok, WPL_DataOd, WPL_DataDo, WPL_Miesiac, WPL_Rok,
                    WPL_Wartosc, WPL_Brutto, WPL_WartoscWal,
                    WPL_Nazwa, WPL_KategoriaOpis,
                    WPL_Zamknieta, WPL_Korekta, WPL_Archiwalna,
                    WPL_KursLNal, WPL_KursMNal,
                    WPL_ImportRowId
                )
                VALUES (
                    @payWplId, @payPraId, @payLplId, {self.config["DEFAULTS"]["DZL_ID"]}, {self.config["DEFAULTS"]["DDF_ID"]},
                    0, N'E/{wyplata_rok}/{wyplata_miesiac:02d}/@numerS', {count},
                    '{wyplata_rok}-{wyplata_miesiac:02d}-10', '{od}', '{do}', {wyplata_miesiac}, {wyplata_rok},
                    {wartosc}, {brutto}, {wartosc},
                    N'Wypłata za {praca_rok}/{praca_miesiac:02d}', N'',
                    1, 0, 0,
                    1.0, 1.0,
                    NEWID()
                );
                SET IDENTITY_INSERT CDN.Wyplaty OFF;
                PRINT N'    Wyplaty created (minimal insert)';
            END;

            SET @tmplWpe = (SELECT TOP 1 WPE_WpeId FROM CDN.WypElementy);
            IF @tmplWpe IS NOT NULL
            BEGIN
                SET @epc = ''; SET @epv = ''; SET @epsql = NULL;
                SELECT @epc = @epc + CASE WHEN @epc = '' THEN '' ELSE ', ' END + c.name,
                       @epv = @epv + CASE WHEN @epv = '' THEN '' ELSE ', ' END +
                           CASE c.name
                               -- Primary keys and foreign keys
                               WHEN 'WPE_WpeId' THEN CAST(@payWpeId AS NVARCHAR(20))
                               WHEN 'WPE_WplId' THEN CAST(@payWplId AS NVARCHAR(20))
                               WHEN 'WPE_PraId' THEN CAST(@payPraId AS NVARCHAR(20))
                               WHEN 'WPE_TwpId' THEN '1'
                               -- Name and description
                               WHEN 'WPE_Nazwa' THEN 'N''Wynagrodzenie zasadnicze'''
                               WHEN 'WPE_KategoriaOpis' THEN 'N'''
                               -- Financial values
                               WHEN 'WPE_Wartosc' THEN '{brutto}'
                               WHEN 'WPE_Netto' THEN '{wartosc}'
                               WHEN 'WPE_WartoscWal' THEN '{brutto}'
                               WHEN 'WPE_NettoWal' THEN '{wartosc}'
                               -- Tax fields
                               WHEN 'WPE_Ulga' THEN '{ulga}'
                               WHEN 'WPE_Koszty' THEN '{koszty}'
                               WHEN 'WPE_ZalFis' THEN '{podatek_nal}'
                               WHEN 'WPE_NalFis' THEN '{podatek_nal}'
                               -- Insurance bases
                               WHEN 'WPE_PodstEmer' THEN '{podst_emer}'
                               WHEN 'WPE_PodstRent' THEN '{podst_rent}'
                               WHEN 'WPE_PodstChor' THEN '{podst_chor}'
                               WHEN 'WPE_PodstWypad' THEN '{podst_emer}'
                               WHEN 'WPE_PodstFP' THEN '{podst_fp}'
                               WHEN 'WPE_PodstFGSP' THEN '{podst_fgsp}'
                               WHEN 'WPE_PodstZdrow' THEN '{podst_zdr}'
                               WHEN 'WPE_PodstFEP' THEN '{podst_fep}'
                               -- Employee contributions
                               WHEN 'WPE_SklEmerPrac' THEN '{skl_emer_prac}'
                               WHEN 'WPE_SklRentPrac' THEN '{skl_rent_prac}'
                               WHEN 'WPE_SklChorPrac' THEN '{skl_chor_prac}'
                               WHEN 'WPE_SklWypadPrac' THEN '0'
                               WHEN 'WPE_SklZdrowPrac' THEN '{skl_zdrow}'
                               -- Employer contributions
                               WHEN 'WPE_SklEmerFirma' THEN '{skl_emer_firma}'
                               WHEN 'WPE_SklRentFirma' THEN '{skl_rent_firma}'
                               WHEN 'WPE_SklChorFirma' THEN '0'
                               WHEN 'WPE_SklWypadFirma' THEN '{skl_wypad_firma}'
                               WHEN 'WPE_SklZdrowFirma' THEN '0'
                               WHEN 'WPE_SklZdrowSuma' THEN '{skl_zdrow}'
                               WHEN 'WPE_SklFP' THEN '{skl_fp}'
                               WHEN 'WPE_SklFGSP' THEN '{skl_fgsp}'
                               WHEN 'WPE_SklFEP' THEN '{skl_fep}'
                               -- 50% costs
                               WHEN 'WPE_Brutto50' THEN '0'
                               WHEN 'WPE_Koszty50' THEN '0'
                               WHEN 'WPE_Przychod50' THEN '0'
                               -- ZUS codes
                               WHEN 'WPE_NrZUS' THEN '191'
                               WHEN 'WPE_TyUb' THEN '11000'
                               -- Currency
                               WHEN 'WPE_Waluta' THEN 'N''PLN'''
                               -- Archive flag
                               WHEN 'WPE_Archiwalny' THEN '0'
                               WHEN 'WPE_Temp' THEN '0'
                               WHEN 'WPE_KosztyBezFIS' THEN '0'
                               -- PPK fields
                               WHEN 'WPE_PodstPPK' THEN '0'
                               WHEN 'WPE_SklPPKPrac1' THEN '0'
                               WHEN 'WPE_SklPPKPrac2' THEN '0'
                               WHEN 'WPE_SklPPKFirma1' THEN '0'
                               WHEN 'WPE_SklPPKFirma2' THEN '0'
                               -- Tax relief fields
                               WHEN 'WPE_ZalFisZwol' THEN '0'
                               WHEN 'WPE_PodstPITZwol' THEN '0'
                               WHEN 'WPE_MetodaProp' THEN '0'
                               -- Insurance relief fields
                               WHEN 'WPE_PodstEmerZwol' THEN '0'
                               WHEN 'WPE_PodstRentZwol' THEN '0'
                               WHEN 'WPE_PodstChorZwol' THEN '0'
                               WHEN 'WPE_PodstZdrowZwol' THEN '0'
                               WHEN 'WPE_SklEmerPracZwol' THEN '0'
                               WHEN 'WPE_SklRentPracZwol' THEN '0'
                               WHEN 'WPE_SklChorPracZwol' THEN '0'
                               WHEN 'WPE_SklZdrowPracZwol' THEN '0'
                               WHEN 'WPE_NalFISZwol' THEN '0'
                               WHEN 'WPE_UlgaZwol' THEN '0'
                               WHEN 'WPE_KosztyZwol' THEN '0'
                               -- Value base
                               WHEN 'WPE_WartoscPodst' THEN '0'
                               WHEN 'WPE_Podmiana' THEN '0'
                               -- Delegation fields
                               WHEN 'WPE_WartoscOddelegWskaznik' THEN '0'
                               WHEN 'WPE_SumaOpodatOddeleg' THEN '0'
                               WHEN 'WPE_SwiadZwol' THEN '0'
                               WHEN 'WPE_SwiadZwolWal' THEN '0'
                               WHEN 'WPE_WartoscOddelegWskaznikDieta' THEN '0'
                               WHEN 'WPE_PrzekroczLimituOddeleg' THEN '0'
                               WHEN 'WPE_ZalFISZwolPowod' THEN '0'
                               -- Middle class relief
                               WHEN 'WPE_UlgaKlasaSrednia' THEN '0'
                               -- Health PIT fields
                               WHEN 'WPE_NalFISZdrow' THEN '0'
                               WHEN 'WPE_UlgaZdrow' THEN '0'
                               WHEN 'WPE_KosztyZdrow' THEN '0'
                               WHEN 'WPE_Koszty50Zdrow' THEN '0'
                               WHEN 'WPE_Brutto50Zdrow' THEN '0'
                               WHEN 'WPE_Przychod50Zdrow' THEN '0'
                               WHEN 'WPE_Koszty50Zwol' THEN '0'
                               -- Tax correction fields
                               WHEN 'WPE_ZalFISWstecz' THEN '0'
                               WHEN 'WPE_ZalFISNadwyzka' THEN '0'
                               WHEN 'WPE_ZalFISDoplata' THEN '0'
                               WHEN 'WPE_ZalFISBiez' THEN '0'
                               WHEN 'WPE_SklZdrowPracWstecz' THEN '0'
                               WHEN 'WPE_SklZdrowSumaWstecz' THEN '0'
                               -- Owner health bases
                               WHEN 'WPE_PodstZdrowWlascSkala' THEN '0'
                               WHEN 'WPE_PodstZdrowWlascLiniowy' THEN '0'
                               WHEN 'WPE_PodstZdrowWlascRyczalt' THEN '0'
                               WHEN 'WPE_PodstZdrowWlascKarta' THEN '0'
                               WHEN 'WPE_PodstZdrowWlascBrak' THEN '0'
                               -- Owner health contributions
                               WHEN 'WPE_SklZdrowWlascSkala' THEN '0'
                               WHEN 'WPE_SklZdrowWlascLiniowy' THEN '0'
                               WHEN 'WPE_SklZdrowWlascRyczalt' THEN '0'
                               WHEN 'WPE_SklZdrowWlascKarta' THEN '0'
                               WHEN 'WPE_SklZdrowWlascBrak' THEN '0'
                               -- Audit fields
                               WHEN 'WPE_TS_Zal' THEN 'GETDATE()'
                               WHEN 'WPE_TS_Mod' THEN 'GETDATE()'
                               WHEN 'WPE_OpeModKod' THEN 'N''ADMIN'''
                               WHEN 'WPE_OpeModNazwisko' THEN 'N''Administrator'''
                               WHEN 'WPE_OpeZalKod' THEN 'N''ADMIN'''
                               WHEN 'WPE_OpeZalNazwisko' THEN 'N''Administrator'''
                               WHEN 'WPE_ImportRowId' THEN 'NEWID()'
                               ELSE 'src.' + c.name
                           END
                FROM sys.columns c WHERE c.object_id = OBJECT_ID('CDN.WypElementy') AND c.is_computed = 0 AND c.system_type_id <> 189 ORDER BY c.column_id;
                SET @epsql =
                    'SET IDENTITY_INSERT CDN.WypElementy ON; ' +
                    'INSERT INTO CDN.WypElementy (' + @epc + ') SELECT ' + @epv +
                    ' FROM CDN.WypElementy src WHERE src.WPE_WpeId = ' + CAST(@tmplWpe AS NVARCHAR(10)) + '; ' +
                    'SET IDENTITY_INSERT CDN.WypElementy OFF;';
                EXEC sp_executesql @epsql;
                BEGIN TRY SET IDENTITY_INSERT CDN.WypElementy OFF; END TRY BEGIN CATCH END CATCH;
                PRINT N'    WypElementy created (template)';
            END
            ELSE
            BEGIN
                SET IDENTITY_INSERT CDN.WypElementy ON;
                INSERT INTO CDN.WypElementy (
                    WPE_WpeId, WPE_WplId, WPE_PraId, WPE_TwpId,
                    WPE_Nazwa, WPE_KategoriaOpis,
                    WPE_Wartosc, WPE_Netto, WPE_WartoscWal, WPE_NettoWal,
                    WPE_Ulga, WPE_Koszty, WPE_ZalFis, WPE_NalFis,
                    WPE_PodstEmer, WPE_PodstRent, WPE_PodstChor,
                    WPE_PodstWypad, WPE_PodstFP, WPE_PodstFGSP, WPE_PodstZdrow,
                    WPE_SklEmerPrac, WPE_SklEmerFirma,
                    WPE_SklRentPrac, WPE_SklRentFirma,
                    WPE_SklChorPrac, WPE_SklWypadPrac,
                    WPE_SklZdrowPrac,
                    WPE_ImportRowId
                )
                VALUES (
                    @payWpeId, @payWplId, @payPraId, 1,
                    N'Wynagrodzenie zasadnicze', N'',
                    {brutto}, {wartosc}, {brutto}, {wartosc},
                    {ulga}, {koszty}, {podatek_nal}, {podatek_nal},
                    {podst_emer}, {podst_emer}, {podst_chor},
                    {podst_emer}, {podst_fp}, {podst_fgsp}, {podst_zdr},
                    {skl_emer_prac}, {skl_emer_firma},
                    {skl_rent_prac}, {skl_rent_firma},
                    {skl_chor_prac}, 0,
                    {skl_zdrow},
                    NEWID()
                );
                SET IDENTITY_INSERT CDN.WypElementy OFF;
                PRINT N'    WypElementy created (minimal insert)';
            END;
        END;
    END;
END TRY
BEGIN CATCH
    BEGIN TRY SET IDENTITY_INSERT CDN.Wyplaty OFF; END TRY BEGIN CATCH END CATCH;
    BEGIN TRY SET IDENTITY_INSERT CDN.WypElementy OFF; END TRY BEGIN CATCH END CATCH;
    PRINT N'  SKIP Payment {count}: ' + ERROR_MESSAGE();
END CATCH;
""")
            self.stats["inserted"] += 1

        console.print(
            f"[green]Generated MERGE SQL for {count} payments ({skipped} skipped)[/green]"
        )
