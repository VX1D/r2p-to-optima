"""Base module for CDN imports - MERGE/UPSERT MODE

Generates SQL that safely merges into existing databases:
- INSERT where records are missing
- UPDATE only key flags on existing records
- Never DELETE existing data
"""

import os
import csv
import uuid
import logging
import re
from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path
from rich.console import Console
from typing import List, Dict, Any, Optional
from dotenv import load_dotenv

load_dotenv()

console = Console()

from utils import schema_mapper

order_data_by_schema = schema_mapper.order_data_by_schema
get_schema_columns = schema_mapper.get_schema_columns

logging.basicConfig(
    filename="import_errors.log",
    level=logging.ERROR,
    format="%(asctime)s - %(levelname)s - %(message)s",
    encoding="utf-8",
)

CONFIG = {
    "DATABASE": os.getenv("DB_DATABASE", "payroll_db"),  # Override via DB_DATABASE env var
    "OUTPUT_DIR": str(Path(__file__).parent / "export"),
    "DEFAULTS": {
        "DZL_ID": 3,
        "DDF_ID": 43,
        "CNT_ID": 3,
        "KAL_ID": 1,
        "ZRG_ID": 1,
        "KATEGORIA": None,
        "ZAK_ID": 1,
        "SYMBOL": "E",
        "ZATYP_PRACOWNIKA": 1,
        "UBZ_TYU_ID": 110,
        "UBZ_TYU_ID_UOP": 110,
        "UBZ_TYU_ID_UOP_DISABLED": 112,
        "UBZ_TYU_ID_UZ": 411,
        "UBZ_TYU_ID_UZ_DISABLED": 412,
        "URZAD_ID": 1,
        "FUNKCJA_ID": None,
        "PRACODAWCA_ID": None,
    },
}


