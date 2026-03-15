"""
Main orchestrator - MERGE mode import
Generates SQL that safely merges into existing databases:
- INSERT where records are missing (IF NOT EXISTS)
- UPDATE only key flags on existing records
- Never DELETE existing data
- REORDER: owners at PraId 1..N, employees from N+1

Strategy:
  - Reuses importers (OwnersImporter, EmployeeImporter, etc.) unchanged
  - Swaps their insert_record() for SafeBaseImporter.insert_record() via MRO
  - BaseImporter provides header/footer/reorder logic

One CSV file = One SQL file with IF NOT EXISTS INSERT statements + reorder
"""

import sys
import traceback
from pathlib import Path
from typing import List, Dict

from base_importer import BaseImporter, console, CONFIG
from safe_base_importer import SafeBaseImporter

# Importers
from employees.import_owners import OwnersImporter
from employees.import_employees import EmployeeImporter
from payroll.import_payroll_lists import PayrollListsImporter
from payroll.import_wyplaty import PaymentsImporter

# Importers (safe merge)
from reference.import_stanowisko import StanowiskoImporter
from contract.import_suspensions import SuspensionImporter

from utils import create_owner_record, extract_owner_from_name

# Client-specific NIP-to-database mappings - configure in .env or config.py
# Example: EXTRA_OWNERS = {"1234567890": [{"Imie": "Jan", "Nazwisko": "Kowalski", "PESEL": ""}]}
EXTRA_OWNERS: Dict[str, list] = {}


def make_safe(ImporterClass):
    """
    Create a safe variant of any importer class.

    Uses Python MRO (Method Resolution Order) diamond inheritance:
        SafeXxx → ImporterClass → SafeBaseImporter → BaseImporter

    When safe_instance.insert_record() is called:
    1. ImporterClass has no insert_record → MRO continues
    2. SafeBaseImporter HAS insert_record (IF NOT EXISTS version) → used

    This means all CSV data is preserved (same as V1), but existing records
    in the database are not overwritten.
    """
    return type(f"Safe{ImporterClass.__name__}", (ImporterClass, SafeBaseImporter), {})


# Create safe versions of all V1 importers
SafeOwnersImporter = make_safe(OwnersImporter)
SafeEmployeeImporter = make_safe(EmployeeImporter)
SafePayrollListsImporter = make_safe(PayrollListsImporter)
SafePaymentsImporter = make_safe(PaymentsImporter)


def find_export_files(directory: Path, pattern: str = "*.csv") -> List[Path]:
    """Find all export CSV files in directory"""
    files = list(directory.glob(pattern))
    files = [
        f for f in files if "dumped_data" not in str(f) and not f.name.startswith("_")
    ]
    return sorted(files)


