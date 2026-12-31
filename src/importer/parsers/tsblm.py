"""TSBLM has inline cross-references and separate paragraphs for examples."""

from collections.abc import Iterator

from src.importer.parsers.content import Entry, add_content, header, paragraphs
from src.importer.parsers.html import Node, clean
from src.modules.dictionaries.dto import Article


def _starts_article(node: Node) -> bool:
    # Blocks 8713 and 27483 have no <hr> before the next cross-reference.
    # A tagged word within a numbered definition or related form is not a header.
    if node.tag != "p" or node.attrs.get("class"):
        return False
    for child in node.children:
        if isinstance(child, Node):
            return child.has_class("hw")
        if child.strip():
            return False
    return False


def parse(root: Node, abbreviations: dict[str, str]) -> Iterator[Article]:
    entry: Entry | None = None
    section = "definitions"
    for node in paragraphs(root):
        text = clean(node.text())
        if not text:
            continue
        if entry is None or _starts_article(node):
            if entry:
                yield entry.article("tsblm2022")
            entry = header(node, abbreviations, inline=True)
            section = "definitions"
        elif text in {"○", "◊"}:
            section = "phrases"
        elif text.startswith("||") or node.tag == "table":
            section = "related"
            if value := text.removeprefix("||").strip():
                entry.related.append(value)
        elif section == "related" and not text.partition(".")[0].isdigit():
            # A related form's declension or example can continue in the next p.
            if entry.related:
                entry.related[-1] += " " + text
            else:
                entry.related.append(text)
        elif any(isinstance(c, Node) and c.has_class("phr") for c in node.children):
            section = "phrases"
            entry.phrases.append(text)
        elif section == "phrases":
            if entry.phrases and (node.has_class("ms-4") or node.has_class("ms-3")):
                entry.phrases[-1] += " " + text
            else:
                entry.phrases.append(text)
        else:
            # A related form can also occur between numbered definitions.
            section = "definitions"
            add_content(entry, node, abbreviations, tsbm=False)
    if entry is None:
        raise ValueError("Expected a TSBLM article")
    yield entry.article("tsblm2022")
