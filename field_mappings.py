"""
Field and table mappings from R2P source tables to CDN Optima target tables.
"""

from decimal import Decimal
from datetime import datetime
from typing import Dict, Any, Optional, List


class FieldMapping:
    """A single field mapping between source and target columns."""
    def __init__(self, source_field: str, target_field: str, data_type: str, default_value: Any = None, transform_func=None):
        self.source_field = source_field
        self.target_field = target_field
        self.data_type = data_type
        self.default_value = default_value
        self.transform_func = transform_func


class TableMapping:
    """A complete mapping between a source table and a target table."""
    def __init__(self, source_table: str, target_table: str):
        self.source_table = source_table
        self.target_table = target_table
        self.mappings: Dict[str, FieldMapping] = {}
    
    def add_mapping(self, source_field: str, target_field: str, data_type: str, 
                    default_value: Any = None, transform_func=None):
        """Add a field mapping."""
        self.mappings[source_field] = FieldMapping(source_field, target_field, data_type, 
                                                   default_value, transform_func)
        return self
    
    def get_mapping(self, source_field: str) -> Optional[FieldMapping]:
        """Return the mapping for a given source field."""
        return self.mappings.get(source_field)
    
    def get_all_mappings(self) -> Dict[str, FieldMapping]:
        """Return all field mappings."""
        return self.mappings


INSURANCE_CODE_MAPPING = {
    "011000": 110,  # Employee - full insurance
    "041100": 411,  # Civil contract - on premises
    "041110": 411,  # Civil contract - on premises (with sickness)
    "300000": 110,  # Employee
}


def get_insurance_code(r2p_code: str) -> int:
    """Return the Optima insurance type ID for a given R2P code. Defaults to 110 (employee)."""
    return INSURANCE_CODE_MAPPING.get(r2p_code, 110)


def convert_value(value: Any, target_type: str) -> Any:
    """Convert a value to the specified SQL target type."""
    if value is None:
        return None
    
    try:
        if target_type.startswith("decimal"):
            return Decimal(str(value)) if value is not None else None
        elif target_type == "int":
            return int(value) if value is not None else None
        elif target_type == "tinyint":
            return int(value) if value is not None else 0
        elif target_type == "datetime":
            if isinstance(value, datetime):
                return value
            elif isinstance(value, str):
                return datetime.fromisoformat(value.replace('Z', '+00:00'))
            else:
                return None
        elif target_type.startswith("nvarchar"):
            return str(value) if value is not None else None
        else:
            return value
    except (ValueError, TypeError):
        return None


def map_boolean_to_tinyint(value: Any) -> int:
    """Map a boolean or Tak/Nie string to a tinyint (0 or 1)."""
    if value is None:
        return 0
    if isinstance(value, bool):
        return 1 if value else 0
    if isinstance(value, (int, float)):
        return 1 if value else 0
    if isinstance(value, str):
        norm = value.strip().lower()
        if norm in ('1', 't', 'tak', 'y', 'yes', 'true'):
            return 1
        if norm in ('0', 'n', 'nie', 'no', 'false'):
            return 0
    return 0


def map_date_to_datetime(value: Any) -> Optional[str]:
    """Map a date value to a SQL Server datetime string (YYYY-MM-DD HH:MM:SS)."""
    if value is None or value == '':
        return None
    if isinstance(value, datetime):
        return value.strftime('%Y-%m-%d %H:%M:%S')
    if isinstance(value, str):
        try:
            if 'T' in value:
                dt = datetime.fromisoformat(value.replace('Z', '+00:00'))
                return dt.strftime('%Y-%m-%d %H:%M:%S')
            elif len(value) == 10 and value[4] == '-' and value[7] == '-':
                return value + ' 00:00:00'
            else:
                dt = datetime.strptime(value, '%Y-%m-%d')
                return dt.strftime('%Y-%m-%d %H:%M:%S')
        except (ValueError, TypeError):
            return None
    return None


