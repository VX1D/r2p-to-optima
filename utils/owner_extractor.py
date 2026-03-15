"""
Extract owner name from company name for single-person businesses (JDG).
Used by both modular_import.py and fix_owners.py
"""

import re
from typing import Optional, Tuple, Dict


# Common business suffixes to remove
BUSINESS_SUFFIXES = [
    r'\s+sp\.?\s*z\.?\s*o\.?\s*o\.?.*$',  # sp. z o.o., sp. z o.o. sp. kom., etc.
    r'\s+sp\.?\s*j\.?.*$',  # sp. j., sp. jawna
    r'\s+sp\.?\s*k\.?.*$',  # sp. k., sp. komandytowa
    r'\s+s\.?\s*c\.?.*$',   # s.c., spółka cywilna
    r'\s+spółka.*$',
    r'\s+spolka.*$',
    r'\s+sp\s+k\s*$',
    r'\s+sp\s+j\s*$',
    r'\s+ltd\.?$',
    r'\s+limited$',
]

# Common business name prefixes to ignore when extracting owner
BUSINESS_PREFIXES = [
    r'^f\.?h\.?p\.?u?\.?\s+',    # F.H.P.U., FHP, FHPU
    r'^p\.?p\.?h\.?u?\.?\s+',    # P.P.H.U., PPHU
    r'^p\.?h\.?u\.?\s+',         # P.H.U., PHU
    r'^f\.?h\.?u?\.?\s+',        # F.H.U., FHU
    r'^p\.?u\.?g\.?k\.?\s+',     # P.U.G.K.
    r'^p\.?u\.?p\.?h\.?\s+',     # P.U.P.H.
    r'^fphut\s+',
    r'^pphu\s+',
    r'^phu\s+',
    r'^fhu\s+',
    r'^firma\s+',
    r'^przedsiębiorstwo\s+',
    r'^przedsie\w*\s+',
    r'^zakład\s+',
    r'^zaklad\s+',
    r'^usługi\s+',
    r'^uslugi\s+',
]

# Words that indicate it's a business entity, not a person name
BUSINESS_INDICATORS = [
    'spółka', 'spolka', 'sp.', 'sp ', 's.c.', 'sp.j.', 'sp.k.',
    'z o.o.', 'z.o.o.', 'zoo', 'ltd', 'limited',
    'fundacja', 'stowarzyszenie', 'klub', 'wspólnota', 'wspolnota',
    'holding', 'group', 'trade', 'system', 'tech', 'consulting',
    'studio', 'agencja', 'biuro', 'centrum', 'serwis',
]

# Map company display names to owner first/last name
# Populate this from your own data source or environment config
KNOWN_OWNERS: Dict[str, Optional[Tuple[str, str]]] = {
    # "COMPANY NAME": ("FirstName", "LastName"),
    # Example: "Kowalski Jan Firma": ("Jan", "Kowalski"),
}


def is_business_entity(company_name: str) -> bool:
    """Check if company name indicates a business entity (not JDG)."""
    name_lower = company_name.lower()
    for indicator in BUSINESS_INDICATORS:
        if indicator in name_lower:
            return True
    return False