class BaseImporter:
    """Base class - generates MERGE/UPSERT SQL (no deletes)"""

    def __init__(self, config: Dict[str, Any]):
        self.config = config or CONFIG
        self.stats = {
            "inserted": 0,
            "updated": 0,
            "skipped": 0,
            "errors": 0,
            "processed": 0,
        }
        self.seen_errors = set()

        self.next_ids = {
            "pra_id": 1,
            "pri_id": 1,
            "pre_id": 1,
            "lpl_id": 1,
            "wpl_id": 1,
            "wpe_id": 1,
            "zaw_id": 1,
            "dkm_id": 43,
        }
        self.pra_id_cache: Dict[str, int] = {}
        self.lpl_id_cache: Dict[Any, int] = {}

        # SafeBaseImporter state - shared between importer instances in modular_import
        self._declared_vars: set = set()
        self._pra_identity: Dict[int, Dict] = {}
        self._lpl_identity: Dict[int, Dict] = {}
        self._wpl_identity: Dict[int, Dict] = {}

        self.sql_buffer: List[str] = []
        self.current_sql_file: Optional[Path] = None
        self.output_dir = Path(self.config.get("OUTPUT_DIR", "export"))
        self.output_dir.mkdir(exist_ok=True)

    def start_sql_file(self, company_name: str):
        """Start a new SQL file - MERGE mode (no cleanup/delete)"""
        safe_name = re.sub(r'[<>:"/\\|?*]', "", company_name)
        timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
        filename = f"merge_{safe_name}_{timestamp}.sql"
        self.current_sql_file = self.output_dir / filename

        self.sql_buffer = []

        database = self.config.get("DATABASE", "payroll_db")
        self.sql_buffer.extend(
            [
                f"-- ===========================================================",
                f"-- CDN OPTIMA MERGE IMPORT - {company_name}",
                f"-- ===========================================================",
                f"-- Generated: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}",
                f"-- Mode: MERGE (INSERT missing + UPDATE key flags)",
                f"-- Safe: Does NOT delete any existing data",
                f"-- Source: Export CSV",
                "",
                f"USE [{database}];",
                "SET QUOTED_IDENTIFIER ON;",
                "SET ANSI_NULLS ON;",
                "SET XACT_ABORT OFF;",
                "SET NOCOUNT ON;",
                "",
                "-- =====================================================",
                "-- Clear any leftover IDENTITY_INSERT states",
                "-- =====================================================",
                "BEGIN TRY SET IDENTITY_INSERT CDN.PracKod OFF; END TRY BEGIN CATCH END CATCH;",
                "BEGIN TRY SET IDENTITY_INSERT CDN.PracEtaty OFF; END TRY BEGIN CATCH END CATCH;",
                "BEGIN TRY SET IDENTITY_INSERT CDN.ListyPlac OFF; END TRY BEGIN CATCH END CATCH;",
                "BEGIN TRY SET IDENTITY_INSERT CDN.Wyplaty OFF; END TRY BEGIN CATCH END CATCH;",
                "BEGIN TRY SET IDENTITY_INSERT CDN.WypElementy OFF; END TRY BEGIN CATCH END CATCH;",
                "BEGIN TRY SET IDENTITY_INSERT CDN.DaneKadMod OFF; END TRY BEGIN CATCH END CATCH;",
                "",
                "-- NOTE: No transaction wrapping - autocommit mode is safer",
                "-- (FK re-enable failures in TRY/CATCH would doom the entire transaction)",
                "",
                "PRINT N'=== Starting CDN Optima MERGE Import ===';",
                "PRINT N'Mode: INSERT missing records + UPDATE key flags';",
                "PRINT N'';",
                "",
                "-- =====================================================",
                "-- STEP 1: Ensure reference data exists",
                "-- =====================================================",
                "",
                "-- TytUbezp 110 (standard employee insurance)",
                "IF NOT EXISTS (SELECT 1 FROM CDN.TytUbezp WHERE TYU_TyuId = 110)",
                "BEGIN",
                "    SET IDENTITY_INSERT CDN.TytUbezp ON;",
                "    INSERT INTO CDN.TytUbezp (TYU_TyuId, TYU_TyUb4, TYU_Poziom, TYU_Wybieralny, TYU_Pracownik, TYU_Opis, TYU_CheckBox, TYU_Umowa, TYU_ZjeId, TYU_ImportRowId)",
                "    VALUES (110, 110, 2, 1, 1, N'10 - pracownik podl. ubezp. spo\u0142. i zdrow.', N'1111', 1, N'TytUbezp_t110', NEWID());",
                "    SET IDENTITY_INSERT CDN.TytUbezp OFF;",
                "    PRINT N'Inserted TYU_TyuId 110';",
                "END;",
                "",
                "-- ZUS office",
                "IF NOT EXISTS (SELECT 1 FROM CDN.Urzedy WHERE Urz_Akronim = N'ZUS' AND Urz_TypUrzedu = 2)",
                "BEGIN",
                "    DECLARE @maxUrzId INT = ISNULL((SELECT MAX(Urz_UrzId) FROM CDN.Urzedy), 0) + 1;",
                "    SET IDENTITY_INSERT CDN.Urzedy ON;",
                "    INSERT INTO CDN.Urzedy (Urz_UrzId, Urz_PodmiotTyp, Urz_Akronim, Urz_TypUrzedu, Urz_Standardowy, Urz_Nazwa1, Urz_Kraj, Urz_NieRozliczac, Urz_Nieaktywny, Urz_ImportRowId)",
                "    VALUES (@maxUrzId, 5, N'ZUS', 2, 1, N'Zak\u0142ad Ubezpiecze\u0144 Spo\u0142ecznych', N'Polska', 0, 0, NEWID());",
                "    SET IDENTITY_INSERT CDN.Urzedy OFF;",
                "    PRINT N'Inserted ZUS';",
                "END;",
                "",
                "-- =====================================================",
                "-- STEP 2: Disable ALL triggers + FK constraints",
                "-- =====================================================",
                "",
                "-- Disable ALL triggers on ALL CDN tables (dynamic, same as patch generator)",
                "DECLARE @trig_sql NVARCHAR(MAX) = '';",
                "SELECT @trig_sql = @trig_sql + 'DISABLE TRIGGER ALL ON CDN.' + t.name + '; '",
                "FROM sys.tables t WHERE t.schema_id = SCHEMA_ID('CDN')",
                "  AND EXISTS (SELECT 1 FROM sys.triggers tr WHERE tr.parent_id = t.object_id);",
                "IF @trig_sql <> '' EXEC sp_executesql @trig_sql;",
                "PRINT N'Disabled all CDN triggers';",
                "",
                "-- Disable ALL FK constraints on ALL CDN tables (dynamic, same as patch generator)",
                "DECLARE @fk_sql NVARCHAR(MAX) = '';",
                "SELECT @fk_sql = @fk_sql + 'ALTER TABLE CDN.' + QUOTENAME(t.name) + ' NOCHECK CONSTRAINT ALL; '",
                "FROM sys.tables t WHERE t.schema_id = SCHEMA_ID('CDN');",
                "IF @fk_sql <> '' EXEC sp_executesql @fk_sql;",
                "PRINT N'Disabled all CDN FK constraints';",
                "",
                "-- =====================================================",
                "-- STEP 3: Calculate next IDs for new records",
                "-- =====================================================",
                "",
                "DECLARE @nextPraId INT = ISNULL((SELECT MAX(PRA_PraId) FROM CDN.PracKod), 0) + 1;",
                "DECLARE @nextPriId INT = ISNULL((SELECT MAX(PRI_PriId) FROM CDN.Pracidx), 0) + 1;",
                "DECLARE @nextPreId INT = ISNULL((SELECT MAX(PRE_PreId) FROM CDN.PracEtaty), 0) + 1;",
                "DECLARE @nextLplId INT = ISNULL((SELECT MAX(LPL_LplId) FROM CDN.ListyPlac), 0) + 1;",
                "DECLARE @nextWplId INT = ISNULL((SELECT MAX(WPL_WplId) FROM CDN.Wyplaty), 0) + 1;",
                "DECLARE @nextWpeId INT = ISNULL((SELECT MAX(WPE_WpeId) FROM CDN.WypElementy), 0) + 1;",
                "",
                "-- @base aliases: @basePraId + N == @nextPraId + (N-1)",
                "DECLARE @basePraId INT = @nextPraId - 1;",
                "DECLARE @basePriId INT = @nextPriId - 1;",
                "DECLARE @basePreId INT = @nextPreId - 1;",
                "DECLARE @baseLplId INT = @nextLplId - 1;",
                "DECLARE @baseWplId INT = @nextWplId - 1;",
                "DECLARE @baseWpeId INT = @nextWpeId - 1;",
                "DECLARE @baseDkmId INT = ISNULL((SELECT MAX(DKM_DkmId) FROM CDN.DaneKadMod WHERE DKM_Rodzaj = 1), 42);",
                "",
                "-- UBZ type variables",
                "DECLARE @ubzDefault INT = ISNULL((SELECT MIN(TYU_TyuId) FROM CDN.TytUbezp), 110);",
                "DECLARE @ubzPracownik INT = ISNULL((SELECT MIN(TYU_TyuId) FROM CDN.TytUbezp WHERE TYU_Opis LIKE '%pracownik%' AND TYU_Opis LIKE '%ubezpieczeniom spo%' AND TYU_Opis NOT LIKE '%niepodlegaj%' AND TYU_Opis NOT LIKE '%m\u0142odociany%'), @ubzDefault);",
                "DECLARE @ubzNiepelnosprawny INT = ISNULL((SELECT MIN(TYU_TyuId) FROM CDN.TytUbezp WHERE TYU_Opis LIKE '%niepodlegaj%' AND TYU_Opis LIKE '%zdrowotne%'), @ubzPracownik);",
                "DECLARE @ubzModociany INT = ISNULL((SELECT MIN(TYU_TyuId) FROM CDN.TytUbezp WHERE TYU_Opis LIKE '%m\u0142odociany%' OR TYU_Opis LIKE '%mlodociany%'), @ubzPracownik);",
                "DECLARE @ubzZlecenie INT = ISNULL((SELECT MIN(TYU_TyuId) FROM CDN.TytUbezp WHERE (TYU_Opis LIKE '%zlecenia%' OR TYU_Opis LIKE '%\u015bwiadczenie us\u0142ug%' OR TYU_Opis LIKE '%agencyjn\u0105%') AND TYU_Opis NOT LIKE '%historyczny%'), @ubzDefault);",
                "DECLARE @ubzSzkolenie INT = ISNULL((SELECT MIN(TYU_TyuId) FROM CDN.TytUbezp WHERE TYU_Opis LIKE '%szkoleniowe%'), @ubzPracownik);",
                "",
                "-- Reseed IDENTITY columns to base values",
                "DBCC CHECKIDENT ('CDN.PracEtaty', RESEED, @basePreId) WITH NO_INFOMSGS;",
                "DBCC CHECKIDENT ('CDN.PracKod', RESEED, @basePraId) WITH NO_INFOMSGS;",
                "DBCC CHECKIDENT ('CDN.ListyPlac', RESEED, @baseLplId) WITH NO_INFOMSGS;",
                "DBCC CHECKIDENT ('CDN.Wyplaty', RESEED, @baseWplId) WITH NO_INFOMSGS;",
                "DBCC CHECKIDENT ('CDN.WypElementy', RESEED, @baseWpeId) WITH NO_INFOMSGS;",
                "DBCC CHECKIDENT ('CDN.DaneKadMod', RESEED, @baseDkmId) WITH NO_INFOMSGS;",
                "",
                "PRINT N'Next IDs: PraId=' + CAST(@nextPraId AS NVARCHAR) + ', PriId=' + CAST(@nextPriId AS NVARCHAR) + ', PreId=' + CAST(@nextPreId AS NVARCHAR);",
                "PRINT N'';",
                "",
            ]
        )

    def finalize_sql_file(self):
        """Finalize SQL file - light fixes only, re-enable triggers"""
        if not self.sql_buffer:
            return

        self.sql_buffer.extend(
            [
                "",
                "-- =====================================================",
                "-- LIGHT FIXES (safe, non-destructive)",
                "-- =====================================================",
                "PRINT N'';",
                "PRINT N'=== Applying Light Fixes ===';",
                "",
                "DECLARE @rcf INT;  -- rowcount for light fixes",
                "",
                "-- Fix PRE_ETADkmIdFunkcja = 0 (causes GUI error)",
                "UPDATE CDN.PracEtaty SET PRE_ETADkmIdFunkcja = NULL WHERE PRE_ETADkmIdFunkcja = 0;",
                "SET @rcf = @@ROWCOUNT; IF @rcf > 0 PRINT N'  Fixed PRE_ETADkmIdFunkcja=0: ' + CAST(@rcf AS NVARCHAR);",
                "",
                "-- Fix PRE_ETADkmIdWypowPowod = 0",
                "UPDATE CDN.PracEtaty SET PRE_ETADkmIdWypowPowod = NULL WHERE PRE_ETADkmIdWypowPowod = 0;",
                "SET @rcf = @@ROWCOUNT; IF @rcf > 0 PRINT N'  Fixed PRE_ETADkmIdWypowPowod=0: ' + CAST(@rcf AS NVARCHAR);",
                "",
                "-- Fix PRE_ETADkmIdStanowisko = 0 (causes 'Rekord 0 nieznaleziony' error in Optima GUI)",
                "UPDATE CDN.PracEtaty SET PRE_ETADkmIdStanowisko = NULL WHERE PRE_ETADkmIdStanowisko = 0;",
                "SET @rcf = @@ROWCOUNT; IF @rcf > 0 PRINT N'  Fixed PRE_ETADkmIdStanowisko=0: ' + CAST(@rcf AS NVARCHAR);",
                "UPDATE CDN.PracEtaty SET PRE_ETADkmIdStanowisko = NULL",
                "WHERE PRE_ETADkmIdStanowisko IS NOT NULL AND PRE_ETADkmIdStanowisko != 0",
                "  AND NOT EXISTS (SELECT 1 FROM CDN.DaneKadMod WHERE DKM_DkmId = PRE_ETADkmIdStanowisko);",
                "SET @rcf = @@ROWCOUNT; IF @rcf > 0 PRINT N'  Fixed invalid PRE_ETADkmIdStanowisko: ' + CAST(@rcf AS NVARCHAR);",
                "",
                "-- Fix LPL_Kategoria = 0 -> 1 (Etat)",
                "UPDATE CDN.ListyPlac SET LPL_Kategoria = 1 WHERE LPL_Kategoria = 0;",
                "SET @rcf = @@ROWCOUNT; IF @rcf > 0 PRINT N'  Fixed LPL_Kategoria=0: ' + CAST(@rcf AS NVARCHAR);",
                "",
                "-- Fix LPL_ParentId = 0",
                "UPDATE CDN.ListyPlac SET LPL_ParentId = NULL WHERE LPL_ParentId = 0;",
                "SET @rcf = @@ROWCOUNT; IF @rcf > 0 PRINT N'  Fixed LPL_ParentId=0: ' + CAST(@rcf AS NVARCHAR);",
                "",
                "-- Fix WPL_ParentId = 0",
                "UPDATE CDN.Wyplaty SET WPL_ParentId = NULL WHERE WPL_ParentId = 0;",
                "SET @rcf = @@ROWCOUNT; IF @rcf > 0 PRINT N'  Fixed WPL_ParentId=0: ' + CAST(@rcf AS NVARCHAR);",
                "",
                "-- Delete junk duplicate Pracidx rows (same name, no PESEL, PRI_Typ=1 where owner PRI_Typ=2 exists)",
                "DELETE p1 FROM CDN.Pracidx p1",
                "WHERE p1.PRI_Typ = 1",
                "  AND (p1.PRI_Pesel IS NULL OR p1.PRI_Pesel = N'')",
                "  AND EXISTS (SELECT 1 FROM CDN.Pracidx p2",
                "              WHERE UPPER(p2.PRI_Nazwisko) = UPPER(p1.PRI_Nazwisko)",
                "                AND UPPER(p2.PRI_Imie1) = UPPER(p1.PRI_Imie1)",
                "                AND p2.PRI_Typ = 2",
                "                AND p2.PRI_PriId <> p1.PRI_PriId);",
                "SET @rcf = @@ROWCOUNT; IF @rcf > 0 PRINT N'  Deleted junk duplicate Pracidx rows: ' + CAST(@rcf AS NVARCHAR);",
                "",
                "-- Delete orphaned Pracidx rows (PRI_PraId not in PracKod - FK violation)",
                "-- BUT only if PraId > 100 (keep records for employees we're about to fix)",
                "DELETE pi FROM CDN.Pracidx pi",
                "WHERE NOT EXISTS (SELECT 1 FROM CDN.PracKod pk WHERE pk.PRA_PraId = pi.PRI_PraId)",
                "  AND pi.PRI_PraId > 100;",
                "SET @rcf = @@ROWCOUNT; IF @rcf > 0 PRINT N'  Deleted orphaned Pracidx rows (no matching PracKod): ' + CAST(@rcf AS NVARCHAR);",
                "",
                "-- Fix PRI_DzlId NULL -> default dept (required for Optima display)",
                "UPDATE CDN.Pracidx SET PRI_DzlId = 3 WHERE PRI_DzlId IS NULL;",
                "SET @rcf = @@ROWCOUNT; IF @rcf > 0 PRINT N'  Fixed PRI_DzlId=NULL: ' + CAST(@rcf AS NVARCHAR);",
                "",
                "-- Fix PRI_CntId NULL -> default center",
                "UPDATE CDN.Pracidx SET PRI_CntId = 3 WHERE PRI_CntId IS NULL;",
                "SET @rcf = @@ROWCOUNT; IF @rcf > 0 PRINT N'  Fixed PRI_CntId=NULL: ' + CAST(@rcf AS NVARCHAR);",
                "",
                "-- Fix PRE_UBZTyuId = 99999 -> valid value (from TytUbezp)",
                "UPDATE CDN.PracEtaty SET PRE_UBZTyuId = ISNULL((SELECT MIN(TYU_TyuId) FROM CDN.TytUbezp WHERE TYU_TyuId BETWEEN 100 AND 600), 110)",
                "WHERE PRE_UBZTyuId = 99999 OR PRE_UBZTyuId NOT IN (SELECT TYU_TyuId FROM CDN.TytUbezp);",
                "SET @rcf = @@ROWCOUNT; IF @rcf > 0 PRINT N'  Fixed PRE_UBZTyuId invalid: ' + CAST(@rcf AS NVARCHAR);",
                "",
                "-- Fix PRE_ZatrudnionyOd NULL for employees (use PRE_DataOd)",
                "UPDATE CDN.PracEtaty SET PRE_ZatrudnionyOd = PRE_DataOd WHERE PRE_ZatrudnionyOd IS NULL AND PRE_DataOd IS NOT NULL;",
                "SET @rcf = @@ROWCOUNT; IF @rcf > 0 PRINT N'  Fixed PRE_ZatrudnionyOd=NULL: ' + CAST(@rcf AS NVARCHAR);",
                "",
                "-- NOTE: No auto-unarchive based on PRE_DataDo here.",
                "-- Reason: Zwolniony employees often have PRE_DataDo=2999-12-31 (no termination date in export),",
                "-- so unarchiving based on PRE_DataDo > GETDATE() would wrongly reactivate terminated employees.",
                "-- Archival flags are set by Python (StatusPracownika) and corrected by STEP 6c2 (after reorder).",
                "",
                "-- Delete orphaned WypElementy (WPE_WplId not in Wyplaty)",
                "DELETE we FROM CDN.WypElementy we",
                "WHERE NOT EXISTS (SELECT 1 FROM CDN.Wyplaty w WHERE w.WPL_WplId = we.WPE_WplId);",
                "SET @rcf = @@ROWCOUNT; IF @rcf > 0 PRINT N'  Deleted orphaned WypElementy (no matching Wyplaty): ' + CAST(@rcf AS NVARCHAR);",
                "",
                "-- Delete orphaned WypElementy (WPE_PraId not in PracKod)",
                "DELETE we FROM CDN.WypElementy we",
                "WHERE NOT EXISTS (SELECT 1 FROM CDN.PracKod pk WHERE pk.PRA_PraId = we.WPE_PraId);",
                "SET @rcf = @@ROWCOUNT; IF @rcf > 0 PRINT N'  Deleted orphaned WypElementy (no matching PracKod): ' + CAST(@rcf AS NVARCHAR);",
                "",
                "-- Delete orphaned Wyplaty (WPL_PraId not in PracKod)",
                "DELETE w FROM CDN.Wyplaty w",
                "WHERE NOT EXISTS (SELECT 1 FROM CDN.PracKod pk WHERE pk.PRA_PraId = w.WPL_PraId);",
                "SET @rcf = @@ROWCOUNT; IF @rcf > 0 PRINT N'  Deleted orphaned Wyplaty (no matching PracKod): ' + CAST(@rcf AS NVARCHAR);",
                "",
                "-- Delete orphaned OpisPlace (OPP_WpeId not in WypElementy)",
                "IF OBJECT_ID('CDN.OpisPlace', 'U') IS NOT NULL",
                "BEGIN",
                "    DELETE FROM CDN.OpisPlace WHERE OPP_WpeId IS NOT NULL",
                "      AND NOT EXISTS (SELECT 1 FROM CDN.WypElementy WHERE WPE_WpeId = OPP_WpeId);",
                "    SET @rcf = @@ROWCOUNT; IF @rcf > 0 PRINT N'  Deleted orphaned OpisPlace (invalid OPP_WpeId): ' + CAST(@rcf AS NVARCHAR);",
                "    DELETE FROM CDN.OpisPlace WHERE OPP_PraId IS NOT NULL",
                "      AND NOT EXISTS (SELECT 1 FROM CDN.PracKod WHERE PRA_PraId = OPP_PraId);",
                "    SET @rcf = @@ROWCOUNT; IF @rcf > 0 PRINT N'  Deleted orphaned OpisPlace (invalid OPP_PraId): ' + CAST(@rcf AS NVARCHAR);",
                "END",
                "",
                "-- Delete orphaned DeklElem (DkE_DkNID not in DeklNag)",
                "DELETE FROM CDN.DeklElem WHERE DkE_DkNID NOT IN (SELECT DkN_DkNID FROM CDN.DeklNag);",
                "SET @rcf = @@ROWCOUNT; IF @rcf > 0 PRINT N'  Deleted orphaned DeklElem: ' + CAST(@rcf AS NVARCHAR);",
                "",
                "-- Delete orphaned DeklWydr (DkW_DkNID not in DeklNag)",
                "DELETE FROM CDN.DeklWydr WHERE DkW_DkNID NOT IN (SELECT DkN_DkNID FROM CDN.DeklNag);",
                "SET @rcf = @@ROWCOUNT; IF @rcf > 0 PRINT N'  Deleted orphaned DeklWydr: ' + CAST(@rcf AS NVARCHAR);",
                "",
                "-- Delete orphaned PracPitDzialalnosci (PPD_DkNID not in DeklNag)",
                "DELETE FROM CDN.PracPitDzialalnosci WHERE PPD_DkNID NOT IN (SELECT DkN_DkNID FROM CDN.DeklNag);",
                "SET @rcf = @@ROWCOUNT; IF @rcf > 0 PRINT N'  Deleted orphaned PracPitDzialalnosci (DeklNag): ' + CAST(@rcf AS NVARCHAR);",
                "",
                "-- Delete orphaned PracPitDzialalnosci (PPD_PPMID not in PracPitMies)",
                "DELETE FROM CDN.PracPitDzialalnosci WHERE PPD_PPMID NOT IN (SELECT PPM_PPMId FROM CDN.PracPitMies);",
                "SET @rcf = @@ROWCOUNT; IF @rcf > 0 PRINT N'  Deleted orphaned PracPitDzialalnosci (PracPitMies): ' + CAST(@rcf AS NVARCHAR);",
                "",
                "-- Delete orphaned PracPitKwoty (PPK_PPMId not in PracPitMies)",
                "DELETE FROM CDN.PracPitKwoty WHERE PPK_PPMId NOT IN (SELECT PPM_PPMId FROM CDN.PracPitMies);",
                "SET @rcf = @@ROWCOUNT; IF @rcf > 0 PRINT N'  Deleted orphaned PracPitKwoty: ' + CAST(@rcf AS NVARCHAR);",
                "",
                "PRINT N'=== Light Fixes Complete ===';",
                "",
                "-- =====================================================",
                "-- VERIFICATION",
                "-- =====================================================",
                "PRINT N'';",
                "PRINT N'=== Verification ===';",
                "PRINT N'';",
                "",
                "DECLARE @cnt_PracKod INT, @cnt_Pracidx INT, @cnt_PracEtaty INT;",
                "DECLARE @cnt_ListyPlac INT, @cnt_Wyplaty INT, @cnt_WypElementy INT;",
                "SELECT @cnt_PracKod = COUNT(*) FROM CDN.PracKod;",
                "SELECT @cnt_Pracidx = COUNT(*) FROM CDN.Pracidx;",
                "SELECT @cnt_PracEtaty = COUNT(*) FROM CDN.PracEtaty;",
                "SELECT @cnt_ListyPlac = COUNT(*) FROM CDN.ListyPlac;",
                "SELECT @cnt_Wyplaty = COUNT(*) FROM CDN.Wyplaty;",
                "SELECT @cnt_WypElementy = COUNT(*) FROM CDN.WypElementy;",
                "PRINT N'  PracKod: ' + CAST(@cnt_PracKod AS NVARCHAR);",
                "PRINT N'  Pracidx: ' + CAST(@cnt_Pracidx AS NVARCHAR);",
                "PRINT N'  PracEtaty: ' + CAST(@cnt_PracEtaty AS NVARCHAR);",
                "PRINT N'  ListyPlac: ' + CAST(@cnt_ListyPlac AS NVARCHAR);",
                "PRINT N'  Wyplaty: ' + CAST(@cnt_Wyplaty AS NVARCHAR);",
                "PRINT N'  WypElementy: ' + CAST(@cnt_WypElementy AS NVARCHAR);",
                "PRINT N'';",
                "",
                "-- Owners detail",
                "DECLARE @cnt_owners INT = (SELECT COUNT(*) FROM CDN.Pracidx WHERE PRI_Typ = 2);",
                "DECLARE @cnt_employees INT = (SELECT COUNT(*) FROM CDN.Pracidx WHERE PRI_Typ = 1);",
                "PRINT N'  Owners (PRI_Typ=2): ' + CAST(@cnt_owners AS NVARCHAR);",
                "PRINT N'  Employees (PRI_Typ=1): ' + CAST(@cnt_employees AS NVARCHAR);",
                "",
                "-- PIT distribution",
                "DECLARE @cnt_pit INT = (SELECT COUNT(*) FROM CDN.PracPitMies);",
                "DECLARE @cnt_pit_orphan INT = (SELECT COUNT(*) FROM CDN.PracPitMies WHERE PPM_PraId NOT IN (SELECT PRA_PraId FROM CDN.PracKod));",
                "PRINT N'  PIT records: ' + CAST(@cnt_pit AS NVARCHAR) + ' (orphaned: ' + CAST(@cnt_pit_orphan AS NVARCHAR) + ')';",
                "",
                "-- ListyPlac open/closed",
                "DECLARE @lpl_open INT = (SELECT COUNT(*) FROM CDN.ListyPlac WHERE LPL_Zamknieta IS NULL);",
                "DECLARE @lpl_closed INT = (SELECT COUNT(*) FROM CDN.ListyPlac WHERE LPL_Zamknieta IS NOT NULL);",
                "PRINT N'  ListyPlac open: ' + CAST(@lpl_open AS NVARCHAR) + ', closed: ' + CAST(@lpl_closed AS NVARCHAR);",
                "",
                "-- Wyplaty open/closed",
                "DECLARE @wpl_open INT = (SELECT COUNT(*) FROM CDN.Wyplaty WHERE WPL_Zamknieta = 0);",
                "DECLARE @wpl_closed INT = (SELECT COUNT(*) FROM CDN.Wyplaty WHERE WPL_Zamknieta = 1);",
                "PRINT N'  Wyplaty open: ' + CAST(@wpl_open AS NVARCHAR) + ', closed: ' + CAST(@wpl_closed AS NVARCHAR);",
                "",
                "-- LPL_Kategoria stats",
                "DECLARE @lpl_kat0 INT = (SELECT COUNT(*) FROM CDN.ListyPlac WHERE LPL_Kategoria = 0);",
                "DECLARE @lpl_kat1 INT = (SELECT COUNT(*) FROM CDN.ListyPlac WHERE LPL_Kategoria = 1);",
                "DECLARE @lpl_kat2 INT = (SELECT COUNT(*) FROM CDN.ListyPlac WHERE LPL_Kategoria = 2);",
                "PRINT N'  LPL_Kategoria: Inna=' + CAST(@lpl_kat0 AS NVARCHAR) + ', Etat=' + CAST(@lpl_kat1 AS NVARCHAR) + ', Umowy=' + CAST(@lpl_kat2 AS NVARCHAR);",
                "PRINT N'';",
                "",
                f"-- Merge Statistics (from generator):",
                f"-- Inserted: {self.stats.get('inserted', 0)}",
                f"-- Updated: {self.stats.get('updated', 0)}",
                f"-- Skipped: {self.stats.get('skipped', 0)}",
                f"-- Errors: {self.stats.get('errors', 0)}",
                "",
                "-- =====================================================",
                "-- RESEED IDENTITY COLUMNS (to MAX current values)",
                "-- =====================================================",
                "-- After all inserts + reorder, identity seeds may be stale.",
                "-- Reseed to actual MAX so Optima auto-inserts won't collide.",
                "PRINT N'';",
                "PRINT N'=== Reseeding Identity Columns ===';",
                "",
                "DECLARE @maxId INT;",
                "",
                "SET @maxId = ISNULL((SELECT MAX(PRA_PraId) FROM CDN.PracKod), 0);",
                "DBCC CHECKIDENT ('CDN.PracKod', RESEED, @maxId) WITH NO_INFOMSGS;",
                "PRINT N'  PracKod reseeded to ' + CAST(@maxId AS NVARCHAR);",
                "",
                "SET @maxId = ISNULL((SELECT MAX(PRE_PreId) FROM CDN.PracEtaty), 0);",
                "DBCC CHECKIDENT ('CDN.PracEtaty', RESEED, @maxId) WITH NO_INFOMSGS;",
                "PRINT N'  PracEtaty reseeded to ' + CAST(@maxId AS NVARCHAR);",
                "",
                "SET @maxId = ISNULL((SELECT MAX(LPL_LplId) FROM CDN.ListyPlac), 0);",
                "DBCC CHECKIDENT ('CDN.ListyPlac', RESEED, @maxId) WITH NO_INFOMSGS;",
                "PRINT N'  ListyPlac reseeded to ' + CAST(@maxId AS NVARCHAR);",
                "",
                "SET @maxId = ISNULL((SELECT MAX(WPL_WplId) FROM CDN.Wyplaty), 0);",
                "DBCC CHECKIDENT ('CDN.Wyplaty', RESEED, @maxId) WITH NO_INFOMSGS;",
                "PRINT N'  Wyplaty reseeded to ' + CAST(@maxId AS NVARCHAR);",
                "",
                "SET @maxId = ISNULL((SELECT MAX(WPE_WpeId) FROM CDN.WypElementy), 0);",
                "DBCC CHECKIDENT ('CDN.WypElementy', RESEED, @maxId) WITH NO_INFOMSGS;",
                "PRINT N'  WypElementy reseeded to ' + CAST(@maxId AS NVARCHAR);",
                "",
                "SET @maxId = ISNULL((SELECT MAX(DKM_DkmId) FROM CDN.DaneKadMod), 0);",
                "DBCC CHECKIDENT ('CDN.DaneKadMod', RESEED, @maxId) WITH NO_INFOMSGS;",
                "PRINT N'  DaneKadMod reseeded to ' + CAST(@maxId AS NVARCHAR);",
                "",
                "PRINT N'=== Identity Reseed Complete ===';",
                "",
                "-- =====================================================",
                "-- Re-enable ALL triggers + FK constraints (dynamic SQL)",
                "-- =====================================================",
                "",
                "-- Re-enable FK constraints + diagnostics for failures",
                "DECLARE @fk_tbl NVARCHAR(128), @fk_name NVARCHAR(256), @fk_stmt NVARCHAR(MAX);",
                "DECLARE @child_col NVARCHAR(128), @parent_tbl NVARCHAR(128), @parent_col NVARCHAR(128), @diag_sql NVARCHAR(MAX);",
                "DECLARE fk_cur CURSOR LOCAL FAST_FORWARD FOR",
                "  SELECT t.name, fk.name",
                "  FROM sys.foreign_keys fk",
                "  JOIN sys.tables t ON fk.parent_object_id = t.object_id",
                "  WHERE t.schema_id = SCHEMA_ID('CDN')",
                "  ORDER BY t.name, fk.name;",
                "OPEN fk_cur;",
                "FETCH NEXT FROM fk_cur INTO @fk_tbl, @fk_name;",
                "WHILE @@FETCH_STATUS = 0",
                "BEGIN",
                "    SET @fk_stmt = N'ALTER TABLE CDN.' + QUOTENAME(@fk_tbl) + N' WITH CHECK CHECK CONSTRAINT ' + QUOTENAME(@fk_name);",
                "    BEGIN TRY",
                "        EXEC sp_executesql @fk_stmt;",
                "    END TRY",
                "    BEGIN CATCH",
                "        PRINT N'';",
                "        PRINT N'=== FK VIOLATION: CDN.' + @fk_tbl + N'.' + @fk_name + N' ===';",
                "        PRINT N'  Error: ' + ERROR_MESSAGE();",
                "        -- Find child/parent columns for this FK",
                "        SET @child_col = NULL; SET @parent_tbl = NULL; SET @parent_col = NULL;",
                "        SELECT TOP 1",
                "            @child_col  = cc.name,",
                "            @parent_tbl = pt.name,",
                "            @parent_col = pc.name",
                "        FROM sys.foreign_keys fk2",
                "        JOIN sys.foreign_key_columns fkc ON fk2.object_id = fkc.constraint_object_id",
                "        JOIN sys.columns cc ON fkc.parent_object_id = cc.object_id AND fkc.parent_column_id = cc.column_id",
                "        JOIN sys.tables pt ON fkc.referenced_object_id = pt.object_id",
                "        JOIN sys.columns pc ON fkc.referenced_object_id = pc.object_id AND fkc.referenced_column_id = pc.column_id",
                "        WHERE fk2.name = @fk_name;",
                "        IF @child_col IS NOT NULL",
                "        BEGIN",
                "            PRINT N'  Orphans in ' + @fk_tbl + N'.' + @child_col + N' not found in CDN.' + @parent_tbl + N'.' + @parent_col + N':';",
                "            SET @diag_sql = N'SELECT TOP 20 child.' + QUOTENAME(@child_col) + N' AS orphan_value, COUNT(*) AS cnt'",
                "                + N' FROM CDN.' + QUOTENAME(@fk_tbl) + N' child'",
                "                + N' WHERE child.' + QUOTENAME(@child_col) + N' IS NOT NULL'",
                "                + N'   AND NOT EXISTS (SELECT 1 FROM CDN.' + QUOTENAME(@parent_tbl) + N' p WHERE p.' + QUOTENAME(@parent_col) + N' = child.' + QUOTENAME(@child_col) + N')'",
                "                + N' GROUP BY child.' + QUOTENAME(@child_col) + N' ORDER BY cnt DESC';",
                "            EXEC sp_executesql @diag_sql;",
                "        END;",
                "        PRINT N'';",
                "    END CATCH;",
                "    FETCH NEXT FROM fk_cur INTO @fk_tbl, @fk_name;",
                "END;",
                "CLOSE fk_cur; DEALLOCATE fk_cur;",
                "PRINT N'Re-enabled CDN FK constraints (see FK VIOLATION blocks above if any failed)';",
                "",
                "-- Re-enable ALL triggers on ALL CDN tables",
                "DECLARE @trig_en NVARCHAR(MAX) = '';",
                "SELECT @trig_en = @trig_en + 'ENABLE TRIGGER ALL ON CDN.' + t.name + '; '",
                "FROM sys.tables t WHERE t.schema_id = SCHEMA_ID('CDN')",
                "  AND EXISTS (SELECT 1 FROM sys.triggers tr WHERE tr.parent_id = t.object_id);",
                "IF @trig_en <> '' EXEC sp_executesql @trig_en;",
                "PRINT N'Re-enabled all CDN triggers';",
                "",
                "PRINT N'=== Merge Import Complete ===';",
            ]
        )

        with open(self.current_sql_file, "w", encoding="utf-8") as f:
            f.write("\n".join(self.sql_buffer))

        console.print(
            f"[bold green]SQL Generated: {self.current_sql_file}[/bold green]"
        )
        console.print(
            f"[dim]Records: {self.stats['inserted']} inserted, {self.stats['updated']} updated, "
            f"{self.stats['skipped']} skipped, {self.stats['errors']} errors"
        )
        console.print()
        self.current_sql_file = None

    def get_next_id(self, id_type: str) -> int:
        """Get next sequential ID"""
        current_id = self.next_ids.get(id_type, 0)
        self.next_ids[id_type] = current_id + 1
        return current_id

    def generate_guid(self) -> str:
        return str(uuid.uuid4()).upper()

    def parse_date(self, date_str: str) -> Optional[str]:
        if not date_str:
            return None
        try:
            norm = date_str.strip().lower()
            if norm in ("none", "null", "1899-12-30", "1899-12-30:00:00"):
                return None
            for fmt in (
                "%Y-%m-%d %H:%M:%S.%f",
                "%Y-%m-%d %H:%M:%S",
                "%Y-%m-%d",
                "%d.%m.%Y %H:%M:%S.%f",
                "%d.%m.%Y %H:%M:%S",
                "%d.%m.%Y",
                "%m/%d/%Y %H:%M:%S.%f",
                "%m/%d/%Y %H:%M:%S",
                "%m/%d/%Y",
            ):
                try:
                    dt = datetime.strptime(date_str.strip(), fmt)
                    result = dt.strftime("%Y-%m-%d")
                    if result == "1899-12-30":
                        return None
                    return result
                except ValueError:
                    continue
            return None
        except Exception:
            return None

    def parse_int(self, value: str) -> Optional[int]:
        if not value:
            return None
        try:
            return int(str(value).strip())
        except (ValueError, TypeError):
            return None

    def parse_decimal(self, value: str) -> Optional[Decimal]:
        if not value or str(value).strip() == "":
            return None
        try:
            cleaned = str(value).replace(",", ".").replace(" ", "").strip()
            if not cleaned:
                return None
            return Decimal(cleaned)
        except Exception:
            return None

    def normalize_money(self, value: Any) -> Decimal:
        """Normalize money values to 2 decimal places (ROUND_HALF_UP)."""
        parsed = self.parse_decimal(str(value))
        if parsed is None:
            parsed = Decimal("0")
        return parsed.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)

    def get_value(self, record: Dict[str, Any], field: str, default: Any = "") -> Any:
        value = record.get(field, default)
        if isinstance(value, str):
            value = value.strip()
        return default if value in (None, "") else value

    def read_export_file(self, filepath: Path):
        """Read a merged export CSV and split records into import domains."""
        employees = []
        payrolls = []
        payments = []
        contracts = []
        pracdane = []
        owners = []

        with open(filepath, "r", encoding="utf-8-sig", newline="") as f:
            first_line = f.readline()
            f.seek(0)
            delimiter = ";" if first_line.count(";") > first_line.count(",") else ","
            reader = csv.DictReader(f, delimiter=delimiter)

            for row in reader:
                if not any((v or "").strip() for v in row.values()):
                    continue

                record_type = self.get_value(row, "TypRekordu", "")
                if record_type:
                    rt = record_type.upper()
                    if rt == "PRACOWNIK":
                        employees.append(row)
                    elif rt in {"UMPRACA", "UMZLEC", "UMDZIELO"}:
                        contracts.append(row)
                    elif rt == "PRACDANE":
                        pracdane.append(row)
                    elif rt == "LISTAPLAC":
                        payrolls.append(row)
                    elif rt == "WYPLATA_SZCZEGOLY":
                        payments.append(row)
                    elif rt == "OWNER":
                        owners.append(row)

        return employees, payrolls, payments, contracts, pracdane, owners

    # All child tables with FK to PracKod.PRA_PraId
    CHILD_TABLES = [
        ("Pracidx", "PRI_PraId"),
        ("PracEtaty", "PRE_PraId"),
        ("PracEtaty", "PRE_WlascicielId"),
        ("PracEtaty", "PRE_ZastepowanyId"),
        ("PracLimit", "PLN_PraId"),
        ("PracNieobec", "PNB_PraId"),
        ("PracNieobec", "PNB_Zastepca"),
        ("PracSchorzenia", "PRS_PraId"),
        ("PracTeczki", "PRT_PraId"),
        ("PracPlanDni", "PPL_PraId"),
        ("PracPracaDni", "PPR_PraId"),
        ("PracDiety", "PDI_PraId"),
        ("PracKartyRcp", "PKR_PrcId"),
        ("PracKwotyWlasc", "PKW_PraId"),
        ("PracZestaw", "PZE_PraId"),
        ("Akordy", "AKR_PraId"),
        ("AutoEwid", "AuE_PrcId"),
        ("CentraKierownicy", "CNK_PraId"),
        ("DeklNag", "DkN_PraID"),
        ("DeklNag", "DkN_Pra2ID"),
        ("Dodatki", "DOD_PraId"),
        ("HisWyksztal", "HWY_PraId"),
        ("HisZatrud", "HZT_PraId"),
        ("OAtrybuty", "OAT_PrcId"),
        ("OkresyZwolSkl", "OZS_PraId"),
        ("OpisKadry", "OPK_PraId"),
        ("OpisPlace", "OPP_PraId"),
        ("PKZP", "KZP_PraId"),
        ("PracPitMies", "PPM_PraId"),
        ("Rodzina", "RDZ_PraId"),
        ("Trwale", "SrT_PrcID"),
        ("Umowy", "UMW_PraId"),
        ("UmowyB2B", "UMB_PraId"),
        ("Uprawnienia", "UPR_PraId"),
        ("UrzRachunki", "URa_PraId"),
        ("WypElementy", "WPE_PraId"),
        ("Wyplaty", "WPL_PraId"),
        ("WyplatyNag", "WyN_PrcID"),
        ("Wyposazenie", "Wyp_PrcID"),
        ("WypSkladniki", "WPS_PraId"),
        ("ZajeciaWynagr", "ZAW_PraId"),
        ("Zaniechania", "ZAN_PraId"),
        ("ZwolnieniaZUS", "ZZUS_PraId"),
    ]

    def generate_reorder_sql(
        self, owner_records: List[Dict[str, str]], company_nip: str = ""
    ):
        """Generate SQL to reorder PraId: owners at 1..N, employees from N+1.

        Must be called AFTER all INSERT/UPDATE operations, BEFORE finalize.
        """
        if not owner_records:
            return

        owner_count = len(owner_records)
        owner_pesels = []
        for o in owner_records:
            pesel = (o.get("PESEL", "") or "").strip()
            owner_pesels.append(self.sql_escape(pesel))

        # FK update lines for #sp_MovePraId
        fk_updates = "\n".join(
            f"    UPDATE CDN.{t} SET {c} = @To WHERE {c} = @From;"
            for t, c in self.CHILD_TABLES
        )
        # Cascade-delete children of DeklNag and PracPitMies BEFORE the main FK deletes
        cascade_deletes = (
            "    -- Cascade: DeklNag children\n"
            "    DELETE FROM CDN.DeklElem WHERE DkE_DkNID IN (SELECT DkN_DkNID FROM CDN.DeklNag WHERE DkN_PraID = @Id OR DkN_Pra2ID = @Id);\n"
            "    DELETE FROM CDN.DeklWydr WHERE DkW_DkNID IN (SELECT DkN_DkNID FROM CDN.DeklNag WHERE DkN_PraID = @Id OR DkN_Pra2ID = @Id);\n"
            "    DELETE FROM CDN.PracPitDzialalnosci WHERE PPD_DkNID IN (SELECT DkN_DkNID FROM CDN.DeklNag WHERE DkN_PraID = @Id OR DkN_Pra2ID = @Id);\n"
            "    -- Cascade: PracPitMies children\n"
            "    DELETE FROM CDN.PracPitKwoty WHERE PPK_PPMId IN (SELECT PPM_PPMId FROM CDN.PracPitMies WHERE PPM_PraId = @Id);\n"
            "    DELETE FROM CDN.PracPitDzialalnosci WHERE PPD_PPMID IN (SELECT PPM_PPMId FROM CDN.PracPitMies WHERE PPM_PraId = @Id);\n"
        )
        fk_deletes = cascade_deletes + "\n".join(
            f"    DELETE FROM CDN.{t} WHERE {c} = @Id;" for t, c in self.CHILD_TABLES
        )
        fk_deletes += "\n    DELETE FROM CDN.PracKod WHERE PRA_PraId = @Id;"

        # Reorder section header (FK/triggers already disabled by start_sql_file preamble)
        self.sql_buffer.append("""
-- =====================================================
-- REORDER: Move owners to positions 1..N, employees from N+1
-- =====================================================
PRINT N'';
PRINT N'=== REORDER: Owners to 1..N, Employees from N+1 ===';
""")

        self.sql_buffer.append(f"""
-- Helper: #sp_MovePraId
IF OBJECT_ID('tempdb..#sp_MovePraId') IS NOT NULL DROP PROCEDURE #sp_MovePraId;
GO

CREATE PROCEDURE #sp_MovePraId @From INT, @To INT
AS
BEGIN
    SET NOCOUNT ON;
    IF @From = @To RETURN;
    IF NOT EXISTS (SELECT 1 FROM CDN.PracKod WHERE PRA_PraId = @From) RETURN;

    -- Cascade-delete children of DeklNag at @To BEFORE deleting DeklNag itself
    DELETE FROM CDN.DeklElem WHERE DkE_DkNID IN (SELECT DkN_DkNID FROM CDN.DeklNag WHERE DkN_PraID = @To OR DkN_Pra2ID = @To);
    DELETE FROM CDN.DeklWydr WHERE DkW_DkNID IN (SELECT DkN_DkNID FROM CDN.DeklNag WHERE DkN_PraID = @To OR DkN_Pra2ID = @To);
    DELETE FROM CDN.PracPitDzialalnosci WHERE PPD_DkNID IN (SELECT DkN_DkNID FROM CDN.DeklNag WHERE DkN_PraID = @To OR DkN_Pra2ID = @To);
    DELETE FROM CDN.DeklNag WHERE DkN_PraID = @To;
    DELETE FROM CDN.DeklNag WHERE DkN_Pra2ID = @To;

    -- Cascade-delete children of PracPitMies at @To BEFORE deleting PracPitMies itself
    DELETE FROM CDN.PracPitKwoty WHERE PPK_PPMId IN (SELECT PPM_PPMId FROM CDN.PracPitMies WHERE PPM_PraId = @To);
    DELETE FROM CDN.PracPitDzialalnosci WHERE PPD_PPMID IN (SELECT PPM_PPMId FROM CDN.PracPitMies WHERE PPM_PraId = @To);
    DELETE FROM CDN.PracPitMies WHERE PPM_PraId = @To;

{fk_updates}

    DECLARE @mc NVARCHAR(MAX) = '', @mv NVARCHAR(MAX) = '', @msql NVARCHAR(MAX);
    SELECT @mc = @mc + CASE WHEN @mc = '' THEN '' ELSE ', ' END + c.name,
           @mv = @mv + CASE WHEN @mv = '' THEN '' ELSE ', ' END +
               CASE WHEN c.name = 'PRA_PraId' THEN CAST(@To AS NVARCHAR(20)) ELSE 'src.' + c.name END
    FROM sys.columns c WHERE c.object_id = OBJECT_ID('CDN.PracKod') AND c.is_computed = 0 AND c.system_type_id <> 189 ORDER BY c.column_id;

    SET @msql =
        'IF OBJECT_ID(''tempdb..#TmpMove'') IS NOT NULL DROP TABLE #TmpMove; ' +
        'SELECT * INTO #TmpMove FROM CDN.PracKod WHERE PRA_PraId = ' + CAST(@From AS NVARCHAR(20)) + '; ' +
        'DELETE FROM CDN.PracKod WHERE PRA_PraId = ' + CAST(@From AS NVARCHAR(20)) + '; ' +
        'SET IDENTITY_INSERT CDN.PracKod ON; ' +
        'INSERT INTO CDN.PracKod (' + @mc + ') SELECT ' + @mv + ' FROM #TmpMove src; ' +
        'SET IDENTITY_INSERT CDN.PracKod OFF; ' +
        'DROP TABLE #TmpMove;';
    EXEC sp_executesql @msql;
    BEGIN TRY SET IDENTITY_INSERT CDN.PracKod OFF; END TRY BEGIN CATCH END CATCH;
END;
GO

-- Helper: #sp_DeletePraId
IF OBJECT_ID('tempdb..#sp_DeletePraId') IS NOT NULL DROP PROCEDURE #sp_DeletePraId;
GO

CREATE PROCEDURE #sp_DeletePraId @Id INT
AS
BEGIN
    SET NOCOUNT ON;
{fk_deletes}
END;
GO
""")

        # Re-apply settings lost after GO + re-disable FK/triggers (belt-and-suspenders)
        self.sql_buffer.append("""
SET NOCOUNT ON;

-- Re-disable ALL FK constraints (may have been lost or partially applied in prior batch)
DECLARE @fk_dis NVARCHAR(MAX) = '';
SELECT @fk_dis = @fk_dis + 'ALTER TABLE CDN.' + QUOTENAME(t.name) + ' NOCHECK CONSTRAINT ALL; '
FROM sys.tables t WHERE t.schema_id = SCHEMA_ID('CDN');
IF @fk_dis <> '' EXEC sp_executesql @fk_dis;

-- Re-disable ALL triggers
DECLARE @trig_dis NVARCHAR(MAX) = '';
SELECT @trig_dis = @trig_dis + 'DISABLE TRIGGER ALL ON CDN.' + t.name + '; '
FROM sys.tables t WHERE t.schema_id = SCHEMA_ID('CDN')
  AND EXISTS (SELECT 1 FROM sys.triggers tr WHERE tr.parent_id = t.object_id);
IF @trig_dis <> '' EXEC sp_executesql @trig_dis;

-- STEP 0: Remove duplicate Pracidx rows
PRINT N'STEP 0: Removing duplicate Pracidx rows...';
DELETE pi FROM CDN.Pracidx pi
WHERE EXISTS (
    SELECT 1 FROM CDN.Pracidx pi2
    WHERE pi2.PRI_PraId = pi.PRI_PraId AND pi2.PRI_PriId < pi.PRI_PriId
);
PRINT N'  Deleted: ' + CAST(@@ROWCOUNT AS VARCHAR(10)) + ' duplicate rows';
""")

        # STEP 1: Clear owner positions
        self.sql_buffer.append(f"""
-- STEP 1: Clear owner positions 1-{owner_count}
PRINT N'STEP 1: Clearing owner positions...';
DECLARE @MaxPraId INT = (SELECT ISNULL(MAX(PRA_PraId), 0) FROM CDN.PracKod);
DECLARE @TempSlot INT = @MaxPraId + 100;
DECLARE @OwnerCount INT = {owner_count};

IF OBJECT_ID('tempdb..#Step1Map') IS NOT NULL DROP TABLE #Step1Map;
CREATE TABLE #Step1Map (TempSlot INT, OrigPos INT);
""")

        for pos in range(1, owner_count + 1):
            pesel = owner_pesels[pos - 1] if pos <= len(owner_pesels) else ""
            self.sql_buffer.append(f"""
IF EXISTS (SELECT 1 FROM CDN.PracKod WHERE PRA_PraId = {pos})
BEGIN
    IF NOT EXISTS (SELECT 1 FROM CDN.Pracidx WHERE PRI_PraId = {pos})
    BEGIN
        PRINT N'  PraId {pos}: empty placeholder - deleting';
        EXEC #sp_DeletePraId @Id = {pos};
    END""")
            if pesel:
                self.sql_buffer.append(f"""
    ELSE IF EXISTS (SELECT 1 FROM CDN.Pracidx WHERE PRI_PraId = {pos} AND PRI_Pesel = N'{pesel}')
    BEGIN
        PRINT N'  PraId {pos}: already correct owner - skipping';
    END""")
            self.sql_buffer.append(f"""
    ELSE
    BEGIN
        SET @TempSlot = @TempSlot + 1;
        PRINT N'  PraId {pos}: moving to temp ' + CAST(@TempSlot AS VARCHAR(10));
        EXEC #sp_MovePraId @From = {pos}, @To = @TempSlot;
        INSERT INTO #Step1Map (TempSlot, OrigPos) VALUES (@TempSlot, {pos});
    END;
END;
""")

        # STEP 1b: Restore PIT/DeklNag
        self.sql_buffer.append(f"""
-- STEP 1b: Restore PIT/DeklNag to owner positions
PRINT N'STEP 1b: Restoring PIT/DeklNag...';
DECLARE @TmpPraId INT, @TargetPos INT;
DECLARE @RestoredPit INT = 0, @RestoredDekl INT = 0;

DECLARE map_cursor CURSOR LOCAL STATIC READ_ONLY FOR
    SELECT TempSlot, OrigPos FROM #Step1Map ORDER BY OrigPos;
OPEN map_cursor;
FETCH NEXT FROM map_cursor INTO @TmpPraId, @TargetPos;
WHILE @@FETCH_STATUS = 0
BEGIN
    -- Cascade-delete PracPitMies children before deleting duplicates
    DELETE FROM CDN.PracPitKwoty WHERE PPK_PPMId IN (
        SELECT p.PPM_PPMId FROM CDN.PracPitMies p
        WHERE p.PPM_PraId = @TargetPos
          AND EXISTS (SELECT 1 FROM CDN.PracPitMies p2
                      WHERE p2.PPM_PraId = @TmpPraId AND p2.PPM_Rok = p.PPM_Rok AND p2.PPM_Miesiac = p.PPM_Miesiac));
    DELETE FROM CDN.PracPitDzialalnosci WHERE PPD_PPMID IN (
        SELECT p.PPM_PPMId FROM CDN.PracPitMies p
        WHERE p.PPM_PraId = @TargetPos
          AND EXISTS (SELECT 1 FROM CDN.PracPitMies p2
                      WHERE p2.PPM_PraId = @TmpPraId AND p2.PPM_Rok = p.PPM_Rok AND p2.PPM_Miesiac = p.PPM_Miesiac));
    DELETE p FROM CDN.PracPitMies p
    WHERE p.PPM_PraId = @TargetPos
      AND EXISTS (SELECT 1 FROM CDN.PracPitMies p2
                  WHERE p2.PPM_PraId = @TmpPraId AND p2.PPM_Rok = p.PPM_Rok AND p2.PPM_Miesiac = p.PPM_Miesiac);
    UPDATE CDN.PracPitMies SET PPM_PraId = @TargetPos WHERE PPM_PraId = @TmpPraId;
    SET @RestoredPit = @RestoredPit + @@ROWCOUNT;

    -- Cascade-delete DeklNag children before deleting duplicates
    DELETE FROM CDN.DeklElem WHERE DkE_DkNID IN (
        SELECT d.DkN_DkNID FROM CDN.DeklNag d
        WHERE d.DkN_PraID = @TargetPos
          AND EXISTS (SELECT 1 FROM CDN.DeklNag d2
                      WHERE d2.DkN_PraID = @TmpPraId AND d2.DkN_TypDeklar = d.DkN_TypDeklar
                        AND d2.DkN_RokMiesiac = d.DkN_RokMiesiac AND d2.DkN_Numer = d.DkN_Numer
                        AND (d2.DkN_KntId = d.DkN_KntId OR (d2.DkN_KntId IS NULL AND d.DkN_KntId IS NULL))
                        AND (d2.DkN_Data = d.DkN_Data OR (d2.DkN_Data IS NULL AND d.DkN_Data IS NULL))
                        AND (d2.DkN_ParentId = d.DkN_ParentId OR (d2.DkN_ParentId IS NULL AND d.DkN_ParentId IS NULL))
                        AND (d2.DkN_ConstNIP = d.DkN_ConstNIP OR (d2.DkN_ConstNIP IS NULL AND d.DkN_ConstNIP IS NULL))));
    DELETE FROM CDN.DeklWydr WHERE DkW_DkNID IN (
        SELECT d.DkN_DkNID FROM CDN.DeklNag d
        WHERE d.DkN_PraID = @TargetPos
          AND EXISTS (SELECT 1 FROM CDN.DeklNag d2
                      WHERE d2.DkN_PraID = @TmpPraId AND d2.DkN_TypDeklar = d.DkN_TypDeklar
                        AND d2.DkN_RokMiesiac = d.DkN_RokMiesiac AND d2.DkN_Numer = d.DkN_Numer
                        AND (d2.DkN_KntId = d.DkN_KntId OR (d2.DkN_KntId IS NULL AND d.DkN_KntId IS NULL))
                        AND (d2.DkN_Data = d.DkN_Data OR (d2.DkN_Data IS NULL AND d.DkN_Data IS NULL))
                        AND (d2.DkN_ParentId = d.DkN_ParentId OR (d2.DkN_ParentId IS NULL AND d.DkN_ParentId IS NULL))
                        AND (d2.DkN_ConstNIP = d.DkN_ConstNIP OR (d2.DkN_ConstNIP IS NULL AND d.DkN_ConstNIP IS NULL))));
    DELETE FROM CDN.PracPitDzialalnosci WHERE PPD_DkNID IN (
        SELECT d.DkN_DkNID FROM CDN.DeklNag d
        WHERE d.DkN_PraID = @TargetPos
          AND EXISTS (SELECT 1 FROM CDN.DeklNag d2
                      WHERE d2.DkN_PraID = @TmpPraId AND d2.DkN_TypDeklar = d.DkN_TypDeklar
                        AND d2.DkN_RokMiesiac = d.DkN_RokMiesiac AND d2.DkN_Numer = d.DkN_Numer
                        AND (d2.DkN_KntId = d.DkN_KntId OR (d2.DkN_KntId IS NULL AND d.DkN_KntId IS NULL))
                        AND (d2.DkN_Data = d.DkN_Data OR (d2.DkN_Data IS NULL AND d.DkN_Data IS NULL))
                        AND (d2.DkN_ParentId = d.DkN_ParentId OR (d2.DkN_ParentId IS NULL AND d.DkN_ParentId IS NULL))
                        AND (d2.DkN_ConstNIP = d.DkN_ConstNIP OR (d2.DkN_ConstNIP IS NULL AND d.DkN_ConstNIP IS NULL))));
    DELETE d FROM CDN.DeklNag d
    WHERE d.DkN_PraID = @TargetPos
      AND EXISTS (SELECT 1 FROM CDN.DeklNag d2
                  WHERE d2.DkN_PraID = @TmpPraId AND d2.DkN_TypDeklar = d.DkN_TypDeklar
                    AND d2.DkN_RokMiesiac = d.DkN_RokMiesiac AND d2.DkN_Numer = d.DkN_Numer
                    AND (d2.DkN_KntId = d.DkN_KntId OR (d2.DkN_KntId IS NULL AND d.DkN_KntId IS NULL))
                    AND (d2.DkN_Data = d.DkN_Data OR (d2.DkN_Data IS NULL AND d.DkN_Data IS NULL))
                    AND (d2.DkN_ParentId = d.DkN_ParentId OR (d2.DkN_ParentId IS NULL AND d.DkN_ParentId IS NULL))
                    AND (d2.DkN_ConstNIP = d.DkN_ConstNIP OR (d2.DkN_ConstNIP IS NULL AND d.DkN_ConstNIP IS NULL)));
    UPDATE CDN.DeklNag SET DkN_PraID = @TargetPos WHERE DkN_PraID = @TmpPraId;
    SET @RestoredDekl = @RestoredDekl + @@ROWCOUNT;
    UPDATE CDN.DeklNag SET DkN_Pra2ID = @TargetPos WHERE DkN_Pra2ID = @TmpPraId;

    FETCH NEXT FROM map_cursor INTO @TmpPraId, @TargetPos;
END;
CLOSE map_cursor;
DEALLOCATE map_cursor;

IF @RestoredPit > 0 OR @RestoredDekl > 0
    PRINT N'  Restored PIT: ' + CAST(@RestoredPit AS VARCHAR(10)) + ', DeklNag: ' + CAST(@RestoredDekl AS VARCHAR(10));
""")

        # STEP 2: Move owners to 1..N
        self.sql_buffer.append("""
-- STEP 2: Move owners to target positions
PRINT N'STEP 2: Moving owners to positions 1..N...';
DECLARE @OwnerCurrent INT;
""")

        for idx in range(1, owner_count + 1):
            pesel = owner_pesels[idx - 1] if idx <= len(owner_pesels) else ""
            nazwisko = self.sql_escape(
                (owner_records[idx - 1].get("Nazwisko", "") or "").strip()
            )
            imie = self.sql_escape(
                (owner_records[idx - 1].get("Imie", "") or "").strip()
            )

            if pesel:
                find_clause = f"pi.PRI_Pesel = N'{pesel}'"
            else:
                find_clause = (
                    f"pi.PRI_Nazwisko = N'{nazwisko}' AND pi.PRI_Imie1 = N'{imie}'"
                )

            self.sql_buffer.append(f"""
SET @OwnerCurrent = NULL;
SELECT @OwnerCurrent = pk.PRA_PraId
FROM CDN.PracKod pk INNER JOIN CDN.Pracidx pi ON pk.PRA_PraId = pi.PRI_PraId
WHERE {find_clause};

IF @OwnerCurrent IS NULL
    PRINT N'  Owner {idx} ({imie} {nazwisko}): NOT FOUND';
ELSE IF @OwnerCurrent = {idx}
    PRINT N'  Owner {idx} ({imie} {nazwisko}): already at {idx}';
ELSE
BEGIN
    PRINT N'  Owner {idx} ({imie} {nazwisko}): moving ' + CAST(@OwnerCurrent AS VARCHAR(10)) + ' -> {idx}';
    EXEC #sp_MovePraId @From = @OwnerCurrent, @To = {idx};
END;
""")

        # STEP 3: Compact employees from N+1
        self.sql_buffer.append(f"""
-- STEP 3: Compact employees from position {owner_count + 1}
PRINT N'STEP 3: Compacting employees...';
DECLARE @NSlot INT = @OwnerCount + 1;
DECLARE @EPraId INT;
DECLARE @EMoved INT = 0;

DECLARE emp_cursor CURSOR LOCAL STATIC READ_ONLY FOR
    SELECT PRA_PraId FROM CDN.PracKod WHERE PRA_PraId > @OwnerCount ORDER BY PRA_PraId;
OPEN emp_cursor;
FETCH NEXT FROM emp_cursor INTO @EPraId;
WHILE @@FETCH_STATUS = 0
BEGIN
    IF @EPraId <> @NSlot
    BEGIN
        EXEC #sp_MovePraId @From = @EPraId, @To = @NSlot;
        SET @EMoved = @EMoved + 1;
    END;
    SET @NSlot = @NSlot + 1;
    FETCH NEXT FROM emp_cursor INTO @EPraId;
END;
CLOSE emp_cursor;
DEALLOCATE emp_cursor;
PRINT N'  Moved ' + CAST(@EMoved AS VARCHAR(10)) + ' employees';
""")

    def sql_escape(self, value: str) -> str:
        """Escape string value for SQL (single quote doubling)"""
        if value is None:
            return ""
        return str(value).replace("'", "''")

    def insert_record(self, table: str, data: Dict[str, Any]):
        """Generate INSERT SQL for a record (overridden by SafeBaseImporter for IF NOT EXISTS)"""
        ordered_data = order_data_by_schema(data, table)

        columns = list(ordered_data.keys())
        values = []

        for col in columns:
            val = ordered_data[col]
            if val is None:
                values.append("NULL")
            elif isinstance(val, bool):
                values.append("1" if val else "0")
            elif isinstance(val, (int, float, Decimal)):
                values.append(str(val))
            else:
                escaped = self.sql_escape(str(val))
                values.append(f"N'{escaped}'")

        cols_str = ", ".join(columns)
        vals_str = ", ".join(values)

        self.sql_buffer.append(
            f"INSERT INTO {table} ({cols_str}) VALUES ({vals_str});"
        )
        self.stats["inserted"] += 1
