"""
Import payroll lists - MERGE mode (INSERT if missing, UPDATE LPL_Kategoria)

For each payroll list from CSV:
- ListyPlac: INSERT if no record with matching NumerPelny exists
- UPDATE LPL_Kategoria 0->1 on existing records

Lookup key: LPL_NumerString + Rok/Miesiac (or LPL_NumerPelny)
Does NOT overwrite: dates, names, status, other data
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent.parent))
from base_importer import BaseImporter, console
from typing import List, Dict
from datetime import datetime
from calendar import monthrange


class PayrollListsImporter(BaseImporter):
    """Generate MERGE SQL for payroll list headers"""

    def generate_sql(self, payroll_records: List[Dict[str, str]]):
        console.rule(
            "[bold yellow]Generating Payroll Lists MERGE SQL[/bold yellow]"
        )

        unique_lists = self._extract_unique_lists(payroll_records)
        console.print(f"[cyan]Found {len(unique_lists)} unique payroll lists[/cyan]\n")

        if not unique_lists:
            return

        zak_id = self.config["DEFAULTS"]["ZAK_ID"]
        symbol = self.config["DEFAULTS"]["SYMBOL"]

        # Ensure Zaklad exists
        self.sql_buffer.append(f"""
IF NOT EXISTS (SELECT 1 FROM CDN.Zaklady WHERE Zak_ZakID = {zak_id})
BEGIN
    PRINT N'Inserting default Zaklad record (ID: {zak_id})';
    SET IDENTITY_INSERT CDN.Zaklady ON;
    INSERT INTO CDN.Zaklady (
        Zak_ZakID, Zak_Symbol, Zak_NazwaFirmy, Zak_Nieaktywny, Zak_Domyslny, Zak_Pierwszy,
        Zak_TS_Zal, Zak_TS_Mod, Zak_OpeModKod, Zak_OpeModNazwisko, Zak_OpeZalKod, Zak_OpeZalNazwisko
    ) VALUES (
        {zak_id}, '{symbol}', 'Default Company', 0, 1, 1,
        GETDATE(), GETDATE(), 'ADMIN', 'Administrator', 'ADMIN', 'Administrator'
    );
    SET IDENTITY_INSERT CDN.Zaklady OFF;
END;
""")

        self.add_sql_comment("=" * 60)
        self.add_sql_comment("PAYROLL LISTS - MERGE into ListyPlac")
        self.add_sql_comment("INSERT if missing, skip if present")
        self.add_sql_comment("=" * 60)

        self.sql_buffer.append("""
DECLARE @existingLplId INT;
""")

        count = 0

        for list_data in unique_lists.values():
            numer_string = self.sql_escape(list_data["numer_string"])
            od = list_data["od"]
            do = list_data["do"]
            wyplata_rok = list_data["wyplata_rok"]
            wyplata_miesiac = list_data["wyplata_miesiac"]
            praca_rok = list_data["praca_rok"]
            praca_miesiac = list_data["praca_miesiac"]

            lpl_id = self.get_next_id("lpl_id")
            self.lpl_id_cache[(numer_string, od, do)] = lpl_id
            okres_key = list_data["okres_key"]
            if okres_key not in self.lpl_id_cache:
                self.lpl_id_cache[okres_key] = lpl_id

            data_od = self.parse_date(od) or od
            data_do = self.parse_date(do) or do
            numer_pelny = f"E/{wyplata_rok}/{wyplata_miesiac:02d}/{lpl_id}"

            count += 1

            self.sql_buffer.append(f"""
-- Payroll List: {numer_string} (work: {praca_rok}-{praca_miesiac:02d}, payment: {wyplata_rok}-{wyplata_miesiac:02d})
SET @existingLplId = NULL;
SELECT @existingLplId = LPL_LplId
FROM CDN.ListyPlac
WHERE LPL_NumerString = N'{numer_string}'
  AND LPL_Rok = {wyplata_rok}
  AND LPL_Miesiac = {wyplata_miesiac};

