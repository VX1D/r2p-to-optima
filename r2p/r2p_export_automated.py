#!/usr/bin/env python3
"""
R2P to Optima Database Export Script
One CSV file per company with all data
"""

import pyodbc
import json
import os
import sys
from pathlib import Path
import csv
import logging
from datetime import datetime
import time
import re
from dotenv import load_dotenv

load_dotenv()

# Configuration
OUTPUT_DIR = './exports'

# Header order for CSV files
EMPLOYEE_HEADERS = [
    'TypRekordu', 'NazwaFirmy', 'NIP', 'Imie', 'Nazwisko', 'PESEL',
    'DataUrodzenia', 'Plec', 'UlicaZamieszkania', 'NumerDomuZamieszkania', 'NumerLokaluZamieszkania',
    'KodPocztowyZamieszkania', 'MiejscowoscZamieszkania', 'PocztaZamieszkania',
    'DataZatrudnienia', 'StatusPracownika',
    'Aktywny', 'Email', 'Telefon'
]

PAYROLL_HEADERS = [
    'TypRekordu', 'NazwaFirmy', 'NIP', 'Imie', 'Nazwisko',
    'NumerListyPlac', 'Okres', 'DataWyplaty', 'DataOdListy', 'DataDoListy',
    'WynagrodzenieBrutto', 'WynagrodzenieNetto',
    'SkladkiZUS', 'PodatekDochodowy', 'ZaliczkaNaPodatek',
    'Premie', 'Nadgodziny'
]

DEPARTMENT_HEADERS = [
    'TypRekordu', 'NazwaFirmy', 'NIP', 'NazwaPodzialu', 'OpisPodzialu'
]

