"""
Import owners with MERGE logic.

Combines:
- Complete field extraction from OWNER records
- MERGE approach: UPDATE if exists, INSERT if not
- Safe execution: never deletes existing data
- Template-based INSERT for new records

For each owner from CSV:
- PracKod: INSERT if no record with matching PESEL exists in Pracidx
- Pracidx: INSERT if missing, UPDATE PRI_Typ=2 if exists
- PracEtaty: INSERT if missing, UPDATE PRE_TypPracownika=1, PRE_WlascicielId=NULL if exists

Lookup key: PESEL (primary), Nazwisko+Imie (fallback)
Does NOT overwrite: addresses, dates, names, other data the user may have edited
"""

import sys
from pathlib import Path
from typing import List, Dict
from datetime import datetime

sys.path.insert(0, str(Path(__file__).parent.parent))
from base_importer import BaseImporter, console


class OwnersImporter(BaseImporter):
    """Generate MERGE SQL for owner/partner records"""

    def __init__(self, config: Dict = None):
        super().__init__(config)
        self.stats["merged_updated"] = 0
        self.stats["merged_inserted"] = 0
        self.stats["merged_skipped"] = 0
        self.stats["processed"] = 0

    def generate_sql(self, owner_records: List[Dict[str, str]]):
        """
        Generate MERGE SQL for owners.

        Tables:
        - CDN.PracKod (master)
        - CDN.Pracidx (reference)
        - CDN.PracEtaty (contract details)
        """
        console.rule("[bold yellow]Generating Owners MERGE SQL[/bold yellow]")
        console.print(f"[cyan]Processing {len(owner_records)} owner records[/cyan]\n")

        if not owner_records:
            console.print("[yellow]No owner records found[/yellow]")
            return

        self.add_sql_comment("=" * 60)
        self.add_sql_comment("OWNERS - MERGE into PracKod, Pracidx, PracEtaty")
        self.add_sql_comment("INSERT if missing, UPDATE key flags if present")
        self.add_sql_comment("=" * 60)

        self.sql_buffer.append("DECLARE @mergedUpdated INT = 0;")
        self.sql_buffer.append("DECLARE @mergedInserted INT = 0;")
        self.sql_buffer.append("")

        self.sql_buffer.append("""
-- Reusable variables for owner processing (avoid 10000 variable limit)
DECLARE @ownerPraId INT;
DECLARE @tmplOwnFix INT, @tmplOwn INT, @tmplOwnPre INT;
DECLARE @pcOwnFix NVARCHAR(MAX), @pvOwnFix NVARCHAR(MAX), @psqlOwnFix NVARCHAR(MAX);
DECLARE @opc NVARCHAR(MAX), @opv NVARCHAR(MAX), @opsql NVARCHAR(MAX);
DECLARE @oec NVARCHAR(MAX), @oev NVARCHAR(MAX), @oesql NVARCHAR(MAX);
""")

        pra_count = 0
        processed_keys = set()

        for record in owner_records:
            pra_count += 1

            owner_id = self.get_value(record, "OwnerID")
            nazwisko_raw = self.get_value(record, "Nazwisko", "").strip()
            imie_raw = self.get_value(record, "Imie", "").strip()
            pesel = self.get_value(record, "PESEL", "").strip()[:11]
            nip = self.get_value(record, "NIP_Wlasciciela", "").strip()[:13]
            regon = self.get_value(record, "REGON", "").strip()

            if not nazwisko_raw or not imie_raw:
                continue

            nazwisko = self.sql_escape(nazwisko_raw)
            imie = self.sql_escape(imie_raw)

            # Generate unique key for deduplication
            if pesel:
                unique_key = pesel
            else:
                unique_key = f"{nazwisko_raw}_{imie_raw}"

            if unique_key in processed_keys:
                continue
            processed_keys.add(unique_key)

            # Generate code for owner
            kod = f"WL{owner_id.zfill(4)}" if owner_id else f"WL{pra_count:04d}"
            kod = kod[:20]

            # Assign owner ID (owners get slots 1, 2, 3...)
            target_pos = pra_count

            data_urodzenia = self.parse_date(self.get_value(record, "DataUrodzenia"))

            plec_val = self.get_value(record, "Plec", "0")
            plec = "M" if plec_val == "1" else "K" if plec_val == "2" else ""

            imie_ojca = self.sql_escape(self.get_value(record, "ImieOjca", ""))[:20]
            imie_matki = self.sql_escape(self.get_value(record, "ImieMatki", ""))[:20]

            ulica = self.sql_escape(self.get_value(record, "Ulica", ""))[:50]
            nr_domu = self.sql_escape(self.get_value(record, "NrDomu", ""))[:10]
            nr_lokalu = self.sql_escape(self.get_value(record, "NrLokalu", ""))[:10]
            miejscowosc = self.sql_escape(self.get_value(record, "Miejscowosc", ""))[
                :50
            ]
            kod_pocztowy = self.sql_escape(self.get_value(record, "KodPocztowy", ""))[
                :10
            ]
            poczta = self.sql_escape(self.get_value(record, "Poczta", ""))[:50]
            kraj = self.sql_escape(self.get_value(record, "Kraj", "Polska"))[:50]
            powiat = self.sql_escape(self.get_value(record, "Powiat", ""))[:50]
            gmina = self.sql_escape(self.get_value(record, "Gmina", ""))[:50]

            telefon = self.sql_escape(self.get_value(record, "Telefon", ""))[:30]
            email = self.sql_escape(self.get_value(record, "Email", ""))[:100]

            seria_dok = self.sql_escape(
                self.get_value(record, "SeriaNrDokumentu", "")
            )[:9]
            organ_wyd = self.sql_escape(self.get_value(record, "OrganWydajacy", ""))[
                :28
            ]

            nr_rachunku = self.sql_escape(self.get_value(record, "NrRachunku", ""))[
                :34
            ]

            podstawa_er = (
                self.parse_decimal(
                    self.get_value(record, "PodstawaEmerytalnoRentowa", "0")
                )
                or 0
            )
            podstawa_zdr = (
                self.parse_decimal(self.get_value(record, "PodstawaZdrowotna", "0"))
                or 0
            )

            ubezp_e = self.get_value(record, "UbezpEmerytalne", "0") == "1"
            ubezp_r = self.get_value(record, "UbezpRentowe", "0") == "1"
            ubezp_c = self.get_value(record, "UbezpChorobowe", "0") == "1"
            ubezp_z = self.get_value(record, "UbezpZdrowotne", "0") == "1"

            kod_tytulu = self.get_value(record, "KodTytuluUbezp", "051000")

            if pesel:
                find_cond = f"pi.PRI_Pesel = N'{pesel}'"
                find_cond_simple = f"PRI_Pesel = N'{pesel}'"
            else:
                find_cond = (
                    f"pi.PRI_Nazwisko = N'{nazwisko}' AND pi.PRI_Imie1 = N'{imie}'"
                )
                find_cond_simple = (
                    f"PRI_Nazwisko = N'{nazwisko}' AND PRI_Imie1 = N'{imie}'"
                )

            # SQL value formatting
            data_ur_sql = f"'{data_urodzenia}'" if data_urodzenia else "NULL"
            now_sql = "GETDATE()"

            self.sql_buffer.append(f"""
-- ── Owner {target_pos}: {imie} {nazwisko} (PESEL: {pesel}) ──────────────
-- Strategy: find existing by PESEL/name, insert if missing, update flags if present

SET @ownerPraId = NULL;

-- Try to find existing record
SELECT @ownerPraId = pk.PRA_PraId
FROM CDN.PracKod pk
INNER JOIN CDN.Pracidx pi ON pk.PRA_PraId = pi.PRI_PraId
WHERE {find_cond};

IF @ownerPraId IS NOT NULL
BEGIN
    -- Owner EXISTS - update key flags only (don't touch names/addresses/dates)
    PRINT N'  Owner {imie} {nazwisko}: EXISTS at PraId=' + CAST(@ownerPraId AS NVARCHAR);

    -- Ensure PracKod exists
    IF NOT EXISTS (SELECT 1 FROM CDN.PracKod WHERE PRA_PraId = @ownerPraId)
    BEGIN
        SET @tmplOwnFix = (SELECT TOP 1 PRA_PraId FROM CDN.PracKod);
        IF @tmplOwnFix IS NOT NULL
        BEGIN
            SET @pcOwnFix = ''; SET @pvOwnFix = ''; SET @psqlOwnFix = NULL;
            SELECT @pcOwnFix = @pcOwnFix + CASE WHEN @pcOwnFix = '' THEN '' ELSE ', ' END + c.name,
                   @pvOwnFix = @pvOwnFix + CASE WHEN @pvOwnFix = '' THEN '' ELSE ', ' END +
                       CASE c.name
                           WHEN 'PRA_PraId' THEN CAST(@ownerPraId AS NVARCHAR(20))
                           WHEN 'PRA_Kod' THEN 'N''{kod}'''
                           WHEN 'PRA_ImportRowId' THEN 'NEWID()'
                           ELSE 'src.' + c.name
                       END
            FROM sys.columns c WHERE c.object_id = OBJECT_ID('CDN.PracKod') AND c.is_computed = 0 AND c.system_type_id <> 189 ORDER BY c.column_id;
            SET @psqlOwnFix = 'SET IDENTITY_INSERT CDN.PracKod ON; INSERT INTO CDN.PracKod (' + @pcOwnFix + ') SELECT ' + @pvOwnFix + ' FROM CDN.PracKod src WHERE src.PRA_PraId = ' + CAST(@tmplOwnFix AS NVARCHAR(10)) + '; SET IDENTITY_INSERT CDN.PracKod OFF;';
            EXEC sp_executesql @psqlOwnFix;
            UPDATE CDN.PracKod SET PRA_Kod = N'{kod}' WHERE PRA_PraId = @ownerPraId;
            PRINT N'    PracKod created from template';
        END
    END

    -- Fix PRI_Typ = 2 (owner)
    UPDATE CDN.Pracidx SET PRI_Typ = 2, PRI_Kod = N'{kod}'
    WHERE PRI_PraId = @ownerPraId AND (PRI_Typ <> 2 OR PRI_Kod <> N'{kod}');
    IF @@ROWCOUNT > 0 PRINT N'    Updated PRI_Typ -> 2';

    -- Fix PRE_TypPracownika = 1 (owner) and PRE_WlascicielId = NULL
    UPDATE CDN.PracEtaty
    SET PRE_TypPracownika = 1, PRE_WlascicielId = NULL
    WHERE PRE_PraId = @ownerPraId
      AND (PRE_TypPracownika <> 1 OR PRE_WlascicielId IS NOT NULL);
    IF @@ROWCOUNT > 0 PRINT N'    Updated PRE_TypPracownika -> 1, WlascicielId -> NULL';
    
    SET @mergedUpdated = @mergedUpdated + 1;
END
ELSE
BEGIN
    -- Owner MISSING - create full record (PracKod + Pracidx + PracEtaty)
    SET @ownerPraId = @nextPraId;
    SET @nextPraId = @nextPraId + 1;

    PRINT N'  Owner {imie} {nazwisko}: INSERTING at PraId=' + CAST(@ownerPraId AS NVARCHAR);

    -- ========== PracKod INSERT (template-based) ==========
    BEGIN TRY
        SET @tmplOwn = (SELECT TOP 1 PRA_PraId FROM CDN.PracKod);
        IF @tmplOwn IS NOT NULL
        BEGIN
            SET @opc = ''; SET @opv = ''; SET @opsql = NULL;
            SELECT @opc = @opc + CASE WHEN @opc = '' THEN '' ELSE ', ' END + c.name,
                   @opv = @opv + CASE WHEN @opv = '' THEN '' ELSE ', ' END +
                       CASE c.name
                           WHEN 'PRA_PraId' THEN CAST(@ownerPraId AS NVARCHAR(20))
                           WHEN 'PRA_Kod' THEN 'N''{kod}'''
                           WHEN 'PRA_ImportRowId' THEN 'NEWID()'
                           ELSE 'src.' + c.name
                       END
            FROM sys.columns c WHERE c.object_id = OBJECT_ID('CDN.PracKod') AND c.is_computed = 0 AND c.system_type_id <> 189 ORDER BY c.column_id;
            SET @opsql =
                'SET IDENTITY_INSERT CDN.PracKod ON; ' +
                'INSERT INTO CDN.PracKod (' + @opc + ') SELECT ' + @opv +
                ' FROM CDN.PracKod src WHERE src.PRA_PraId = ' + CAST(@tmplOwn AS NVARCHAR(10)) + '; ' +
                'SET IDENTITY_INSERT CDN.PracKod OFF;';
            EXEC sp_executesql @opsql;
            BEGIN TRY SET IDENTITY_INSERT CDN.PracKod OFF; END TRY BEGIN CATCH END CATCH;
            UPDATE CDN.PracKod SET PRA_Kod = N'{kod}' WHERE PRA_PraId = @ownerPraId;
            PRINT N'    PracKod created (template)';
        END
        ELSE
        BEGIN
            -- Minimal INSERT (no existing records to use as template)
            SET IDENTITY_INSERT CDN.PracKod ON;
            INSERT INTO CDN.PracKod (PRA_PraId, PRA_Kod, PRA_ImportRowId, PRA_Archiwalny, PRA_Nadrzedny)
            VALUES (@ownerPraId, N'{kod}', NEWID(), 0, 0);
            SET IDENTITY_INSERT CDN.PracKod OFF;
            PRINT N'    PracKod created (minimal insert)';
        END;
    END TRY
    BEGIN CATCH
        BEGIN TRY SET IDENTITY_INSERT CDN.PracKod OFF; END TRY BEGIN CATCH END CATCH;
        PRINT N'    PracKod SKIP: ' + ERROR_MESSAGE();
    END CATCH;

    -- ========== Pracidx INSERT ==========
    IF NOT EXISTS (SELECT 1 FROM CDN.Pracidx WHERE {find_cond_simple})
    BEGIN
        INSERT INTO CDN.Pracidx (
            PRI_PriId, PRI_Typ, PRI_PraId, PRI_Kod, PRI_Nazwisko, PRI_Imie1,
            PRI_Pesel, PRI_Archiwalny, PRI_DataOd, PRI_DataDo,
            PRI_DzlId, PRI_CntId, PRI_AdresDzialu, PRI_AdresCentrum,
            PRI_Opis, PRI_ParentId, PRI_Nadrzedny, PRI_ImportRowId
        ) VALUES (
            @nextPriId, 2, @ownerPraId, N'{kod}', N'{nazwisko}', N'{imie}',
            N'{pesel}', 0, '1900-01-01', '2999-12-31',
            NULL, NULL, N'', N'',
            N'', NULL, 0, NEWID()
        );
        SET @nextPriId = @nextPriId + 1;
        PRINT N'    Pracidx created (PRI_Typ=2)';
    END;

    -- ========== PracEtaty INSERT (template-based with ALL V1 fields) ==========
    IF NOT EXISTS (SELECT 1 FROM CDN.PracEtaty WHERE PRE_PraId = @ownerPraId)
    BEGIN
        BEGIN TRY
            SET @tmplOwnPre = (SELECT TOP 1 PRE_PreId FROM CDN.PracEtaty);
            IF @tmplOwnPre IS NOT NULL
            BEGIN
                SET @oec = ''; SET @oev = ''; SET @oesql = NULL;
                SELECT @oec = @oec + CASE WHEN @oec = '' THEN '' ELSE ', ' END + c.name,
                       @oev = @oev + CASE WHEN @oev = '' THEN '' ELSE ', ' END +
                           CASE c.name
                               WHEN 'PRE_PreId' THEN CAST(@nextPreId AS NVARCHAR(20))
                               WHEN 'PRE_PraId' THEN CAST(@ownerPraId AS NVARCHAR(20))
                               WHEN 'PRE_TypPracownika' THEN '1'
                               WHEN 'PRE_WlascicielId' THEN 'NULL'
                               WHEN 'PRE_UBZTyuId' THEN '510'
                               WHEN 'PRE_Kod' THEN 'N''{kod}'''
                               WHEN 'PRE_Nazwisko' THEN 'N''{nazwisko}'''
                               WHEN 'PRE_Imie1' THEN 'N''{imie}'''
                               WHEN 'PRE_Imie2' THEN 'N''''' 
                               WHEN 'PRE_Pesel' THEN 'N''{pesel}'''
                               WHEN 'PRE_NipKraj' THEN 'N''PL'''
                               WHEN 'PRE_NipE' THEN 'N''{nip}'''
                               WHEN 'PRE_Regon' THEN 'N''{regon}'''
                               WHEN 'PRE_RachunekNr' THEN 'N''{nr_rachunku}'''
                               WHEN 'PRE_ETARodzajZatrudnienia' THEN '0'
                               WHEN 'PRE_DataOd' THEN 'GETDATE()'
                               WHEN 'PRE_DataDo' THEN '''2099-12-31'''
                               WHEN 'PRE_ZatrudnionyOd' THEN 'GETDATE()'
                               WHEN 'PRE_DataUr' THEN {data_ur_sql}
                               WHEN 'PRE_Plec' THEN 'N''{plec}'''
                               WHEN 'PRE_ImieOjca' THEN 'N''{imie_ojca}'''
                               WHEN 'PRE_ImieMatki' THEN 'N''{imie_matki}'''
                               WHEN 'PRE_Obywatelstwo' THEN 'N''{kraj}'''
                               WHEN 'PRE_MLDKraj' THEN 'N''{kraj}'''
                               WHEN 'PRE_MLDPowiat' THEN 'N''{powiat}'''
                               WHEN 'PRE_MLDGmina' THEN 'N''{gmina}'''
                               WHEN 'PRE_MLDUlica' THEN 'N''{ulica}'''
                               WHEN 'PRE_MLDNrDomu' THEN 'N''{nr_domu}'''
                               WHEN 'PRE_MLDNrLokalu' THEN 'N''{nr_lokalu}'''
                               WHEN 'PRE_MLDMiasto' THEN 'N''{miejscowosc}'''
                               WHEN 'PRE_MLDKodPocztowy' THEN 'N''{kod_pocztowy}'''
                               WHEN 'PRE_MLDPoczta' THEN 'N''{poczta}'''
                               WHEN 'PRE_HDKTelefon1' THEN 'N''{telefon}'''
                               WHEN 'PRE_HDKEmail' THEN 'N''{email}'''
                               WHEN 'PRE_DowOsobisty' THEN 'N''{seria_dok}'''
                               WHEN 'PRE_DowGdzie' THEN 'N''{organ_wyd}'''
                               WHEN 'PRE_ETAStawka' THEN CAST({podstawa_er} AS NVARCHAR(20))
                               WHEN 'PRE_UBZZusOd' THEN 'GETDATE()'
                               WHEN 'PRE_UBZJestEmerytal' THEN '{1 if ubezp_e else 0}'
                               WHEN 'PRE_UBZJestRentowe' THEN '{1 if ubezp_r else 0}'
                               WHEN 'PRE_UBZJestChorobowe' THEN '{1 if ubezp_c else 0}'
                               WHEN 'PRE_UBZJestWypad' THEN '0'
                               WHEN 'PRE_UBZZdrowOd' THEN CASE WHEN {1 if ubezp_z else 0} = 1 THEN 'GETDATE()' ELSE 'NULL' END
                               WHEN 'PRE_UBZEmerOd' THEN CASE WHEN {1 if ubezp_e else 0} = 1 THEN 'GETDATE()' ELSE 'NULL' END
                               WHEN 'PRE_UBZRentOd' THEN CASE WHEN {1 if ubezp_r else 0} = 1 THEN 'GETDATE()' ELSE 'NULL' END
                               WHEN 'PRE_UBZChorOd' THEN CASE WHEN {1 if ubezp_c else 0} = 1 THEN 'GETDATE()' ELSE 'NULL' END
                               WHEN 'PRE_IndywDRA' THEN '1'
                               WHEN 'PRE_Opis' THEN 'N''Właściciel - import z R2Płatnik'''
                               WHEN 'PRE_ImportRowId' THEN 'NEWID()'
                               WHEN 'PRE_TS_Zal' THEN 'GETDATE()'
                               WHEN 'PRE_TS_Mod' THEN 'GETDATE()'
                               WHEN 'PRE_OpeModKod' THEN 'N''ADMIN'''
                               WHEN 'PRE_OpeModNazwisko' THEN 'N''Administrator'''
                               WHEN 'PRE_OpeZalKod' THEN 'N''ADMIN'''
                               WHEN 'PRE_OpeZalNazwisko' THEN 'N''Administrator'''
                               WHEN 'PRE_KatId' THEN 'NULL'
                               ELSE 'src.' + c.name
                           END
                FROM sys.columns c WHERE c.object_id = OBJECT_ID('CDN.PracEtaty') AND c.is_computed = 0 AND c.system_type_id <> 189 ORDER BY c.column_id;
                SET @oesql =
                    'SET IDENTITY_INSERT CDN.PracEtaty ON; ' +
                    'INSERT INTO CDN.PracEtaty (' + @oec + ') SELECT ' + @oev +
                    ' FROM CDN.PracEtaty src WHERE src.PRE_PreId = ' + CAST(@tmplOwnPre AS NVARCHAR(10)) + '; ' +
                    'SET IDENTITY_INSERT CDN.PracEtaty OFF;';
                EXEC sp_executesql @oesql;
                BEGIN TRY SET IDENTITY_INSERT CDN.PracEtaty OFF; END TRY BEGIN CATCH END CATCH;
                PRINT N'    PracEtaty created (TypPracownika=1, owner)';
        END
        ELSE
        BEGIN
            -- Minimal INSERT (no existing records to use as template)
            SET IDENTITY_INSERT CDN.PracEtaty ON;
            INSERT INTO CDN.PracEtaty (
                PRE_PreId, PRE_PraId, PRE_TypPracownika, PRE_WlascicielId,
                PRE_Kod, PRE_Nazwisko, PRE_Imie1, PRE_Imie2,
                PRE_Pesel, PRE_DataUr, PRE_Plec,
                PRE_NipKraj, PRE_NipE, PRE_Regon, PRE_RachunekNr,
                PRE_HDKTelefon1, PRE_HDKEmail,
                PRE_MLDKraj, PRE_MLDUlica, PRE_MLDNrDomu, PRE_MLDNrLokalu,
                PRE_MLDMiasto, PRE_MLDKodPocztowy, PRE_MLDPoczta, PRE_MLDKodKraju,
                PRE_MLDPowiat, PRE_MLDGmina,
                PRE_DataOd, PRE_DataDo, PRE_ZatrudnionyOd,
                PRE_ETARodzajZatrudnienia, PRE_ETAStosunekPracy,
                PRE_ETAEtatL, PRE_ETAEtatM, PRE_ETAWymiar,
                PRE_ETAStawka,
                PRE_UBZTyuId, PRE_UBZJestEmerytal, PRE_UBZJestRentowe,
                PRE_UBZJestChorobowe, PRE_UBZJestWypad, PRE_IndywDRA,
                PRE_Obywatelstwo, PRE_ObywatelKodKraju,
                PRE_Opis, PRE_NazwaSkrocona, PRE_MiejsceUr,
                PRE_ImportRowId, PRE_KatId
            )
            VALUES (
                @nextPreId, @ownerPraId, 1, NULL,
                N'{kod}', N'{nazwisko}', N'{imie}', N'',
                N'{pesel}', {data_ur_sql}, N'{plec}',
                N'PL', N'{nip}', N'{regon}', N'{nr_rachunku}',
                N'{telefon}', N'{email}',
                N'{kraj}', N'{ulica}', N'{nr_domu}', N'{nr_lokalu}',
                N'{miejscowosc}', N'{kod_pocztowy}', N'{poczta}', N'PL',
                N'{powiat}', N'{gmina}',
                GETDATE(), '2099-12-31', GETDATE(),
                0, 0,
                1, 1, 1,
                {podstawa_er},
                510, {1 if ubezp_e else 0}, {1 if ubezp_r else 0},
                {1 if ubezp_c else 0}, 0, 1,
                N'{kraj}', N'PL',
                N'Właściciel - import z R2Płatnik', N'{kod}', N'Polska',
                NEWID(), NULL
            );
            SET IDENTITY_INSERT CDN.PracEtaty OFF;
            PRINT N'    PracEtaty created (minimal insert)';
        END;
        SET @nextPreId = @nextPreId + 1;
        END TRY
        BEGIN CATCH
            BEGIN TRY SET IDENTITY_INSERT CDN.PracEtaty OFF; END TRY BEGIN CATCH END CATCH;
            PRINT N'    PracEtaty SKIP: ' + ERROR_MESSAGE();
        END CATCH;
    END
    ELSE
    BEGIN
        -- Contract exists but maybe with wrong flags
        UPDATE CDN.PracEtaty
        SET PRE_TypPracownika = 1, PRE_WlascicielId = NULL
        WHERE PRE_PraId = @ownerPraId
          AND (PRE_TypPracownika <> 1 OR PRE_WlascicielId IS NOT NULL);
        IF @@ROWCOUNT > 0 PRINT N'    Fixed existing PracEtaty flags';
    END;
    
    SET @mergedInserted = @mergedInserted + 1;
END;
""")
            self.stats["processed"] += 1

        # Update next_ids so employees start after owners
        self.next_ids["pra_id"] = pra_count + 1

        console.print(f"[bold green]Owners MERGE SQL Generated:[/bold green]")
        console.print(f"  Updated: {self.stats.get('merged_updated', 0)}")
        console.print(f"  Inserted: {self.stats.get('merged_inserted', 0)}")
        console.print(f"  Total processed: {self.stats.get('processed', 0)}")
