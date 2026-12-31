"""Cut a document into chunks: one per numbered section.

How the cut works:
1. Follow the document's own structure. Every "### 5.3 ..." subsection is one
   chunk. A "## 5." section with no subsections is one chunk, and the text
   between "## 5." and its first "### 5.1" is a chunk of its own.
   A section is the unit people cite ("Section 5.3"), and it is the unit the
   wording was written to be read in, so a chunk never starts mid-thought.
2. Put a breadcrumb at the top of every chunk:
   "Sample Homeowners Policy: Comprehensive Form (CA-HO5, edition 07-26) > 5. Water damage > 5.3 Continuous or repeated leakage".
   "We do not cover damage caused by water..." means nothing without knowing
   which form, which edition and which section it came from. The breadcrumb
   is embedded with the text, and keyword search weights it highest.
3. Split only what is too long for the model. bge-small reads 512 tokens and
   silently ignores the rest, so a section over MAX_TOKENS is split at
   paragraph breaks, never inside a table or a list item. A table that is
   too long on its own is split by rows, and each part repeats the header
   row. Every part keeps the breadcrumb and says "part 2 of 4".
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Callable
from dataclasses import dataclass

from claims_assistant.rag.documents import Document, doc_key

# The model reads 512 tokens. Stop at 400, so the breadcrumb and the model's
# own start/end tokens always fit, and a chunk stays about one idea.
MAX_TOKENS = 400

SEPARATOR = " > "

_HEADING = re.compile(r"^(#{2,3})\s+(.*\S)\s*$")
_NUMBERED = re.compile(r"^(\d+(?:\.\d+)*)\.?\s+(.*)$")


@dataclass(frozen=True)
class Chunk:
    doc_code: str
    edition: str
    doc_type: str
    doc_name: str
    section: str  # "5.3"; "3" for a section's intro
    heading: str  # "Continuous or repeated leakage"
    part: int
    parts: int
    breadcrumb: str
    body: str
    token_count: int

    @property
    def doc_key(self) -> str:
        return doc_key(self.doc_code, self.edition)

    @property
    def key(self) -> tuple[str, str, str, int]:
        return (self.doc_code, self.edition, self.section, self.part)

    @property
    def text(self) -> str:
        """What gets embedded: the breadcrumb, then the section's own words."""
        return f"{self.breadcrumb}\n\n{self.body}"

    @property
    def content_hash(self) -> str:
        """Changes when the wording (or where it sits) changes; the ingest
        re-embeds only chunks whose hash changed."""
        return hashlib.sha256(self.text.encode("utf-8")).hexdigest()

    @property
    def citation(self) -> str:
        """How the assistant cites it: "CA-HO5 edition 07-26, Section 5.3 Continuous or repeated leakage"."""
        where = f"Section {self.section} {self.heading}" if self.doc_type != "declarations" else self.heading
        part = f" (part {self.part} of {self.parts})" if self.parts > 1 else ""
        return f"{self.doc_code} edition {self.edition}, {where}{part}"


def estimate_tokens(text: str) -> int:
    """Rough count for tests: words and punctuation marks. The ingest uses the
    model's real tokenizer instead (embeddings.FastEmbedder.count_tokens)."""
    return len(re.findall(r"\w+|[^\w\s]", text)) + 2


@dataclass
class _Section:
    number: str
    heading: str
    trail: list[str]  # headings above and including this one
    lines: list[str]


def _split_heading(title: str) -> tuple[str, str]:
    """"5.3 Continuous or repeated leakage" -> ("5.3", "Continuous or repeated leakage")."""
    match = _NUMBERED.match(title)
    if match:
        return match.group(1), match.group(2)
    slug = re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")
    return slug, title


def _sections(body: str) -> list[_Section]:
    """Walk the headings. Text before the first "##" (the title and the
    SAMPLE DOCUMENT line) is not part of any section and is dropped."""
    sections: list[_Section] = []
    current: _Section | None = None
    h2: str | None = None
    for line in body.splitlines():
        match = _HEADING.match(line)
        if match:
            level, title = len(match.group(1)), match.group(2)
            number, heading = _split_heading(title)
            if level == 2:
                h2 = title
                current = _Section(number, heading, [title], [])
            else:
                current = _Section(number, heading, [h2, title] if h2 else [title], [])
            sections.append(current)
        elif current is not None:
            current.lines.append(line)
    return [s for s in sections if "\n".join(s.lines).strip()]