class R2PExporter:
    def __init__(self):
        self.config = {
            "database": {
                "server": os.getenv("DB_SERVER_R2P", "localhost\\SYMFONIAR2P"),
                "username": os.getenv("DB_USERNAME", "sa"),
                "password": os.getenv("DB_PASSWORD", ""),
                "driver": "{ODBC Driver 17 for SQL Server}"
            },
            "output_directory": OUTPUT_DIR,
            "encoding": "utf-8-sig",
            "csv_format": "single_company_per_file"
        }
        self.setup_logging()

    def setup_logging(self):
        """Setup logging configuration"""
        os.makedirs(self.config['output_directory'], exist_ok=True)
        log_file = Path(self.config['output_directory']) / 'r2p_export.log'
        logging.basicConfig(
            level=logging.INFO,
            format='%(asctime)s - %(levelname)s - %(message)s',
            handlers=[
                logging.FileHandler(log_file, encoding='utf-8-sig'),
                logging.StreamHandler(sys.stdout)
            ]
        )
        self.logger = logging.getLogger(__name__)

    def connect_to_database(self):
        """Connect to SQL Server database"""
        try:
            db_config = self.config['database']
            conn_str = f"""
                DRIVER={db_config['driver']};
                SERVER={db_config['server']};
                DATABASE=master;
                UID={db_config['username']};
                PWD={db_config['password']};
            """
            return pyodbc.connect(conn_str)
        except Exception as e:
            self.logger.error(f"Database connection failed: {e}")
            sys.exit(1)

    def list_r2p_databases(self, conn):
        """List all available R2P databases"""
        cursor = conn.cursor()
        cursor.execute("""
            SELECT name FROM sys.databases
            WHERE name LIKE 'R2P_platnik10_dane_%'
            AND name NOT LIKE '%duplicate%'
            AND name NOT LIKE '%_wd'
            ORDER BY name
        """)
        databases = [row[0] for row in cursor.fetchall()]
        self.logger.info(f"Found {len(databases)} R2P databases")
        return databases

    def get_company_info(self, conn, db_name):
        """Get company information from a database"""
        companies = []

        try:
            cursor = conn.cursor()
            cursor.execute(f"USE [{db_name}]")

            # Check if there are employees in this database
            cursor.execute("SELECT COUNT(*) FROM PRACOWNK")
            employee_count = cursor.fetchone()[0]

            if employee_count == 0:
                return []

            # Extract database number from name (e.g., R2P_platnik10_dane_1 -> 1)
            db_number_match = re.search(r'_(\d+)(?:_[a-z]+)?$', db_name)
            if not db_number_match:
                self.logger.warning(f"Could not extract database number from {db_name}")
                return []
            db_number = int(db_number_match.group(1))

            # Get company info from binary database
            cursor.execute("USE [R2P_platnik10_bin]")
            cursor.execute("""
                SELECT
                    X_I as firma_id,
                    Nazwa as nazwa_firmy,
                    NazwaPelna as nazwa_pelna,
                    NIP as nip,
                    REGON as regon
                FROM FIRM
                WHERE X_I = ?
            """, (db_number,))

            rows = cursor.fetchall()
            for row in rows:
                nazwa_pelna_clean = row[2] if row[2] else ''
                if nazwa_pelna_clean:
                    nazwa_pelna_clean = nazwa_pelna_clean.split('\n')[0].strip()

                companies.append({
                    'firma_id': row[0],
                    'nazwa_firmy': row[1],
                    'nazwa_pelna': nazwa_pelna_clean,
                    'nip': row[3] if row[3] else '',
                    'regon': row[4] if row[4] else '',
                    'pracodawca_id': int(db_number)
                })

            return companies

        except Exception as e:
            self.logger.warning(f"Could not get company info from {db_name}: {e}")
            return []

    def get_employee_data(self, conn, db_name, pracodawca_id):
        """Get employee data for a company"""
        employees = []

        try:
            cursor = conn.cursor()
            cursor.execute(f"USE [{db_name}]")

            # Get employee data with address information
            cursor.execute(f"""
                SELECT
                    p.X_I as pracownik_id,
                    p.Imie as imie,
                    p.Nazwisko as nazwisko,
                    d.PESEL as pesel,  -- FIXED: Removed fake PESEL fallback that fabricated numeric IDs as PESELs
                    NULL as data_urodzenia,
                    ISNULL(a.M_Telefon, '') as telefon,
                    ISNULL(a.M_E_mail, '') as email,
                    CAST(p.Data_zatrudnienia AS DATE) as data_zatrudnienia,
                    CAST(p.Data_zwolnienia AS DATE) as data_zwolnienia,
                    '' as plec,
                    CASE
                        WHEN p.Umowa_o_prace = 1 THEN 'Umowa o pracę'
                        WHEN p.Umowa_zlecenie = 1 THEN 'Umowa zlecenie'
                        WHEN p.Umowa_o_dzielo = 1 THEN 'Umowa o dzieło'
                        ELSE 'Inna'
                    END as rodzaj_umowy,
                    1.0 as etat,
                    '' as stanowisko,
                    '' as dzial,
                    '' as pracodawca_lokalny,
                    CASE
                        WHEN p.Zwolniony = 1 AND p.Skasowany = 0 THEN 'Zwolniony'
                        WHEN p.Zwolniony = 0 AND p.Skasowany = 0 THEN 'Aktywny'
                        WHEN p.Skasowany = 1 THEN 'Usunięty'
                        ELSE 'Nieznany'
                    END as status_pracownika,
                    p.X_Aktywny as aktywny,
                    ISNULL(a.M_Ulica, '') as ulica_zamieszkania,
                    ISNULL(a.M_Nr_domu, '') as nr_domu,
                    ISNULL(a.M_Nr_lokalu, '') as nr_lokalu,
                    ISNULL(a.M_Kod_pocztowy, '') as kod_pocztowy,
                    ISNULL(a.M_Miejscowosc, '') as miejscowosc,
                    ISNULL(a.M_Poczta, '') as poczta,
                    CASE
                        WHEN UPPER(p.Nazwisko) LIKE '%TEST%' OR UPPER(p.Nazwisko) LIKE '%PRZYKŁ%' OR
                                 UPPER(p.Nazwisko) LIKE '%DEMO%' OR UPPER(p.Nazwisko) LIKE '%SAMPLE%' OR
                                 p.Nazwisko IS NULL OR LTRIM(RTRIM(p.Nazwisko)) = ''
                    THEN 1 ELSE 0 END as czy_testowy
                FROM PRACOWNK p
                LEFT JOIN ADRES a ON p.X_I = a.X_IPracownik AND a.X_F6 = 1
                LEFT JOIN PRACDANE d ON p.X_I = d.X_IPracownik
                WHERE p.X_IPracodawcy = 0
            """)

            columns = [desc[0] for desc in cursor.description]
            rows = cursor.fetchall()

            for row in rows:
                employee_dict = dict(zip(columns, row))
                employees.append(employee_dict)

            return employees

        except Exception as e:
            self.logger.warning(f"Could not get employee data from {db_name}: {e}")
            return []

    def get_payroll_data(self, conn, db_name, pracodawca_id):
        """Get payroll data for a company - calculate totals from NPOZLIST instead of broken LISTA"""
        payroll = []

        try:
            cursor = conn.cursor()
            cursor.execute(f"USE [{db_name}]")

            # Check if NPOZLIST exists
            cursor.execute("""
                SELECT COUNT(*) FROM sys.tables WHERE name = 'NPOZLIST'
            """)
            if cursor.fetchone()[0] == 0:
                return []

            # Calculate payroll totals from LISTA/NPOZLIST
            cursor.execute("""
                SELECT
                    l.X_I as lista_id,
                    l.Numer as numer_listy,
                    l.Data_wyplaty,
                    l.Od,
                    l.Do,
                    YEAR(l.Data_wyplaty) as rok,
                    MONTH(l.Data_wyplaty) as miesiac,
                    CAST(YEAR(l.Data_wyplaty) AS VARCHAR) + '/' + RIGHT('0' + CAST(MONTH(l.Data_wyplaty) AS VARCHAR), 2) as okres,
                    ISNULL(SUM(nl.PodstWymER), 0) as wynagrodzenie_brutto,
                    ISNULL(SUM(nl.PodstWymER - nl.SklPracZUS_E - nl.SklPracZUS_R - nl.SklPracZUS_C - (nl.PodstWymZdr * 0.09) - nl.PodatDochNalicz + nl.UlgaPodat), 0) as wynagrodzenie_netto,
                    ISNULL(SUM(nl.SklPracZUS_E), 0) as skladka_emerytalna,
                    ISNULL(SUM(nl.SklPracZUS_R), 0) as skladka_rentowa,
                    ISNULL(SUM(nl.SklPracZUS_C), 0) as skladka_chorobowa,
                    ISNULL(SUM(nl.SklZaklZUS_W), 0) as skladka_wypadkowa,
                    ISNULL(SUM(nl.PodstWymZdr * 0.09), 0) as skladka_zdrowotna,
                    ISNULL(SUM(nl.PodstOpodat), 0) as podstawa_podatku,
                    ISNULL(SUM(nl.PodatDochNalicz), 0) as podatek_dochodowy,
                    ISNULL(SUM(nl.PodatDochNalicz - nl.UlgaPodat), 0) as zaliczka_na_podatek,
                    0 as premie,
                    0 as nadgodziny,
                    0 as diety,
                    0 as delegacje,
                    COUNT(DISTINCT nl.X_I) as liczba_pracownikow
                FROM LISTA l
                LEFT JOIN NPOZLIST nl ON l.X_I = nl.X_ILista
                WHERE l.Korekta = 0
                GROUP BY l.X_I, l.Numer, l.Data_wyplaty, l.Od, l.Do,
                         YEAR(l.Data_wyplaty), MONTH(l.Data_wyplaty)
                ORDER BY l.Data_wyplaty DESC
            """)

            columns = [desc[0] for desc in cursor.description]
            rows = cursor.fetchall()

            for row in rows:
                payroll_dict = dict(zip(columns, row))
                payroll.append(payroll_dict)

            return payroll

        except Exception as e:
            self.logger.warning(f"Could not get payroll data from {db_name}: {e}")
            return []

    def get_payroll_employee_data(self, conn, db_name, pracodawca_id):
        """Get detailed payroll data per employee from NPOZLIST table"""
        payroll_details = []

        try:
            cursor = conn.cursor()
            cursor.execute(f"USE [{db_name}]")

            # Check if NPOZLIST exists
            cursor.execute("""
                SELECT COUNT(*) FROM sys.tables WHERE name = 'NPOZLIST'
            """)
            if cursor.fetchone()[0] == 0:
                return []

            # Get detailed payroll data per employee
            cursor.execute("""
                SELECT
                    nl.X_ILista as lista_id,
                    l.Numer as numer_listy,
                    l.Data_wyplaty,
                    l.Od,
                    l.Do,
                    YEAR(l.Data_wyplaty) as rok,
                    MONTH(l.Data_wyplaty) as miesiac,
                    CAST(YEAR(l.Data_wyplaty) AS VARCHAR) + '/' + RIGHT('0' + CAST(MONTH(l.Data_wyplaty) AS VARCHAR), 2) as okres,
                    nl.X_IPracownik as pracownik_id,
                    nl.Imie as imie,
                    nl.Nazwisko as nazwisko,
                    nl.Identyfikator as pesel,
                    nl.X_I as npozlist_id,
                    nl.X_IDzial as dzial_id,
                    nl.X_IZatrudnienie as zatrudnienie_id,
                    nl.X_P as x_p,
                    nl.X_F7 as x_f7,
                    nl.X_F6 as x_f6,
                    nl.X_IUmowa as umowa_id,
                    nl.X_NazwaUmowy as nazwa_umowy,
                    nl.X_Lp as lp,
                    nl.Kod_tytulu_ubezpieczenia as kod_tytulu_ubezp,
                    nl.PodstWymER as podstawa_wymiaru_emerytura,
                    nl.PodstWymCW as podstawa_wymiaru_chorobowe,
                    nl.SklZaklZUS_E as zus_pracodawca_emerytalna,
                    nl.SklZaklZUS_R as zus_pracodawca_rentowa,
                    nl.SklZaklZUS_W as zus_pracodawca_wypadkowa,
                    nl.SklPracZUS_E as zus_pracownik_emerytalna,
                    nl.SklPracZUS_R as zus_pracownik_rentowa,
                    nl.SklPracZUS_C as zus_pracownik_chorobowa,
                    nl.PodstWymZdr as podstawa_zdrowotna,
                    nl.KasaChor as kasa_chorobowego,
                    nl.PodatDochNalicz as podatek_naliczony,
                    nl.UlgaPodat as ulga_podatkowa,
                    nl.PodstOpodat as podstawa_opodatkowania,
                    nl.PodatRyczalt as podatek_ryczalt,
                    nl.PrawaAutor as prawa_autorskie,
                    nl.PodstFP as podstawa_fundusz_pracy,
                    nl.PodstFGSP as podstawa_fgsp,
                    nl.SklFP as skladka_fp,
                    nl.SklFGSP as skladka_fgsp,
                    nl.RkRozl1 as rozliczenie_1,
                    nl.RkRozl2 as rozliczenie_2,
                    nl.X_Wyjasniania as wyjasnienia,
                    nl.X_JDzial as j_dzial,
                    nl.DniChor as dni_choroby,
                    nl.KosztUzysk as koszty_uzyskania,
                    nl.KontrMen as kontrakt_menedzerski,
                    nl.X_IOddzial as oddzial_id,
                    nl.X_JOddzial as j_oddzial,
                    nl.X_IZespol as zespol_id,
                    nl.X_JZespol as j_zespol,
                    nl.ProgPodat as prog_podatkowy,
                    nl.Calc1 as calc1,
                    nl.Calc2 as calc2,
                    nl.PodstWymZdrOdl as podstawa_zdrowotna_odl,
                    nl.X_IGrupa as grupa_id,
                    nl.PodstFEP as podstawa_fep,
                    nl.SklFEP as skladka_fep,
                    nl.PodstWymERBudz as podstawa_emerytura_budzet,
                    nl.KPodst as k_podst,
                    nl.K50 as k50,
                    nl.X_EnhSkl as enh_skl,
                    nl.PrzekrC as przekroczenie_c,
                    nl.X_NZatr as n_zatr,
                    nl.ZZA as zza,
                    nl.ProgPodatFakt as prog_podatkowy_fakt,
                    nl.PodstPrzychOddel as przychod_oddelegowanie,
                    nl.PodstZUSOddel as zus_oddelegowanie,
                    nl.DietaOddel as dieta_oddelegowanie,
                    nl.PodstOpodat30 as podstawa_opodat_30_proc,
                    nl.UlgaPodat2 as ulga_podatkowa_2,
                    nl.ObnPodstOpodat26 as obnizenie_podstawy_26_proc
                FROM NPOZLIST nl
                LEFT JOIN LISTA l ON nl.X_ILista = l.X_I
                ORDER BY l.Data_wyplaty DESC, nl.Nazwisko, nl.Imie
            """)

            columns = [desc[0] for desc in cursor.description]
            rows = cursor.fetchall()

            for row in rows:
                employee_dict = dict(zip(columns, row))
                payroll_details.append(employee_dict)

            return payroll_details

        except Exception as e:
            self.logger.warning(f"Could not get payroll employee data from {db_name}: {e}")
            return []

    def get_department_data(self, conn, db_name, pracodawca_id):
        """Get department data for a company"""
        departments = []

        try:
            cursor = conn.cursor()
            cursor.execute(f"USE [{db_name}]")

            # Try to find department table
            table_name = None
            for possible_name in ['DZIAL', 'PODZIAL', 'DEPARTAMENT']:
                cursor.execute(f"SELECT COUNT(*) FROM sys.tables WHERE name = '{possible_name}'")
                if cursor.fetchone()[0] > 0:
                    table_name = possible_name
                    break

            if not table_name:
                return []

            cursor.execute(f"""
                SELECT
                    X_I as dzial_id,
                    Nazwa as nazwa_podzialu,
                    CAST(NULL AS VARCHAR(MAX)) as opis_podzialu
                FROM {table_name}
            """)

            columns = [desc[0] for desc in cursor.description]
            rows = cursor.fetchall()

            for row in rows:
                dept_dict = dict(zip(columns, row))
                departments.append(dept_dict)

            return departments

        except Exception as e:
            self.logger.warning(f"Could not get department data from {db_name}: {e}")
            return []

    def get_owners_data(self, conn, db_name, pracodawca_id):
        """Get owners/partners data (OWNERS) from R2P_platnik10_bin - linked by X_IFirma"""
        owners = []

        try:
            cursor = conn.cursor()
            # Owners are in R2P_platnik10_bin, not in the dane database
            cursor.execute("USE [R2P_platnik10_bin]")

            # Get owners for this company (X_IFirma = pracodawca_id = database number)
            cursor.execute("""
                SELECT
                    o.X_I as owner_id,
                    o.X_IFirma as firma_id,
                    o.Nazwisko as nazwisko,
                    o.Imie as imie,
                    o.Rodzaj as rodzaj,
                    o.NIP as nip,
                    o.PESEL as pesel,
                    o.Rodzaj_dokumentu as rodzaj_dokumentu,
                    o.Seria_i_nr as seria_nr_dokumentu,
                    o.Organ_wydajacy as organ_wydajacy,
                    o.Data_urodzenia as data_urodzenia,
                    o.Imie_ojca as imie_ojca,
                    o.Imie_matki as imie_matki,
                    o.Plec as plec,
                    o.Ubezp_E as ubezp_emerytalne,
                    o.Ubezp_R as ubezp_rentowe,
                    o.Ubezp_C as ubezp_chorobowe,
                    o.Ubezp_W as ubezp_wypadkowe,
                    o.Ubezp_Z as ubezp_zdrowotne,
                    o.Podstawa_E_R as podstawa_emerytalno_rentowa,
                    o.Podstawa_C_W as podstawa_chorobowo_wypadkowa,
                    o.Podstawa_Zdr as podstawa_zdrowotna,
                    o.Prawo_do_emer_renty as prawo_do_emerytury_renty,
                    o.Kod_tytulu_ubezpieczenia as kod_tytulu_ubezp,
                    o.Kraj as kraj,
                    o.Wojewodztwo as wojewodztwo,
                    o.Powiat as powiat,
                    o.Gmina as gmina,
                    o.Ulica as ulica,
                    o.Nr_domu as nr_domu,
                    o.Nr_lokalu as nr_lokalu,
                    o.Miejscowosc as miejscowosc,
                    o.Kod_pocztowy as kod_pocztowy,
                    o.Poczta as poczta,
                    o.Telefon as telefon,
                    o.E_mail as email,
                    o.Nr_rachunku as nr_rachunku,
                    o.Regon as regon,
                    o.NazwaPP as nazwa_pelna_podmiotu
                FROM OWNERS o
                WHERE o.X_IFirma = ?
                ORDER BY o.Nazwisko, o.Imie
            """, (pracodawca_id,))

            columns = [desc[0] for desc in cursor.description]
            rows = cursor.fetchall()

            for row in rows:
                owner_dict = dict(zip(columns, row))
                owners.append(owner_dict)

            # Switch back to the data database
            cursor.execute(f"USE [{db_name}]")

            return owners

        except Exception as e:
            self.logger.warning(f"Could not get owners data for firma_id {pracodawca_id}: {e}")
            return []

    def export_company_data(self, conn, db_name, companies):
        """Export all data for companies in a database to CSV files"""
        output_dir = Path(self.config['output_directory'])
        output_dir.mkdir(exist_ok=True)

        for company in companies:
            nazwa_firmy = company['nazwa_firmy']
            nazwa_pelna = company.get('nazwa_pelna', nazwa_firmy)
            nip = company['nip']
            regon = company['regon']
            pracodawca_id = company['pracodawca_id']

            # Use nazwa_pelna for filename if available
            company_name_for_filename = nazwa_pelna if nazwa_pelna else nazwa_firmy

            # Clean filename: remove invalid characters, collapse whitespace, limit length
            company_filename = f"{company_name_for_filename}_{nip}"
            company_filename = re.sub(r'[<>:"/\\|?*]', '', company_filename)
            company_filename = company_filename.replace('"', '').replace("'", '')
            company_filename = company_filename.replace('\t', ' ')
            company_filename = re.sub(r'\s+', ' ', company_filename)
            company_filename = company_filename[:200].strip()

            company_path = output_dir / f"{company_filename}_complete.csv"

            self.logger.info(f"Exporting company: {nazwa_pelna} to {company_filename}_complete.csv")

            try:
                all_data_rows = []

                # Employee data
                employee_data = self.get_employee_data(conn, db_name, pracodawca_id)
                for row in employee_data:
                    employee_row = {
                        'TypRekordu': 'PRACOWNIK',
                        'PracownikID': row.get('pracownik_id', ''),
                        'NazwaFirmy': nazwa_pelna,
                        'NIP': nip,
                        'REGON': regon,
                        'Imie': row.get('imie', ''),
                        'Nazwisko': row.get('nazwisko', ''),
                        'PESEL': row.get('pesel', ''),
                        'DataUrodzenia': row.get('data_urodzenia', ''),
                        'Plec': row.get('plec', ''),
                        'UlicaZamieszkania': row.get('ulica_zamieszkania', ''),
                        'NumerDomuZamieszkania': row.get('nr_domu', ''),
                        'NumerLokaluZamieszkania': row.get('nr_lokalu', ''),
                        'KodPocztowyZamieszkania': row.get('kod_pocztowy', ''),
                        'MiejscowoscZamieszkania': row.get('miejscowosc', ''),
                        'PocztaZamieszkania': row.get('poczta', ''),
                        'Telefon': row.get('telefon', ''),
                        'Email': row.get('email', ''),
                        'DataZatrudnienia': str(row.get('data_zatrudnienia', '')),
                        'DataZwolnienia': str(row.get('data_zwolnienia', '')),
                        'RodzajUmowy': row.get('rodzaj_umowy', ''),
                        'Etat': row.get('etat', 1),
                        'Stanowisko': row.get('stanowisko', ''),
                        'Dział': row.get('dzial', ''),
                        'Pracodawca': row.get('pracodawca_lokalny', ''),
                        'StatusPracownika': row.get('status_pracownika', ''),
                        'Aktywny': row.get('aktywny', 1 if row.get('aktywny') == 1 else 0)
                    }
                    all_data_rows.append(employee_row)

                # Payroll data
                payroll_data = self.get_payroll_data(conn, db_name, pracodawca_id)
                for row in payroll_data:
                    payroll_row = {
                        'TypRekordu': 'LISTAPLAC',
                        'NazwaFirmy': nazwa_pelna,
                        'NIP': nip,
                        'REGON': regon,
                        'Imie': '',
                        'Nazwisko': '',
                        'NumerListyPlac': row.get('numer_listy', ''),
                        'Okres': row.get('okres', ''),
                        'DataWyplaty': str(row.get('data_wyplaty', '')),
                        'DataOdListy': str(row.get('od', '')),
                        'DataDoListy': str(row.get('do', '')),
                        'WynagrodzenieBrutto': str(row.get('wynagrodzenie_brutto', '0')),
                        'WynagrodzenieNetto': str(row.get('wynagrodzenie_netto', '0')),
                        'LiczbaPracownikow': str(row.get('liczba_pracownikow', '0')),
                        'SkladkiZUS': str(float(row.get('skladka_emerytalna', 0) or 0) + float(row.get('skladka_rentowa', 0) or 0) + float(row.get('skladka_chorobowa', 0) or 0) + float(row.get('skladka_wypadkowa', 0) or 0) + float(row.get('skladka_zdrowotna', 0) or 0)),
                        'PodatekDochodowy': str(row.get('podatek_dochodowy', '0')),
                        'ZaliczkaNaPodatek': str(row.get('zaliczka_na_podatek', '0')),
                        'Premie': str(row.get('premie', '0')),
                        'Nadgodziny': str(row.get('nadgodziny', '0'))
                    }
                    all_data_rows.append(payroll_row)

                # Owners data
                owners_data = self.get_owners_data(conn, db_name, pracodawca_id)
                for row in owners_data:
                    owner_row = {
                        'TypRekordu': 'OWNER',
                        'OwnerID': str(row.get('owner_id', '')),
                        'NazwaFirmy': nazwa_pelna,
                        'NIP': nip,
                        'Imie': row.get('imie', ''),
                        'Nazwisko': row.get('nazwisko', ''),
                        'PESEL': row.get('pesel', ''),
                        'NIP_Wlasciciela': row.get('nip', ''),
                        'DataUrodzenia': str(row.get('data_urodzenia', '')),
                        'Plec': str(row.get('plec', '')),
                        'Ulica': row.get('ulica', ''),
                        'NrDomu': row.get('nr_domu', ''),
                        'NrLokalu': row.get('nr_lokalu', ''),
                        'Miejscowosc': row.get('miejscowosc', ''),
                        'KodPocztowy': row.get('kod_pocztowy', ''),
                        'Poczta': row.get('poczta', ''),
                        'Telefon': row.get('telefon', ''),
                        'Email': row.get('email', ''),
                        'KodTytuluUbezp': row.get('kod_tytulu_ubezp', '051000'),
                        'UbezpEmerytalne': str(row.get('ubezp_emerytalne', '1')),
                        'UbezpRentowe': str(row.get('ubezp_rentowe', '1')),
                        'UbezpChorobowe': str(row.get('ubezp_chorobowe', '0')),
                        'UbezpZdrowotne': str(row.get('ubezp_zdrowotne', '1')),
                        'PodstawaEmerytalnoRentowa': str(row.get('podstawa_emerytalno_rentowa', '0')),
                        'PodstawaZdrowotna': str(row.get('podstawa_zdrowotna', '0')),
                        'ImieOjca': row.get('imie_ojca', ''),
                        'ImieMatki': row.get('imie_matki', ''),
                        'REGON': regon,
                        'Kraj': row.get('kraj', 'Polska'),
                        'Powiat': row.get('powiat', ''),
                        'Gmina': row.get('gmina', ''),
                        'NrRachunku': row.get('nr_rachunku', ''),
                    }
                    all_data_rows.append(owner_row)

                # Department data
                dept_data = self.get_department_data(conn, db_name, pracodawca_id)
                for row in dept_data:
                    dept_row = {
                        'TypRekordu': 'PODZIAL',
                        'NazwaFirmy': nazwa_pelna,
                        'NIP': nip,
                        'NazwaPodzialu': row.get('nazwa_podzialu', ''),
                        'OpisPodzialu': row.get('opis_podzialu', '')
                    }
                    all_data_rows.append(dept_row)

                if not all_data_rows:
                    self.logger.warning(f"No data rows for company: {nazwa_pelna}")
                    continue

                # Collect all field names
                all_fields = set()
                for row in all_data_rows:
                    all_fields.update(row.keys())
                all_fields = sorted(all_fields)

                # Write CSV
                with open(company_path, 'w', newline='', encoding='utf-8-sig') as csvfile:
                    writer = csv.DictWriter(csvfile, fieldnames=all_fields, extrasaction='ignore')
                    writer.writeheader()
                    writer.writerows(all_data_rows)

                self.logger.info(
                    f"Exported {len(all_data_rows)} rows to {company_path}"
                )

            except Exception as e:
                self.logger.error(f"Failed to export company {nazwa_pelna}: {e}")
                import traceback
                traceback.print_exc()

    def run(self):
        """Main export loop - connects to R2P and exports all companies"""
        self.logger.info("Starting R2P export...")

        conn = self.connect_to_database()

        try:
            databases = self.list_r2p_databases(conn)

            if not databases:
                self.logger.warning("No R2P databases found matching pattern R2P_platnik10_dane_*")
                return

            total_companies = 0
            for db_name in databases:
                try:
                    companies = self.get_company_info(conn, db_name)
                    if companies:
                        self.export_company_data(conn, db_name, companies)
                        total_companies += len(companies)
                except Exception as e:
                    self.logger.error(f"Error processing database {db_name}: {e}")

            self.logger.info(f"Export complete. Processed {total_companies} companies from {len(databases)} databases.")

        finally:
            conn.close()


if __name__ == '__main__':
    exporter = R2PExporter()
    exporter.run()
