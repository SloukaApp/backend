"""Keep synonym sets symmetric, with one entry for every searchable spelling."""

import re

from src.importer.parsers.html import Node, clean
from src.modules.dictionaries.dto import Article, Synonym
from src.modules.dictionaries.normalization import lookup_key

_NUMBER = re.compile(r"(?:^|\n)\s*\d+\.\s+")
_CONTEXT = re.compile(r" / ([^:]+): (?:□ )?|□")
_MEMBER = re.compile(r"([^,;()\[\]]+?)(?:\s*[\[(]([^()\[\]]+)[\])])?(?:,|$)")


def _members(text: str, context: str | None) -> list[Synonym]:
    result: list[Synonym] = []
    pos = 0
    while pos < len(text):
        match = _MEMBER.match(text, pos)
        if not match or not (spelling := match[1].strip()):
            raise ValueError(f"Malformed synonym near {text[pos:]!r}")
        label = ", ".join(part for part in (context, match[2]) if part)
        result.append(Synonym(spelling=spelling, label=label or None))
        pos = match.end()
    return result


def parse(root: Node) -> Article:
    head = next((c for c in root.children if isinstance(c, Node) and c.has_class("hw")), None)
    if not head or not (lemma := clean(head.text())):
        raise ValueError("Missing Klyshka headword")
    groups: list[tuple[Synonym, ...]] = []
    rows = _NUMBER.split(root.text().strip())
    if len(rows) > 1 and rows.pop(0).rstrip(", ") != lemma:
        raise ValueError(f"Unexpected text before numbered groups for {lemma}")
    for row in rows:
        # Three source labels have an opening slash in place of '('.
        row = re.sub(r" / ([^/:()]+\.)\)", r" (\1)", clean(row))
        # One entry puts a comma immediately before its register label.
        sections = _CONTEXT.split(row.replace(", (", " ("))
        primary: Synonym | None = None
        old_count = len(groups)
        # The square resets the context unless a label directly introduces the phrases.
        for i in range(0, len(sections), 2):
            context = sections[i - 1] if i else None
            for run in sections[i].split(";"):
                members = _members(run.strip(), context)
                if primary is None:
                    if not members or lookup_key(members[0].spelling) != lookup_key(lemma):
                        raise ValueError(f"Expected {lemma} at the start of a synonym group")
                    primary = members.pop(0)
                if members:
                    groups.append((primary, *members))
        if len(groups) == old_count:
            raise ValueError(f"No synonyms for {lemma}")
    return Article(
        source="klyshka",
        locator=head.attrs.get("id") or lemma,
        lemma=lemma,
        synonyms=tuple(groups),
    )