IF @existingLplId IS NOT NULL
BEGIN
    PRINT N'  ListyPlac "{numer_string}" ({wyplata_rok}/{wyplata_miesiac:02d}): already exists (LplId=' + CAST(@existingLplId AS NVARCHAR) + N')';
    -- Fix LPL_Kategoria if needed
    UPDATE CDN.ListyPlac SET LPL_Kategoria = 1
    WHERE LPL_LplId = @existingLplId AND LPL_Kategoria = 0;
END
ELSE
BEGIN
    PRINT N'  ListyPlac "{numer_string}" ({wyplata_rok}/{wyplata_miesiac:02d}): INSERTING';
    BEGIN TRY
        SET IDENTITY_INSERT CDN.ListyPlac ON;
        INSERT INTO CDN.ListyPlac (
            LPL_LplId, LPL_DzlId, LPL_DdfId, LPL_Tryb, LPL_ParentId,
            LPL_NumerString, LPL_NumerNr,
            LPL_DataOd, LPL_DataDo, LPL_Miesiac, LPL_Rok, LPL_DataDok,
            LPL_Nazwa, LPL_Zamknieta, LPL_Zaksiegowana, LPL_Kategoria,
            LPL_Symbol, LPL_Waluta, LPL_KursL, LPL_KursM,
            LPL_MiesiecyWstecz, LPL_Oddelegowani, LPL_Tymczasowi,
            LPL_ImportRowId, LPL_TS_Zal, LPL_TS_Mod,
            LPL_OpeModKod, LPL_OpeModNazwisko, LPL_OpeZalKod, LPL_OpeZalNazwisko
        ) VALUES (
            @nextLplId,
            {self.config["DEFAULTS"]["DZL_ID"]}, {self.config["DEFAULTS"]["DDF_ID"]}, 0, NULL,
            N'{numer_string}', 0,
            '{data_od}', '{data_do}', {wyplata_miesiac}, {wyplata_rok},
            '{wyplata_rok}-{wyplata_miesiac:02d}-10',
            N'', NULL, 0, 1,
            N'{symbol}', N'', 1.0, 1,
            0, 0, 0,
            NEWID(), GETDATE(), GETDATE(),
            N'ADMIN', N'Administrator', N'ADMIN', N'Administrator'
        );
        SET IDENTITY_INSERT CDN.ListyPlac OFF;
        SET @nextLplId = @nextLplId + 1;
    END TRY
    BEGIN CATCH
        BEGIN TRY SET IDENTITY_INSERT CDN.ListyPlac OFF; END TRY BEGIN CATCH END CATCH;
        PRINT N'  SKIP ListyPlac: ' + ERROR_MESSAGE();
    END CATCH;
END;
""")
            self.stats["inserted"] += 1

        console.print(f"[green]Generated MERGE SQL for {count} payroll lists[/green]")

    def _extract_unique_lists(self, records: List[Dict[str, str]]) -> Dict:
        """Extract unique payroll list combinations from records"""
        unique_lists = {}

        for record in records:
            numer = self.get_value(record, "NumerListyPlac")
            okres = self.get_value(record, "Okres")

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

            data_od_listy = self.get_value(record, "DataOdListy")
            data_do_listy = self.get_value(record, "DataDoListy")
            if data_od_listy:
                od = data_od_listy
            if data_do_listy:
                do = data_do_listy

            numer_string = (
                numer if numer else f"E/{wyplata_rok}/{wyplata_miesiac:02d}/*"
            )
            okres_key = f"OKRES_{wyplata_rok}_{wyplata_miesiac:02d}"

            key = (numer_string, od, do)
            if key not in unique_lists:
                unique_lists[key] = {
                    "numer_string": numer_string,
                    "od": od,
                    "do": do,
                    "praca_rok": praca_rok,
                    "praca_miesiac": praca_miesiac,
                    "wyplata_rok": wyplata_rok,
                    "wyplata_miesiac": wyplata_miesiac,
                    "okres_key": okres_key,
                }

        return unique_lists
