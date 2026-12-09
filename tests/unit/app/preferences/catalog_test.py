import ast
from pathlib import Path

import app.preferences.catalog as catalog_module
from app.preferences.catalog import STACK_ALIASES, STACK_CATALOG, normalize_stack_term

EXPECTED_CORE_SLUGS = frozenset(
    {
        "python",
        "go",
        "typescript",
        "javascript",
        "java",
        "kotlin",
        "swift",
        "rust",
        "csharp",
        "php",
        "ruby",
        "node",
        "react",
        "vue",
        "angular",
        "django",
        "fastapi",
        "spring",
        "rails",
        "flutter",
        "postgresql",
        "mysql",
        "sql",
        "aws",
        "gcp",
        "azure",
        "docker",
        "kubernetes",
        "terraform",
        "graphql",
        "linux",
    }
)


def test_stack_catalog_contains_expected_core_technologies_and_is_clean() -> None:
    assert EXPECTED_CORE_SLUGS.issubset(STACK_CATALOG)
    assert 25 <= len(STACK_CATALOG) <= 40
    for slug in STACK_CATALOG:
        assert slug == slug.strip().lower()
        assert slug


def test_stack_aliases_point_to_catalog_entries() -> None:
    assert STACK_ALIASES["golang"] == "go"
    assert STACK_ALIASES["ts"] == "typescript"
    assert STACK_ALIASES["js"] == "javascript"
    assert STACK_ALIASES["node.js"] == "node"
    assert STACK_ALIASES["postgres"] == "postgresql"
    assert STACK_ALIASES["k8s"] == "kubernetes"
    assert STACK_ALIASES["py"] == "python"

    for alias, target in STACK_ALIASES.items():
        assert alias == alias.strip().lower()
        assert target in STACK_CATALOG


def test_normalize_stack_term_resolves_canonical_and_aliases() -> None:
    assert normalize_stack_term("python") == "python"
    assert normalize_stack_term("  Python \n") == "python"
    assert normalize_stack_term("PY") == "python"
    assert normalize_stack_term("golang") == "go"
    assert normalize_stack_term("TS") == "typescript"
    assert normalize_stack_term("js") == "javascript"
    assert normalize_stack_term("Node.JS") == "node"
    assert normalize_stack_term("postgres") == "postgresql"
    assert normalize_stack_term(" k8s ") == "kubernetes"
    assert normalize_stack_term("C#") == "csharp"


def test_normalize_stack_term_returns_none_for_unknown_or_empty() -> None:
    assert normalize_stack_term("") is None
    assert normalize_stack_term("   ") is None
    assert normalize_stack_term("cobol") is None
    assert normalize_stack_term("unknown-framework") is None


def test_catalog_does_not_import_framework_libraries() -> None:
    assert catalog_module.__file__ is not None
    tree = ast.parse(Path(catalog_module.__file__).read_text(encoding="utf-8"))
    imported: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom) and node.module is not None:
            imported.add(node.module.split(".")[0])
    for forbidden in ("fastapi", "pydantic", "sqlalchemy", "random"):
        assert forbidden not in imported
