"""
Reference data for linking to existing CDN tables
These tables should NOT be imported - they already exist in target database
"""

REFERENCE_IDS = {
    "KAL_KalId": 1,  # Link to existing Standard calendar
    "DZL_ID": 1,  # Link to existing department (adjust to match your CDN database)
    "CNT_ID": 1,  # Link to existing cost center (adjust to match your CDN database)
    "DDF_ID": 43,
    "UBZ_TYU_ID": 99999,
    "SYMBOL": "E",
    "KATEGORIA": None,
    "STANOWISKO_ID": 1,
    "FUNKCJA_ID": None,  # No default function — must be set per installation
    "URZAD_ID": 1,
    "PRACODAWCA_ID": None,  # No default employer — must be set per installation
    "WYPOW_POWOD_ID": 1,
    "ZRG_ID": 1,  # Ruleset ID (1 = default active ruleset)
}

DO_NOT_IMPORT = [
    "CDN.Kalendarze",  # Calendars exist, just reference KAL_KalId = 1
    "CDN.TypNieobecKartaPracy",  # Absence types exist
    "CDN.PracaSzczeg",  # Special work conditions exist
    "CDN.Dzialy",  # Departments exist
    "CDN.Centrum",  # Centers exist
]