def process_export_file(filepath: Path):
    """Process a single company export file and generate MERGE SQL"""
    filename_stem = filepath.stem
    if filename_stem.endswith("_complete"):
        filename_stem = filename_stem[:-9]

    parts = filename_stem.rsplit("_", 1)
    if len(parts) == 2:
        company_name = parts[0]
        company_nip = parts[1].replace("-", "")
    else:
        company_name = filename_stem
        company_nip = ""

    console.rule(f"[bold blue]Processing (MERGE): {filepath.name}[/bold blue]")
    console.print(f"[cyan]Company: {company_name}[/cyan]\n")

    # BaseImporter provides header (no DELETE, IF NOT EXISTS reference data,
    # @base* aliases for importers, @ubz* vars) and REORDER + footer.
    base = BaseImporter(CONFIG)
    base.start_sql_file(company_name)

    employees, payrolls, payments, contracts, pracdane, owners = base.read_export_file(
        filepath
    )

    # Auto-generate owner from company name if none found
    if not owners:
        owner_record = create_owner_record(company_name, company_nip)
        if owner_record:
            owners = [owner_record]
            owner_name = extract_owner_from_name(company_name)
            if owner_name:
                console.print(
                    f"[yellow]Auto-generated owner from company name: {owner_name[0]} {owner_name[1]}[/yellow]"
                )

    # Inject any extra owners configured for this NIP
    if company_nip in EXTRA_OWNERS:
        for extra in EXTRA_OWNERS[company_nip]:
            extra_rec = {
                "TypRekordu": "OWNER",
                "OwnerID": str(len(owners) + 1),
                **extra,
            }
            owners.append(extra_rec)
            console.print(
                f"[yellow]Injected extra owner: {extra.get('Imie')} {extra.get('Nazwisko')}[/yellow]"
            )

    if not employees and not payrolls and not owners:
        console.print(f"[yellow]No records found in {filepath.name}[/yellow]")
        base.finalize_sql_file()
        return

    console.print(f"[cyan]Found {len(employees)} employee records[/cyan]")
    console.print(f"[cyan]Found {len(payrolls)} payroll records[/cyan]")
    console.print(f"[cyan]Found {len(payments)} payment records[/cyan]")
    console.print(f"[cyan]Found {len(owners)} owner records[/cyan]\n")

    stanowisko_map = {}
    dkm_id_to_name = {}
    stan_imp = StanowiskoImporter(CONFIG)
    stan_imp.sql_buffer = base.sql_buffer
    stan_imp.next_ids = base.next_ids
    stan_imp.stats = base.stats

    stanowisko_map, dkm_id_to_name = stan_imp.generate_sql(filepath)

    base.sql_buffer = stan_imp.sql_buffer
    base.next_ids = stan_imp.next_ids
    base.stats = stan_imp.stats

    # ── OWNERS ─────────────────────────────────────────────────────
    if owners:
        imp = SafeOwnersImporter(CONFIG)
        imp.sql_buffer = base.sql_buffer
        imp.next_ids = base.next_ids
        imp.pra_id_cache = base.pra_id_cache
        imp.stats = base.stats
        imp._declared_vars = base._declared_vars
        imp._pra_identity = base._pra_identity
        imp._lpl_identity = base._lpl_identity
        imp._wpl_identity = base._wpl_identity

        imp.generate_sql(owners)

        base.sql_buffer = imp.sql_buffer
        base.next_ids = imp.next_ids
        base.pra_id_cache = imp.pra_id_cache
        base.stats = imp.stats
        base._declared_vars = imp._declared_vars
        base._pra_identity = imp._pra_identity
        base._lpl_identity = imp._lpl_identity
        base._wpl_identity = imp._wpl_identity

    # ── EMPLOYEES ──────────────────────────────────────────────────
    if employees:
        imp = SafeEmployeeImporter(CONFIG)
        imp.sql_buffer = base.sql_buffer
        imp.next_ids = base.next_ids
        imp.pra_id_cache = base.pra_id_cache
        imp.lpl_id_cache = base.lpl_id_cache
        imp.stats = base.stats
        imp._declared_vars = base._declared_vars
        imp._pra_identity = base._pra_identity
        imp._lpl_identity = base._lpl_identity
        imp._wpl_identity = base._wpl_identity
        if stanowisko_map:
            imp.set_stanowisko_mappings(stanowisko_map, dkm_id_to_name)

        imp.generate_sql(
            employees, contracts, pracdane_records=pracdane, payments=payments
        )

        base.sql_buffer = imp.sql_buffer
        base.next_ids = imp.next_ids
        base.pra_id_cache = imp.pra_id_cache
        base.lpl_id_cache = imp.lpl_id_cache
        base.stats = imp.stats
        base._declared_vars = imp._declared_vars
        base._pra_identity = imp._pra_identity
        base._lpl_identity = imp._lpl_identity
        base._wpl_identity = imp._wpl_identity

    # ── PAYROLL LISTS ──────────────────────────────────────────────
    if payrolls:
        imp = SafePayrollListsImporter(CONFIG)
        imp.sql_buffer = base.sql_buffer
        imp.next_ids = base.next_ids
        imp.pra_id_cache = base.pra_id_cache
        imp.lpl_id_cache = base.lpl_id_cache
        imp.stats = base.stats
        imp._declared_vars = base._declared_vars
        imp._pra_identity = base._pra_identity
        imp._lpl_identity = base._lpl_identity
        imp._wpl_identity = base._wpl_identity

        imp.generate_sql(payrolls)

        base.sql_buffer = imp.sql_buffer
        base.next_ids = imp.next_ids
        base.pra_id_cache = imp.pra_id_cache
        base.lpl_id_cache = imp.lpl_id_cache
        base.stats = imp.stats
        base._declared_vars = imp._declared_vars
        base._pra_identity = imp._pra_identity
        base._lpl_identity = imp._lpl_identity
        base._wpl_identity = imp._wpl_identity

    # ── PAYMENTS ───────────────────────────────────────────────────
    if payments:
        imp = SafePaymentsImporter(CONFIG)
        imp.sql_buffer = base.sql_buffer
        imp.next_ids = base.next_ids
        imp.pra_id_cache = base.pra_id_cache
        imp.lpl_id_cache = base.lpl_id_cache
        imp.stats = base.stats
        imp._declared_vars = base._declared_vars
        imp._pra_identity = base._pra_identity
        imp._lpl_identity = base._lpl_identity
        imp._wpl_identity = base._wpl_identity

        imp.generate_sql(payments)

        base.sql_buffer = imp.sql_buffer
        base.next_ids = imp.next_ids
        base.stats = imp.stats
        base._declared_vars = imp._declared_vars
        base._pra_identity = imp._pra_identity
        base._lpl_identity = imp._lpl_identity
        base._wpl_identity = imp._wpl_identity

    # ── SUSPENSIONS ────────────────────────────────────────────────
    if employees:
        all_records = employees + payrolls + payments
        susp_imp = SuspensionImporter(CONFIG)
        susp_imp.sql_buffer = base.sql_buffer
        susp_imp.next_ids = base.next_ids
        susp_imp.pra_id_cache = base.pra_id_cache
        susp_imp.lpl_id_cache = base.lpl_id_cache
        susp_imp.stats = base.stats
        susp_imp._declared_vars = base._declared_vars
        susp_imp._pra_identity = base._pra_identity
        susp_imp._lpl_identity = base._lpl_identity
        susp_imp._wpl_identity = base._wpl_identity

        susp_imp.generate_sql(all_records)

        base.sql_buffer = susp_imp.sql_buffer
        base.next_ids = susp_imp.next_ids
        base.stats = susp_imp.stats
        base._declared_vars = susp_imp._declared_vars
        base._pra_identity = susp_imp._pra_identity
        base._lpl_identity = susp_imp._lpl_identity
        base._wpl_identity = susp_imp._wpl_identity

    # ── PAYMENT TYPE 338 (laundry allowance) ──────────────────────
    base.sql_buffer.extend(
        [
            "",
            "-- Ensure TypWyplata 338 exists (EKWIWALENT ZA PRANIE ODZIEŻY ROBOCZEJ)",
            "IF NOT EXISTS (SELECT 1 FROM CDN.TypWyplata WHERE TWP_TwpId = 338)",
            "BEGIN",
            "    SET IDENTITY_INSERT CDN.TypWyplata ON;",
            "    INSERT INTO CDN.TypWyplata (TWP_TwpId, TWP_PdpId, TWP_PdzId, TWP_ParentId, TWP_Nazwa, TWP_Nazwa2, TWP_NazwaPelna, TWP_Skrot, TWP_Skrot2,",
            "        TWP_RodzajZrodla, TWP_ZalPodat, TWP_ImPrzelZalPodat, TWP_Koszty, TWP_KodRNA,",
            "        TWP_SklZUS, TWP_SklZdrow, TWP_NiePomniejszZdrow, TWP_Korygowana, TWP_WchodziDoWyplaty,",
            "        TWP_UwzglMin, TWP_UwzglNadgodz, TWP_OkresWyplaty, TWP_WplywaZalPodat,",
            "        TWP_WliczUrlop, TWP_WliczChor, TWP_WliczEkwiwal, TWP_StOkrWartosc, TWP_StOkrTyp,",
            "        TWP_ZaOkrZwolLek, TWP_AlgAlgorytm, TWP_AlgPotracenie, TWP_AlgZaokraglenie, TWP_AlgPotrNieobec,",
            "        TWP_AlgOdchylki, TWP_AlgProcWynagr, TWP_AlgStaz, TWP_AlgStOkrTyp, TWP_AlgStOkrWartosc,",
            "        TWP_AlgWspolcz, TWP_AlgLiczbaDni, TWP_AlgLiczbaGodz, TWP_AlgBrutto, TWP_AlgUrlop,",
            "        TWP_AlgAutomat, TWP_AlgProcent, TWP_AlgKwota, TWP_AlgUzyjKwota, TWP_AlgStdWspolcz,",
            "        TWP_AlgIlosc, TWP_AlgIloscMies, TWP_AlgStdIloscMies, TWP_KosztyProc,",
            "        TWP_Zmienna1, TWP_Zmienna2, TWP_AktPoWyp1, TWP_AktPoWyp2,",
            "        TWP_PriorytetZUS, TWP_PriorytetFIS, TWP_PriorytetKoszty, TWP_RodzajFIS, TWP_Kategoria,",
            "        TWP_Podstawowe, TWP_Standardowy, TWP_Zasadnicze, TWP_RodzajPotracenia, TWP_Wycofany,",
            "        TWP_AlgSposobZaokr, TWP_Priorytet, TWP_AlgStOkrPlusTyp, TWP_AlgStOkrPlusWartosc, TWP_AlgStazSposob,",
            "        TWP_Ulga, TWP_WzrId, TWP_AlgWzorzec, TWP_AlgRodzaj12, TWP_AlgSposobPomn,",
            "        TWP_Nieaktywny, TWP_AlgPodstDzielGodz, TWP_AlgGodziny, TWP_WliczPFRON, TWP_KosztFirma,",
            "        TWP_OpisAnalitCzasPracy, TWP_Kopia, TWP_PozycjaRP7, TWP_Wskaznik, TWP_Umowa,",
            "        TWP_WliczanyDoGUS, TWP_ZalPodProc, TWP_PKZP, TWP_SwiadczFS, TWP_TypWaluty,",
            "        TWP_NieZapisujZerowego, TWP_AlgIloscMiesWszystkie, TWP_AlgGodzinyDni, TWP_ZajecieWynagr,",
            "        TWP_DoliczNaKoncu, TWP_AlgKnfWspolcz, TWP_WliczChorPodwojnie, TWP_NieZapisujZerowegoPKZP,",
            "        TWP_WykazZUSRPA, TWP_ImportAppId, TWP_ImportRowId, TWP_TS_Export,",
            "        TWP_OpeZalId, TWP_StaZalId, TWP_TS_Zal,",
            "        TWP_OpeModId, TWP_StaModId, TWP_TS_Mod)",
            "    VALUES (338, 1, 1, NULL, N'Ekwiwalent za pranie odzie\u017cy roboczej', N'Ekwiwalent za pranie', N'Ekwiwalent za pranie odzie\u017cy roboczej', N'EKWPR', N'EkwPr',",
            "        1, 1, 0, 0, NULL,",
            "        0, 0, 0, 0, 1,",
            "        0, 0, 1, 1,",
            "        0, 0, 0, 0, 0,",
            "        0, 3, 0, 2, 0,",
            "        0, 0, 0, 0, 0,",
            "        1, 0, 0, 0, 0,",
            "        0, 0, 0, 0, 0,",
            "        0, 0, 0, 0,",
            "        NULL, NULL, 0, 0,",
            "        50, 50, 50, 1, NULL,",
            "        0, 0, 0, 0, 0,",
            "        2, 50, 0, 0, 0,",
            "        NULL, NULL, NULL, NULL, 1,",
            "        0, 0, 0, 0, 0,",
            "        NULL, 0, NULL, NULL, 1,",
            "        0, 0, 0, 0, 0,",
            "        0, NULL, NEWID(), NULL,",
            "        NULL, NULL, GETDATE(),",
            "        NULL, NULL, GETDATE());",
            "    SET IDENTITY_INSERT CDN.TypWyplata OFF;",
            "    PRINT N'Inserted TypWyplata 338 (Ekwiwalent za pranie)';",
            "END;",
        ]
    )

    # ── REORDER ────────────────────────────────────────────────────
    base.generate_reorder_sql(owners, company_nip)

    # ── FINALIZE ───────────────────────────────────────────────────
    base.finalize_sql_file()


def main():
    """Main entry point - process all CSV exports in r2p/exports/"""
    input_dir = Path("r2p/exports")

    if not input_dir.exists():
        console.print(f"[red]Input directory not found: {input_dir}[/red]")
        console.print("[yellow]Create r2p/exports/ and place CSV export files there.[/yellow]")
        sys.exit(1)

    export_files = find_export_files(input_dir)

    if not export_files:
        console.print(f"[yellow]No CSV files found in {input_dir}[/yellow]")
        sys.exit(0)

    console.print(f"[bold]Found {len(export_files)} export files[/bold]\n")

    total_processed = 0
    for filepath in export_files:
        try:
            process_export_file(filepath)
            total_processed += 1
        except Exception as e:
            console.print(f"[red]Error processing {filepath.name}: {e}[/red]")
            traceback.print_exc()

    console.print(f"\n[bold green]Done. Processed {total_processed}/{len(export_files)} files.[/bold green]")
    console.print(f"[dim]SQL files written to: {CONFIG['OUTPUT_DIR']}[/dim]")


if __name__ == "__main__":
    main()