def _blocks(lines: list[str]) -> list[str]:
    """Paragraphs, with each table and each list kept whole."""
    blocks: list[list[str]] = []
    kind = None
    for line in lines:
        if not line.strip():
            kind = None
            continue
        if line.lstrip().startswith("|"):
            this = "table"
        elif re.match(r"^\s*(\d+\.|[-*])\s", line) or (kind == "list" and line.startswith("   ")):
            this = "list"
        else:
            this = "text"
        if kind is not None and this == kind and this in ("table", "list"):
            blocks[-1].append(line)
        elif kind == "text" and this == "text":
            blocks[-1].append(line)
        else:
            blocks.append([line])
        kind = this
    return ["\n".join(b) for b in blocks]


def _split_block(block: str, fits: Callable[[str], bool]) -> list[str]:
    """Split a block that is too long on its own."""
    lines = block.splitlines()
    if lines[0].lstrip().startswith("|") and len(lines) > 2:
        # A table: split by rows, repeating the header and divider rows.
        header, rows = lines[:2], lines[2:]
        pieces, current = [], []
        for row in rows:
            if current and not fits("\n".join(header + current + [row])):
                pieces.append("\n".join(header + current))
                current = []
            current.append(row)
        pieces.append("\n".join(header + current))
        return pieces
    if re.match(r"^(\d+\.|[-*])\s", lines[0]):
        # A list: split between top-level items, so a step keeps its sub-steps.
        units: list[str] = []
        for line in lines:
            if units and line.startswith((" ", "\t")):
                units[-1] += "\n" + line
            else:
                units.append(line)
        if any(not fits(u) for u in units):  # one item alone is too long
            units = lines
    elif len(lines) > 1:
        units = lines
    else:
        units = re.split(r"(?<=[.!?])\s+", block)
    pieces, current = [], []
    for unit in units:
        if current and not fits("\n".join(current + [unit])):
            pieces.append("\n".join(current))
            current = []
        current.append(unit)
    pieces.append("\n".join(current))
    return pieces


def chunk_document(
    doc: Document,
    count_tokens: Callable[[str], int] = estimate_tokens,
    max_tokens: int = MAX_TOKENS,
) -> list[Chunk]:
    chunks: list[Chunk] = []
    title = f"{doc.name} ({doc.code}, edition {doc.edition})"
    for section in _sections(doc.body):
        breadcrumb = SEPARATOR.join([title, *section.trail])
        # Leave room for " (part 10 of 10)" in the breadcrumb of a split section.
        def fits(body: str) -> bool:
            return count_tokens(f"{breadcrumb} (part 10 of 10)\n\n{body}") <= max_tokens

        body = "\n\n".join(_blocks(section.lines))
        if fits(body):
            pieces = [body]
        else:
            pieces, current = [], []
            for block in _blocks(section.lines):
                for piece in [block] if fits(block) else _split_block(block, fits):
                    if current and not fits("\n\n".join(current + [piece])):
                        # A lead-in ("To decide ... :") goes with what it introduces.
                        lead_in = len(current) > 1 and current[-1].rstrip().endswith(":")
                        carry = [current.pop()] if lead_in and fits(current[-1] + "\n\n" + piece) else []
                        pieces.append("\n\n".join(current))
                        current = carry
                    current.append(piece)
            pieces.append("\n\n".join(current))

        for i, piece in enumerate(pieces, start=1):
            crumb = breadcrumb if len(pieces) == 1 else f"{breadcrumb} (part {i} of {len(pieces)})"
            chunks.append(
                Chunk(
                    doc_code=doc.code,
                    edition=doc.edition,
                    doc_type=doc.doc_type,
                    doc_name=doc.name,
                    section=section.number,
                    heading=section.heading,
                    part=i,
                    parts=len(pieces),
                    breadcrumb=crumb,
                    body=piece,
                    token_count=count_tokens(f"{crumb}\n\n{piece}"),
                )
            )
    return chunks