def create_npozlist_mapping() -> TableMapping:
    """Build the NPOZLIST (ZUS contributions, taxes) -> CDN.WypElementy mapping."""
    mapping = TableMapping("NPOZLIST", "CDN.WypElementy")
    
    mapping.add_mapping("podst_wym_er", "WPE_PodstEmer", "decimal(15,2)")
    mapping.add_mapping("podst_wym_cw", "WPE_PodstChor", "decimal(15,2)")
    mapping.add_mapping("podst_wym_zdr", "WPE_PodstZdrow", "decimal(15,2)")
    mapping.add_mapping("podst_fp", "WPE_PodstFP", "decimal(15,2)")
    mapping.add_mapping("podst_fgsp", "WPE_PodstFGSP", "decimal(15,2)")
    mapping.add_mapping("podst_fep", "WPE_PodstFEP", "decimal(15,2)")
    
    mapping.add_mapping("skl_prac_zus_e", "WPE_SklEmerPrac", "decimal(15,2)")
    mapping.add_mapping("skl_prac_zus_r", "WPE_SklRentPrac", "decimal(15,2)")
    mapping.add_mapping("skl_prac_zus_c", "WPE_SklChorPrac", "decimal(15,2)")
    
    mapping.add_mapping("skl_zakl_zus_e", "WPE_SklEmerFirma", "decimal(15,2)")
    mapping.add_mapping("skl_zakl_zus_r", "WPE_SklRentFirma", "decimal(15,2)")
    mapping.add_mapping("skl_zakl_zus_w", "WPE_SklWypadFirma", "decimal(15,2)")
    
    mapping.add_mapping("kasa_chor", "WPE_SklZdrowPrac", "decimal(15,2)")
    mapping.add_mapping("skl_fp", "WPE_SklFP", "decimal(15,2)")
    mapping.add_mapping("skl_fgsp", "WPE_SklFGSP", "decimal(15,2)")
    mapping.add_mapping("skl_fep", "WPE_SklFEP", "decimal(15,2)")
    
    mapping.add_mapping("podat_doch_nalicz", "WPE_ZalFis", "decimal(15,2)")
    mapping.add_mapping("ulga_podat", "WPE_Ulga", "decimal(15,2)")
    mapping.add_mapping("koszt_uzysk", "WPE_Koszty", "decimal(15,2)")
    
    mapping.add_mapping("ppk_prac_podst", "WPE_SklPPKPrac1", "decimal(15,2)")
    mapping.add_mapping("ppk_prac_dodat", "WPE_SklPPKPrac2", "decimal(15,2)")
    mapping.add_mapping("ppk_zakl_podst", "WPE_SklPPKFirma1", "decimal(15,2)")
    mapping.add_mapping("ppk_zakl_dodat", "WPE_SklPPKFirma2", "decimal(15,2)")
    
    return mapping


def create_umzlec_mapping() -> TableMapping:
    """Build the UMZLEC (civil contracts) -> CDN.PracEtaty mapping."""
    mapping = TableMapping("UMZLEC", "CDN.PracEtaty")
    
    mapping.add_mapping("kwota", "PRE_ETAStawka", "decimal(15,2)")
    
    mapping.add_mapping("kod_tytulu_ubezp", "PRE_UBZTyuId", "int", 
                       transform_func=get_insurance_code)
    
    mapping.add_mapping("zus_emer", "PRE_UBZJestEmerytal", "tinyint",
                       transform_func=map_boolean_to_tinyint)
    mapping.add_mapping("zus_rent", "PRE_UBZJestRentowe", "tinyint",
                       transform_func=map_boolean_to_tinyint)
    
    mapping.add_mapping("kasa_chorych", "PRE_UBZJestChorobowe", "tinyint",
                       transform_func=map_boolean_to_tinyint)
    
    mapping.add_mapping("dobrowolne_chorobowe", "PRE_UBZJestDobrChorobowe", "tinyint",
                       transform_func=map_boolean_to_tinyint)
    
    mapping.add_mapping("fundusz_pracy", "PRE_FPOd", "datetime",
                       transform_func=map_date_to_datetime)
    mapping.add_mapping("fgsp", "PRE_FGSPOd", "datetime",
                       transform_func=map_date_to_datetime)
    mapping.add_mapping("fep", "PRE_FEPOd", "datetime",
                       transform_func=map_date_to_datetime)
    
    return mapping


