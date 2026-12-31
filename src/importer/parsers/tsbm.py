"""TSBM groups separately defined homonyms under one source anchor."""

from collections.abc import Iterator

from src.importer.parsers.content import Entry, add_content, header, paragraphs
from src.importer.parsers.html import Node, clean
from src.modules.dictionaries.dto import Article


def parse(root: Node, abbreviations: dict[str, str]) -> Iterator[Article]:
    entry: Entry | None = None
    anchor = ""
    index = 0
    phrases = False
    headings: list[str] = []
    for node in paragraphs(root):
        if entry is None or node.has_class("ms-0"):
            if entry:
                yield entry.article("tsbm")
            entry = header(node, abbreviations, inline=False)
            index += 1
            if index == 1:
                anchor = entry.locator
            else:
                entry.locator = f"{anchor}#{index}"
            phrases = False
            continue
        text = clean(node.text())
        if text == "•••":
            phrases = True
        elif node.has_class("ms-4"):
            if text.startswith("["):
                entry.current().notes.append(text)
            else:
                headings.append(text)
        elif phrases:
            entry.phrases.append(text)
        elif text:
            add_content(entry, node, abbreviations, tsbm=True)
            if headings:
                entry.current().notes.extend(headings)
                headings.clear()
    if entry is None or headings:
        raise ValueError("Incomplete TSBM article")
    yield entry.article("tsbm")
