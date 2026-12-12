import ast
from pathlib import Path

import app.preferences.countries as countries_module
from app.preferences.countries import (
    COUNTRY_CODES,
    COUNTRY_NAMES,
    ISO_COUNTRIES,
    lookup_country_code,
    resolve_country_name,
)


def test_iso_countries_contains_expected_codes_and_clean_format() -> None:
    assert len(ISO_COUNTRIES) == 249
    assert frozenset(ISO_COUNTRIES) == COUNTRY_CODES
    for code, name in ISO_COUNTRIES.items():
        assert len(code) == 2
        assert code.isalpha()
        assert code.isupper()
        assert name == name.strip()
        assert name

    for expected in ("AR", "BR", "CA", "DE", "ES", "FR", "GB", "JP", "MX", "US"):
        assert expected in COUNTRY_CODES


def test_country_names_map_to_valid_iso_codes() -> None:
    assert COUNTRY_NAMES["united states"] == "US"
    assert COUNTRY_NAMES["usa"] == "US"
    assert COUNTRY_NAMES["us"] == "US"
    assert COUNTRY_NAMES["germany"] == "DE"
    assert COUNTRY_NAMES["united kingdom"] == "GB"
    assert COUNTRY_NAMES["uk"] == "GB"
    assert COUNTRY_NAMES["argentina"] == "AR"

    for name, code in COUNTRY_NAMES.items():
        assert name == " ".join(name.strip().lower().split())
        assert code in COUNTRY_CODES


def test_lookup_country_code_normalizes_and_rejects_unknown() -> None:
    assert lookup_country_code("ar") == "AR"
    assert lookup_country_code("  us ") == "US"
    assert lookup_country_code("DE") == "DE"
    assert lookup_country_code("") is None
    assert lookup_country_code("   ") is None
    assert lookup_country_code("XX") is None
    assert lookup_country_code("USA") is None
    assert lookup_country_code("12") is None


def test_resolve_country_name_resolves_names_aliases_and_uppercase_codes() -> None:
    assert resolve_country_name("United States") == "US"
    assert resolve_country_name("  united states ") == "US"
    assert resolve_country_name("USA") == "US"
    assert resolve_country_name("us") == "US"
    assert resolve_country_name("Germany") == "DE"
    assert resolve_country_name("DE") == "DE"
    assert resolve_country_name("uk") == "GB"
    assert resolve_country_name("Wakanda") is None
    assert resolve_country_name("in") is None
    assert resolve_country_name("") is None


def test_countries_module_does_not_import_framework_libraries() -> None:
    assert countries_module.__file__ is not None
    tree = ast.parse(Path(countries_module.__file__).read_text(encoding="utf-8"))
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module is not None:
            imported.add(node.module.split(".")[0])
    for forbidden in ("fastapi", "pydantic", "sqlalchemy", "random"):
        assert forbidden not in imported
