"""Read one local slouniki record at a time, including loose text in Klyshka."""

from collections.abc import Iterator
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path

SUPERSCRIPTS = "⁰¹²³⁴⁵⁶⁷⁸⁹"
_TO_SUPER = str.maketrans("0123456789", SUPERSCRIPTS)


def clean(text: str) -> str:
    return " ".join(text.replace("\u200b", "").split())


@dataclass(slots=True)
class Node:
    tag: str
    attrs: dict[str, str | None] = field(default_factory=dict)
    children: list[Node | str] = field(default_factory=list)

    def has_class(self, name: str) -> bool:
        return name in (self.attrs.get("class") or "").split()

    def text(self) -> str:
        text = "".join(child if isinstance(child, str) else child.text() for child in self.children)
        if self.tag in {"td", "th", "tr"}:
            return f" {text} "
        if self.tag == "sup":
            return text.translate(_TO_SUPER)
        if self.tag == "u" and len(text) == 1 and text.isalpha():
            # Klyshka marks the stressed vowel with an underline.
            return text + "\u0301"
        return text


class _Reader(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.stack = [Node("root")]
        self.ready: list[Node] = []
        self.count = 0

    def finish_block(self) -> None:
        root = self.stack[0]
        if not root.children:
            raise ValueError(f"Empty dictionary block {self.count + 1}")
        self.ready.append(root)
        self.count += 1
        self.stack = [Node("root")]

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in {"html", "head", "body", "highlight"}:
            return
        if tag == "hr":
            self.finish_block()
            return
        if tag == "p":
            # TSB(L)M occasionally omits </p>, e.g. the last phrase of сло́ва.
            del self.stack[1:]
        elif tag == "br":
            self.stack[-1].children.append("\n")
            return
        elif tag == "style":
            if self.count or self.stack[0].children:
                raise ValueError("Unexpected style inside dictionary")
        elif tag not in {
            "b",
            "strong",
            "i",
            "span",
            "sup",
            "sub",
            "u",
            "v-abbr",
            "v-ex",
            "ins",
            "del",
            "table",
            "tr",
            "td",
            "th",
            "tbody",
        }:
            raise ValueError(f"Unsupported dictionary tag <{tag}> in block {self.count + 1}")
        node = Node(tag, dict(attrs))
        if tag not in {"del", "style"}:
            self.stack[-1].children.append(node)
        self.stack.append(node)

    def handle_endtag(self, tag: str) -> None:
        for index in range(len(self.stack) - 1, 0, -1):
            if self.stack[index].tag == tag:
                del self.stack[index:]
                return

    def handle_data(self, data: str) -> None:
        if len(self.stack) > 1 or data.strip() or self.stack[0].children:
            self.stack[-1].children.append(data)


def blocks(path: Path) -> Iterator[Node]:
    reader = _Reader()
    with path.open(encoding="utf-8-sig") as stream:
        while chunk := stream.read(65536):
            reader.feed(chunk)
            yield from reader.ready
            reader.ready.clear()
    reader.close()
    if reader.stack[0].children:
        reader.finish_block()
    if not reader.count:
        raise ValueError(f"No dictionary articles in {path}")
    yield from reader.ready
