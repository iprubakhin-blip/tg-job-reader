import re

TOKEN_RE = re.compile(r"[^\s\x00-\x1f]+", re.UNICODE)


def fts_quote(value: str) -> str:
    cleaned = " ".join(TOKEN_RE.findall(value.strip()))
    if not cleaned:
        raise ValueError("Search terms cannot be empty")
    return '"' + cleaned.replace('"', '""') + '"'


def build_fts_expression(
    query: str | None,
    keywords_any: list[str],
    keywords_all: list[str],
    phrases: list[str],
) -> str | None:
    clauses: list[str] = []
    if query:
        tokens = [fts_quote(token) for token in TOKEN_RE.findall(query)]
        if tokens:
            clauses.append(" AND ".join(tokens))
    if keywords_any:
        clauses.append("(" + " OR ".join(fts_quote(item) for item in keywords_any) + ")")
    clauses.extend(fts_quote(item) for item in keywords_all)
    clauses.extend(fts_quote(item) for item in phrases)
    return " AND ".join(clauses) if clauses else None
