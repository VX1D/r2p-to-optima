"""
Import bank accounts from R2Platnik CSV to CDN.SchematPlatnosci table.
Maps NrRachunku1/NrRachunku2 from CSV to employee payment schemas.

Bank accounts are in separate rows with TypRekordu='RACHUNKI'.
We need to link them to PRACOWNIK rows via PracownikID to get PESEL.
"""

import csv
import os
import re
import uuid
from pathlib import Path
from datetime import datetime

SCRIPT_DIR = Path(__file__).parent
INPUT_DIR = SCRIPT_DIR / 'input'
SQL_OUTPUT_DIR = SCRIPT_DIR / 'sql_output'

def clean_bank_account(account):
    """Remove spaces and validate bank account number."""
    if not account:
        return None
    clean = account.replace(' ', '').replace('-', '')
    if len(clean) == 26 and clean.isdigit():
        return clean
    if len(clean) >= 20 and clean.isdigit():
        return clean
    return None

def is_iban(account):
    """Check if account is in IBAN format (starts with PL for Poland IBAN, or 26-digit NRB)."""
    if not account:
        return 0
    clean = account.replace(' ', '').replace('-', '')
    # Polish IBAN starts with PL, followed by 2 check digits, then 24 digits (total 28 chars)
    # OR it's the old NRB format (26 digits)
    if clean.startswith('PL') and len(clean) == 28 and clean[2:].isdigit():
        return 1  # IBAN format
    if len(clean) == 26 and clean.isdigit():
        return 0  # NRB format (not IBAN)
    return 0  # Unknown format — treat as non-IBAN

def escape_sql(value):
    """Escape single quotes for SQL."""
    if value is None:
        return 'NULL'
    return str(value).replace("'", "''")

def parse_csv_file(filepath):
    """Parse CSV file and extract bank account data per employee.
    
    Strategy:
    1. First pass: collect all PRACOWNIK rows to get PracownikID -> PESEL mapping
    2. Second pass: collect RACHUNKI rows with bank accounts
    3. Link them via PracownikID
    """
    
    employees_by_id = {}
    bank_accounts = []
    
    with open(filepath, 'r', encoding='utf-8-sig', errors='ignore') as fp:
        reader = csv.reader(fp, delimiter=';')
        header_row = next(reader, None)
        
        if header_row and len(header_row) == 1:
            header = header_row[0].split(',')
        else:
            header = header_row
        
        idx_map = {}
        for i, col in enumerate(header):
            col_clean = col.strip()
            if col_clean in ['PracownikID', 'NrRachunku1', 'NrRachunku2', 'PESEL', 'Nazwisko', 'Imie', 'TypRekordu']:
                idx_map[col_clean] = i
        
        if 'NrRachunku1' not in idx_map:
            print(f"  Warning: NrRachunku1 column not found in {filepath.name}")
            return {}
        
        if 'TypRekordu' not in idx_map:
            print(f"  Warning: TypRekordu column not found in {filepath.name}")
            return {}
        
        for row in reader:
            if row and len(row) == 1:
                cols = row[0].split(',')
            else:
                cols = row
            
            if len(cols) <= max(idx_map.values()):
                continue
            
            typ_rekordu = cols[idx_map.get('TypRekordu', 0)].strip() if 'TypRekordu' in idx_map else ''
            prac_id = cols[idx_map.get('PracownikID', 0)].strip() if 'PracownikID' in idx_map else ''
            
            if typ_rekordu == 'PRACOWNIK':
                pesel = cols[idx_map.get('PESEL', 0)].strip() if 'PESEL' in idx_map else ''
                nazwisko = cols[idx_map.get('Nazwisko', 0)].strip() if 'Nazwisko' in idx_map else ''
                imie = cols[idx_map.get('Imie', 0)].strip() if 'Imie' in idx_map else ''
                
                if prac_id and pesel and len(pesel) >= 11:
                    employees_by_id[prac_id] = {
                        'pesel': pesel[:11],
                        'nazwisko': nazwisko,
                        'imie': imie
                    }
            
            elif typ_rekordu == 'RACHUNKI':
                nr_rach1 = cols[idx_map.get('NrRachunku1', 0)].strip() if 'NrRachunku1' in idx_map else ''
                nr_rach2 = cols[idx_map.get('NrRachunku2', 0)].strip() if 'NrRachunku2' in idx_map else ''
                nazwisko = cols[idx_map.get('Nazwisko', 0)].strip() if 'Nazwisko' in idx_map else ''
                imie = cols[idx_map.get('Imie', 0)].strip() if 'Imie' in idx_map else ''
                
                account1 = clean_bank_account(nr_rach1)
                account2 = clean_bank_account(nr_rach2)
                
                if prac_id and (account1 or account2):
                    bank_accounts.append({
                        'prac_id': prac_id,
                        'nazwisko': nazwisko,
                        'imie': imie,
                        'account1': account1,
                        'account2': account2
                    })
    
    employees_accounts = {}
    
    for acc in bank_accounts:
        prac_id = acc['prac_id']
        
        if prac_id in employees_by_id:
            emp = employees_by_id[prac_id]
            pesel = emp['pesel']
        else:
            continue
        
        if pesel not in employees_accounts:
            employees_accounts[pesel] = {
                'pesel': pesel,
                'nazwisko': acc['nazwisko'] or emp.get('nazwisko', ''),
                'imie': acc['imie'] or emp.get('imie', ''),
                'prac_id_r2p': prac_id,
                'account1': acc['account1'],
                'account2': acc['account2']
            }
        else:
            if acc['account1'] and not employees_accounts[pesel]['account1']:
                employees_accounts[pesel]['account1'] = acc['account1']
            if acc['account2'] and not employees_accounts[pesel]['account2']:
                employees_accounts[pesel]['account2'] = acc['account2']
    
    return employees_accounts

