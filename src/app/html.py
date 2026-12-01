import re
from html.parser import HTMLParser

_BLOCK_HTML_TAGS = frozenset(
    {
        "p",
        "div",
        "br",
        "li",
        "tr",
        "h1",
        "h2",
        "h3",
        "h4",
        "h5",
        "h6",
        "blockquote",
        "section",
        "article",
        "header",
        "footer",
    }
)
_IGNORED_HTML_TAGS = frozenset({"script", "style"})


class _HTMLTextExtractor(HTMLParser):
    """Extract readable plain text from an HTML fragment without script/style noise."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._ignore_depth = 0
        self._parts: list[str] = []

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        _ = attrs
        lowered = tag.lower()
        if lowered in _IGNORED_HTML_TAGS:
            self._ignore_depth += 1
        elif lowered in _BLOCK_HTML_TAGS and self._ignore_depth == 0:
            self._parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        lowered = tag.lower()
        if lowered in _IGNORED_HTML_TAGS and self._ignore_depth > 0:
            self._ignore_depth -= 1
        elif lowered in _BLOCK_HTML_TAGS and self._ignore_depth == 0:
            self._parts.append("\n")

    def handle_data(self, data: str) -> None:
        if self._ignore_depth == 0:
            self._parts.append(data)

    def extract_text(self) -> str:
        raw_lines = "".join(self._parts).splitlines()
        cleaned: list[str] = []
        for line in raw_lines:
            normalized = re.sub(r"[ \t]+", " ", line).strip()
            if normalized:
                cleaned.append(normalized)
        return "\n".join(cleaned)


def strip_html_tags(html_content: str) -> str:
    """Convert an HTML fragment into trimmed plain text lines."""
    extractor = _HTMLTextExtractor()
    extractor.feed(html_content)
    extractor.close()
    return extractor.extract_text()
