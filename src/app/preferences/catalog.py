from collections.abc import Mapping
from types import MappingProxyType

STACK_CATALOG: frozenset[str] = frozenset(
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
        "dart",
        "nextjs",
        "postgresql",
        "mysql",
        "redis",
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

STACK_ALIASES: Mapping[str, str] = MappingProxyType(
    {
        "py": "python",
        "python3": "python",
        "golang": "go",
        "ts": "typescript",
        "js": "javascript",
        "c#": "csharp",
        "c-sharp": "csharp",
        "rb": "ruby",
        "node.js": "node",
        "nodejs": "node",
        "reactjs": "react",
        "react.js": "react",
        "vuejs": "vue",
        "vue.js": "vue",
        "angularjs": "angular",
        "angular.js": "angular",
        "spring-boot": "spring",
        "springboot": "spring",
        "ruby-on-rails": "rails",
        "ruby on rails": "rails",
        "ror": "rails",
        "next": "nextjs",
        "next.js": "nextjs",
        "postgres": "postgresql",
        "psql": "postgresql",
        "pg": "postgresql",
        "amazon-web-services": "aws",
        "google-cloud": "gcp",
        "google-cloud-platform": "gcp",
        "k8s": "kubernetes",
        "kube": "kubernetes",
        "tf": "terraform",
        "gql": "graphql",
    }
)


def normalize_stack_term(term: str) -> str | None:
    """Return the canonical stack slug for term or an alias, or None if unknown."""
    cleaned = term.strip().lower()
    if not cleaned:
        return None
    if cleaned in STACK_ALIASES:
        return STACK_ALIASES[cleaned]
    if cleaned in STACK_CATALOG:
        return cleaned
    return None