def generate_sql_for_company(company_name, employees_accounts):
    """Generate SQL INSERT statements for SchematPlatnosci."""
    if not employees_accounts:
        return None
    
    sql_lines = []
    sql_lines.append(f"-- Bank accounts import for {company_name}")
    sql_lines.append(f"-- Generated: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    sql_lines.append(f"-- Source: R2Platnik CSV export")
    sql_lines.append("")
    sql_lines.append("SET NOCOUNT ON;")
    sql_lines.append("")
    
    sql_lines.append("DECLARE @NextId INT;")
    sql_lines.append("SELECT @NextId = ISNULL(MAX(SPL_SplId), 0) + 1 FROM CDN.SchematPlatnosci;")
    sql_lines.append("")
    sql_lines.append("-- SPL_PodmiotTyp = 3 (employee), SPL_FplId = 3 (bank transfer)")
    sql_lines.append("")
    
    count = 0
    for pesel, data in employees_accounts.items():
        account = data['account1'] or data['account2']
        if not account:
            continue

        iban_flag = is_iban(account)
        import_row_id = str(uuid.uuid4()).upper()

        sql_lines.append(f"-- Employee: {data['nazwisko']} {data['imie']}")
        pesel_escaped = escape_sql(pesel)
        account_escaped = escape_sql(account)
        sql_lines.append(f"""
IF NOT EXISTS (
    SELECT 1 FROM CDN.SchematPlatnosci sp
    INNER JOIN CDN.Pracidx p ON sp.SPL_PodmiotID = p.PRI_PraId
    WHERE sp.SPL_PodmiotTyp = 3 AND p.PRI_Pesel = '{pesel_escaped}' AND sp.SPL_RachunekNr = '{account_escaped}'
)
BEGIN
    DECLARE @PraId_{count} INT;
    SELECT @PraId_{count} = PRI_PraId FROM CDN.Pracidx WHERE PRI_Pesel = '{pesel_escaped}' AND PRI_Typ = 1;
    
    IF @PraId_{count} IS NOT NULL
    BEGIN
        INSERT INTO CDN.SchematPlatnosci (
            SPL_SplId, SPL_PodmiotTyp, SPL_PodmiotID, SPL_OdbPodmiotTyp, SPL_OdbPodmiotID,
            SPL_FplId, SPL_BnaId, SPL_Rodzaj, SPL_Kwota, SPL_Procent,
            SPL_RachunekNr, SPL_IBAN, SPL_LiczbaPorz, SPL_Reszta, SPL_Opis,
            SPL_TS_Zal, SPL_TS_Mod, SPL_OpeModKod, SPL_OpeModNazwisko,
            SPL_OpeZalKod, SPL_OpeZalNazwisko, SPL_RachunekNr0, SPL_PPK,
            SPL_ImportRowId, SPl_Waluta, SPL_PodmiotPodrzednyTyp
        )
        VALUES (
            @NextId, 3, @PraId_{count}, 3, @PraId_{count},
            3, NULL, 0, 0.00, 100.00,
            '{account_escaped}', {iban_flag}, 1, 1, N'Import R2P',
            GETDATE(), GETDATE(), 'IMPORT', N'Import R2Platnik',
            'IMPORT', N'Import R2Platnik', '{account_escaped}', 0,
            '{import_row_id}', 'PLN', 0
        );
        SET @NextId = @NextId + 1;
        PRINT 'Added bank account for {escape_sql(data["nazwisko"])} {escape_sql(data["imie"])}';
    END
END
""")
        count += 1
        
        if data['account2'] and data['account2'] != data['account1']:
            account2 = data['account2']
            account2_escaped = escape_sql(account2)
            iban_flag2 = is_iban(account2)
            import_row_id2 = str(uuid.uuid4()).upper()

            sql_lines.append(f"""
IF NOT EXISTS (
    SELECT 1 FROM CDN.SchematPlatnosci sp
    INNER JOIN CDN.Pracidx p ON sp.SPL_PodmiotID = p.PRI_PraId
    WHERE sp.SPL_PodmiotTyp = 3 AND p.PRI_Pesel = '{pesel_escaped}' AND sp.SPL_RachunekNr = '{account2_escaped}'
)
BEGIN
    DECLARE @PraId2_{count} INT;
    SELECT @PraId2_{count} = PRI_PraId FROM CDN.Pracidx WHERE PRI_Pesel = '{pesel_escaped}' AND PRI_Typ = 1;
    
    IF @PraId2_{count} IS NOT NULL
    BEGIN
        INSERT INTO CDN.SchematPlatnosci (
            SPL_SplId, SPL_PodmiotTyp, SPL_PodmiotID, SPL_OdbPodmiotTyp, SPL_OdbPodmiotID,
            SPL_FplId, SPL_BnaId, SPL_Rodzaj, SPL_Kwota, SPL_Procent,
            SPL_RachunekNr, SPL_IBAN, SPL_LiczbaPorz, SPL_Reszta, SPL_Opis,
            SPL_TS_Zal, SPL_TS_Mod, SPL_OpeModKod, SPL_OpeModNazwisko,
            SPL_OpeZalKod, SPL_OpeZalNazwisko, SPL_RachunekNr0, SPL_PPK,
            SPL_ImportRowId, SPl_Waluta, SPL_PodmiotPodrzednyTyp
        )
        VALUES (
            @NextId, 3, @PraId2_{count}, 3, @PraId2_{count},
            3, NULL, 0, 0.00, 100.00,
            '{account2_escaped}', {iban_flag2}, 2, 1, N'Import R2P - account 2',
            GETDATE(), GETDATE(), 'IMPORT', N'Import R2Platnik',
            'IMPORT', N'Import R2Platnik', '{account2_escaped}', 0,
            '{import_row_id2}', 'PLN', 0
        );
        SET @NextId = @NextId + 1;
        PRINT 'Added second bank account for {escape_sql(data["nazwisko"])} {escape_sql(data["imie"])}';
    END
END
""")
            count += 1
    
    sql_lines.append("")
    sql_lines.append(f"PRINT 'Bank accounts import completed. Processed {len(employees_accounts)} employees.';")
    sql_lines.append("SET NOCOUNT OFF;")
    
    return '\n'.join(sql_lines)

def main():
    print("=" * 70)
    print("  BANK ACCOUNTS IMPORT - R2Platnik to CDN.SchematPlatnosci")
    print("=" * 70)
    print()
    
    SQL_OUTPUT_DIR.mkdir(exist_ok=True)
    
    csv_files = list(INPUT_DIR.glob('*_complete.csv'))
    print(f"Found {len(csv_files)} CSV files in {INPUT_DIR}")
    print()
    
    total_accounts = 0
    generated_files = 0
    
    for csv_file in csv_files:
        print(f"Processing: {csv_file.name}")
        
        company_name = csv_file.stem.replace('_complete', '')
        
        employees_accounts = parse_csv_file(csv_file)
        accounts_count = sum(1 for e in employees_accounts.values() if e['account1'] or e['account2'])
        print(f"  Found {accounts_count} employees with bank accounts")
        
        if accounts_count == 0:
            print(f"  Skipping - no bank accounts found")
            continue
        
        total_accounts += accounts_count
        
        sql_content = generate_sql_for_company(company_name, employees_accounts)
        
        if sql_content:
            safe_name = re.sub(r'[^\w\-_]', '_', company_name)
            output_file = SQL_OUTPUT_DIR / f'{safe_name}_bank_accounts.sql'
            with open(output_file, 'w', encoding='utf-8') as f:
                f.write(sql_content)
            print(f"  Generated: {output_file.name}")
            generated_files += 1
        
        print()
    
    print("=" * 70)
    print(f"  DONE! Generated {generated_files} SQL files with {total_accounts} bank accounts")
    print("=" * 70)

if __name__ == '__main__':
    main()