def extract_owner_from_name(company_name: str) -> Optional[Tuple[str, str]]:
    """
    Extract owner's first name and last name from company name.

    Returns:
        Tuple of (imie, nazwisko) or None if cannot extract
    """
    if not company_name:
        return None

    # Normalize the name
    name = company_name.strip()

    # Check known mappings first (case-insensitive partial match)
    name_upper = name.upper()
    for pattern, owner in KNOWN_OWNERS.items():
        if pattern.upper() in name_upper or name_upper in pattern.upper():
            return owner
        # Also try without special characters
        pattern_clean = re.sub(r'[^\w\s]', '', pattern.upper())
        name_clean = re.sub(r'[^\w\s]', '', name_upper)
        if pattern_clean in name_clean or name_clean in pattern_clean:
            return owner

    # Skip obvious business entities
    if is_business_entity(name):
        return None

    # Remove business suffixes
    cleaned = name
    for suffix in BUSINESS_SUFFIXES:
        cleaned = re.sub(suffix, '', cleaned, flags=re.IGNORECASE)

    # Remove business prefixes
    for prefix in BUSINESS_PREFIXES:
        cleaned = re.sub(prefix, '', cleaned, flags=re.IGNORECASE)

    cleaned = cleaned.strip()

    # Try to find "Imię Nazwisko" pattern at the end
    # Pattern: word starting with uppercase (first name) + word(s) starting with uppercase (last name)

    # Common patterns:
    # "NAZWA FIRMY Imię Nazwisko" - owner at end
    # "Imię Nazwisko NAZWA FIRMY" - owner at beginning
    # "NAZWISKO IMIĘ" - reversed, all caps
    # "Nazwisko Imię" - reversed, title case

    # Try pattern: ends with "Imię Nazwisko" or "IMIĘ NAZWISKO"
    match = re.search(r'([A-ZĄĆĘŁŃÓŚŹŻ][a-ząćęłńóśźż]+(?:-[A-ZĄĆĘŁŃÓŚŹŻ][a-ząćęłńóśźż]+)?)\s+([A-ZĄĆĘŁŃÓŚŹŻ][a-ząćęłńóśźż]+(?:-[A-ZĄĆĘŁŃÓŚŹŻ][a-ząćęłńóśźż]+)?)$', cleaned)
    if match:
        imie = match.group(1)
        nazwisko = match.group(2)
        # Validate - nazwisko should not be a common word
        if len(nazwisko) > 2 and nazwisko.lower() not in ['firma', 'usługi', 'handel', 'produkcja']:
            return (imie, nazwisko)

    # Try pattern: "NAZWISKO IMIĘ" at end (all caps)
    match = re.search(r'([A-ZĄĆĘŁŃÓŚŹŻ]{2,}(?:-[A-ZĄĆĘŁŃÓŚŹŻ]+)?)\s+([A-ZĄĆĘŁŃÓŚŹŻ]{2,}(?:-[A-ZĄĆĘŁŃÓŚŹŻ]+)?)$', cleaned)
    if match:
        # Could be NAZWISKO IMIĘ or IMIĘ NAZWISKO - hard to tell
        # Usually it's NAZWISKO IMIĘ in Polish business names
        word1 = match.group(1).title()
        word2 = match.group(2).title()
        # Heuristic: shorter word is usually first name
        if len(word1) <= len(word2):
            return (word1, word2)
        else:
            return (word2, word1)

    # Try pattern: starts with "Imię Nazwisko"
    match = re.match(r'^([A-ZĄĆĘŁŃÓŚŹŻ][a-ząćęłńóśźż]+)\s+([A-ZĄĆĘŁŃÓŚŹŻ][a-ząćęłńóśźż]+(?:-[A-ZĄĆĘŁŃÓŚŹŻ][a-ząćęłńóśźż]+)?)', cleaned)
    if match:
        imie = match.group(1)
        nazwisko = match.group(2)
        if len(nazwisko) > 2:
            return (imie, nazwisko)

    # Try pattern: whole name is just "Imię Nazwisko" (simple JDG)
    parts = cleaned.split()
    if len(parts) == 2:
        word1, word2 = parts
        if word1[0].isupper() and word2[0].isupper():
            return (word1.title(), word2.title())

    return None


def create_owner_record(company_name: str, nip: str = "") -> Optional[Dict[str, str]]:
    """
    Create a synthetic owner record from company name.

    Returns:
        Dict with owner data or None if cannot extract owner
    """
    owner = extract_owner_from_name(company_name)
    if not owner:
        return None

    imie, nazwisko = owner

    return {
        'TypRekordu': 'OWNER',
        'OwnerID': '1',
        'Imie': imie,
        'Nazwisko': nazwisko,
        'PESEL': '',
        'NIP_Wlasciciela': nip,
        'DataUrodzenia': '',
        'Ulica': '',
        'NrDomu': '',
        'NrLokalu': '',
        'Miejscowosc': '',
        'KodPocztowy': '',
        'Poczta': '',
        'Telefon': '',
        'Email': '',
        'KodTytuluUbezp': '051000',
        'UbezpEmerytalne': '1',
        'UbezpRentowe': '1',
        'UbezpChorobowe': '0',
        'UbezpZdrowotne': '1',
        'PodstawaEmerytalnoRentowa': '0',
        'PodstawaZdrowotna': '0',
        'Plec': '',
        'ImieOjca': '',
        'ImieMatki': '',
        'REGON': '',
        'Kraj': 'Polska',
        'Powiat': '',
        'Gmina': '',
        'SeriaNrDokumentu': '',
        'OrganWydajacy': '',
        'NrRachunku': '',
    }


if __name__ == '__main__':
    # Test extraction with generic example names
    test_names = [
        "Jan Kowalski Firma",
        "Usługi Budowlane Przykladowy Jan",
        "PRZYKLADOWA AGENCJA SP. Z O.O.",
        "Fundacja Przykładowa",
        "TESTMAX Sp. z o.o.",
        "F.H.P.U. TESTOWA Przykladowa Katarzyna",
    ]

    print("Testing owner extraction:\n")
    for name in test_names:
        result = extract_owner_from_name(name)
        if result:
            print(f"  {name}")
            print(f"    -> {result[0]} {result[1]}")
        else:
            print(f"  {name}")
            print(f"    -> [NOT EXTRACTED]")
        print()