def create_ubezpiec_mapping() -> TableMapping:
    """Build the UBEZPIEC (insurance data) -> CDN.PracEtaty mapping."""
    mapping = TableMapping("UBEZPIEC", "CDN.PracEtaty")
    
    mapping.add_mapping("dobr_ubezp_emerytalne_od", "PRE_UBZJestDobrEmerytal", "tinyint",
                       transform_func=map_boolean_to_tinyint)
    mapping.add_mapping("dobr_ubezp_rentowe_od", "PRE_UBZJestDobrRentowe", "tinyint",
                       transform_func=map_boolean_to_tinyint)
    mapping.add_mapping("dobr_ubezp_chorobowe_od", "PRE_UBZJestDobrChorobowe", "tinyint",
                       transform_func=map_boolean_to_tinyint)
    mapping.add_mapping("dobr_ubezp_zdrowotne_od", "PRE_UBZJestDobrZdrow", "tinyint",
                       transform_func=map_boolean_to_tinyint)
    
    mapping.add_mapping("kwota_pierwszej_skladki", "PRE_UBZZdrowKwotaPierwSkl", "decimal(15,2)")
    
    return mapping


def create_zusubezp_mapping() -> TableMapping:
    """Build the ZUSUBEZP (ZUS registrations) -> CDN.PracEtaty mapping."""
    mapping = TableMapping("ZUSUBEZP", "CDN.PracEtaty")
    
    mapping.add_mapping("kod_ubezp", "PRE_UBZTyuId", "int",
                       transform_func=get_insurance_code)
    
    mapping.add_mapping("data_rejestr", "PRE_UBZZusOd", "datetime",
                       transform_func=map_date_to_datetime)
    
    
    return mapping


def create_rachunki_mapping() -> TableMapping:
    """Build the RACHUNKI (bank accounts) -> CDN.PracEtaty mapping."""
    mapping = TableMapping("RACHUNKI", "CDN.PracEtaty")
    
    mapping.add_mapping("nr_rachunku_1", "PRE_RachunekNr", "nvarchar(51)")
    mapping.add_mapping("nr_rachunku_2", "PRE_RachunekNrMikro", "nvarchar(51)")
    
    mapping.add_mapping("bank1_id", "PRE_BnaId", "int")
    mapping.add_mapping("bank2_id", "PRE_BnaIdMikro", "int")
    
    mapping.add_mapping(None, "PRE_WypNaKonto", "tinyint", default_value=1)
    
    return mapping


def get_all_mappings() -> Dict[str, TableMapping]:
    """Return all available mappings keyed by source table name."""
    return {
        "NPOZLIST": create_npozlist_mapping(),
        "UMZLEC": create_umzlec_mapping(),
        "UBEZPIEC": create_ubezpiec_mapping(),
        "ZUSUBEZP": create_zusubezp_mapping(),
        "RACHUNKI": create_rachunki_mapping(),
    }


def transform_record(source_record: Dict[str, Any], mapping: TableMapping) -> Dict[str, Any]:
    """Transform a source record to the target format using a TableMapping."""
    result = {}
    
    for field_name, field_mapping in mapping.get_all_mappings().items():
        if field_mapping.source_field is None:
            if field_mapping.default_value is not None:
                result[field_mapping.target_field] = field_mapping.default_value
            continue
        
        value = source_record.get(field_mapping.source_field)
        
        if field_mapping.transform_func and value is not None:
            value = field_mapping.transform_func(value)
        
        if value is None and field_mapping.default_value is not None:
            value = field_mapping.default_value
        
        if value is not None:
            value = convert_value(value, field_mapping.data_type)
        
        result[field_mapping.target_field] = value
    
    return result


def get_mapping_for_table(source_table: str) -> Optional[TableMapping]:
    """Return the TableMapping for the given source table name, or None if not found."""
    all_mappings = get_all_mappings()
    return all_mappings.get(source_table.upper())


__all__ = [
    'FieldMapping',
    'TableMapping',
    'INSURANCE_CODE_MAPPING',
    'get_insurance_code',
    'create_npozlist_mapping',
    'create_umzlec_mapping',
    'create_ubezpiec_mapping',
    'create_zusubezp_mapping',
    'create_rachunki_mapping',
    'convert_value',
    'map_boolean_to_tinyint',
    'map_date_to_datetime',
    'get_all_mappings',
    'transform_record',
    'get_mapping_for_table',
]