"""Read a policy PDF back into headings, paragraphs, lists and tables.

A PDF has no headings or tables in it, only pieces of text at positions on a
page. pypdf gives each piece with its font, size and position, and this module
works the structure out from those:

- heading: a bold line that starts with a section number ("5." or "5.3").
- new paragraph, list item or table row: the gap above the line is larger than
  the normal line spacing. Lines closer than that are one wrapped text.
- list item: the line starts with a separate "1." or "a." piece, or is
  indented with no marker. (Bullets are drawn as shapes, so pypdf never
  returns a bullet character; the indent is what is left of them.)
- table: starts at a row of bold cells and lasts while every piece lines up
  with one of its columns. A header repeated on the next page is dropped.

The page footer ("CA-EQ1 (01-26) ... Page 1 of 1") is taken out of the text and
used to check that this is the right document with no page missing.

The result is the text chunking.py cuts: "## 5. Water damage", "### 5.3 ...",
"1. item", "| cell | cell |".

Scanned PDFs hold pictures of text, not text. They need OCR first, and are
refused here instead of being indexed as empty documents.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from pypdf import PdfReader

# Line spacing is about 1.3 times the font size inside a paragraph, and 1.45
# or more between list items, paragraphs and table rows.
NEW_BLOCK_GAP = 1.4
SAME_LINE = 2.0  # points: pieces this close in height are on one line
SAME_COLUMN = 2.0  # points: how exactly a cell lines up with its column
INDENT = 5.0  # points right of the margin before a line counts as indented

_FOOTER = re.compile(r"^(CA-[A-Z]+\d+) \((\d\d-\d\d)\) .*Page (\d+) of (\d+)$")
_SECTION = re.compile(r"^(\d+(?:\.\d+)*)\.?\s+(\S.*)$")
_MARKER = re.compile(r"^(?:\d{1,2}|[a-z])\.$")


@dataclass(frozen=True)
class PdfText:
    code: str  # from the footer: CA-EQ1
    edition: str  # from the footer: 01-26
    pages: int
    body: str  # "## 1. What this endorsement does\n\n..."


@dataclass
class _Piece:
    x: float
    y: float
    size: float
    bold: bool
    text: str


@dataclass
class _Line:
    pieces: list[_Piece]
    gap: float | None  # distance to the line above; None at the top of a page

    @property
    def x(self) -> float:
        return self.pieces[0].x

    @property
    def text(self) -> str:
        return " ".join(p.text for p in self.pieces)

    @property
    def bold(self) -> bool:
        return all(p.bold for p in self.pieces)

    @property
    def starts_block(self) -> bool:
        return self.gap is None or self.gap > NEW_BLOCK_GAP * self.pieces[0].size


@dataclass
class _Block:
    kind: str  # heading, text, item, subitem, table
    text: str = ""
    columns: list[float] | None = None
    rows: list[list[str]] | None = None  # the first row is the header


def _page_lines(page) -> list[_Line]:
    pieces: list[_Piece] = []

    def visit(text, cm, tm, font, size):
        text = " ".join(text.split())
        if text:
            x = tm[4] * cm[0] + tm[5] * cm[2] + cm[4]
            y = tm[4] * cm[1] + tm[5] * cm[3] + cm[5]
            name = str((font or {}).get("/BaseFont", ""))
            pieces.append(_Piece(x, y, size * abs(tm[3] * cm[3]), "Bold" in name, text))

    page.extract_text(visitor_text=visit)

    # Table cells come out one cell at a time, so put the pieces in reading
    # order: top to bottom, then left to right.
    rows: list[list[_Piece]] = []
    for piece in sorted(pieces, key=lambda p: -p.y):
        if rows and rows[-1][0].y - piece.y <= SAME_LINE:
            rows[-1].append(piece)
        else:
            rows.append([piece])
    lines, above = [], None
    for row in rows:
        lines.append(_Line(sorted(row, key=lambda p: p.x), None if above is None else above - row[0].y))
        above = row[0].y
    return lines


def _join(first: str, second: str) -> str:
    """Undo a line break. "CA-" + "MV1" broke at the hyphen, so no space."""
    if not first or not second:
        return first or second
    return first + ("" if re.search(r"\w-$", first) else " ") + second


def _sentence_case(title: str) -> str:
    """"WHAT IS COVERED" -> "What is covered". Section titles are printed in
    capitals; the assistant quotes them in its answers. Codes keep theirs."""
    if not title.isupper():
        return title
    words = [w if re.search(r"\d", w) else w.lower() for w in title.split()]
    text = " ".join(words)
    text = text[0].upper() + text[1:]
    # "Section ii: liability" -> "Section II: Liability"
    return re.sub(r"^Section ([ivx]+): (\w)", lambda m: f"Section {m[1].upper()}: {m[2].upper()}", text)


def _column(piece: _Piece, columns: list[float]) -> int | None:
    return next((i for i, x in enumerate(columns) if abs(piece.x - x) <= SAME_COLUMN), None)


def _table_row(line: _Line, columns: list[float]) -> list[str] | None:
    """The line's text by column, or None if it isn't part of this table."""
    cells = [""] * len(columns)
    for piece in line.pieces:
        i = _column(piece, columns)
        if i is None:
            return None
        cells[i] = _join(cells[i], piece.text)
    return cells


def _blocks(lines: list[_Line]) -> list[_Block]:
    blocks: list[_Block] = []
    margin = 0.0
    repeated_header = False  # reading a table header that was printed again after a page break
    for line in lines:
        last = blocks[-1] if blocks else None
        section = _SECTION.match(line.text) if line.bold and len(line.pieces) == 1 else None

        # The company header, title and SAMPLE DOCUMENT box come before section 1.
        if last is None and not section:
            continue
        if section and line.starts_block:
            if last is None:
                margin = line.x
            number, title = section.groups()
            level, dot = ("###", "") if "." in number else ("##", ".")
            blocks.append(_Block("heading", f"{level} {number}{dot} {title}"))
            continue
        if last.kind == "heading" and line.bold and not line.starts_block:
            last.text = _join(last.text, line.text)  # a heading too long for one line
            continue

        if last.kind == "table":
            cells = _table_row(line, last.columns)
            if cells is not None:
                if line.gap is None and line.bold:
                    repeated_header = True
                elif line.starts_block:
                    repeated_header = False
                if repeated_header:
                    continue
                if line.starts_block:
                    last.rows.append(cells)
                else:
                    last.rows[-1] = [_join(a, b) for a, b in zip(last.rows[-1], cells)]
                continue
        if line.bold and len(line.pieces) > 1:
            blocks.append(_Block("table", columns=[p.x for p in line.pieces], rows=[[p.text for p in line.pieces]]))
            continue

        # At the top of a page there is no gap to measure: an unfinished
        # sentence goes on, anything else starts a new block.
        continues = not line.starts_block
        marker = len(line.pieces) > 1 and _MARKER.match(line.pieces[0].text)
        if line.gap is None and not marker:
            continues = not re.search(r"[.:!?][\"')]*$", last.text)
        if continues and last.kind in ("text", "item", "subitem"):
            last.text = _join(last.text, line.text)
        elif marker:
            kind = "item" if line.pieces[0].text[0].isdigit() else "subitem"
            blocks.append(_Block(kind, line.text))
        elif line.x > margin + INDENT:
            blocks.append(_Block("item", f"- {line.text}"))
        else:
            blocks.append(_Block("text", line.text))
    return blocks


def _markdown(blocks: list[_Block]) -> str:
    out: list[str] = []
    previous = None
    for block in blocks:
        in_list = block.kind in ("item", "subitem")
        if out and not (in_list and previous in ("item", "subitem")):
            out.append("")
        if block.kind == "heading":
            hashes, number, title = block.text.split(" ", 2)
            out.append(f"{hashes} {number} {_sentence_case(title)}")
        elif block.kind == "subitem":
            out.append(f"   {block.text}")
        elif block.kind == "table":
            header, *rows = block.rows
            out.append("| " + " | ".join(header) + " |")
            out.append("|" + "---|" * len(header))
            out.extend("| " + " | ".join(row) + " |" for row in rows)
        else:
            out.append(block.text)
        previous = block.kind
    return "\n".join(out) + "\n"


def read_pdf(path: Path) -> PdfText:
    reader = PdfReader(path)
    total = len(reader.pages)
    lines: list[_Line] = []
    found: set[tuple[str, str]] = set()
    for number, page in enumerate(reader.pages, start=1):
        page_lines = _page_lines(page)
        if not page_lines:
            raise ValueError(f"{path.name}: page {number} has no text. If it is a scan, run OCR on it first.")
        footer = _FOOTER.match(page_lines[-1].text)
        if not footer:
            raise ValueError(f"{path.name}: page {number} has no footer with the form code, edition and page number.")
        code, edition, printed, of = footer.groups()
        if (int(printed), int(of)) != (number, total):
            raise ValueError(
                f"{path.name}: page {number} of {total} is printed as page {printed} of {of}. "
                "Pages are missing or out of order."
            )
        found.add((code, edition))
        lines += page_lines[:-1]
    if len(found) != 1:
        raise ValueError(f"{path.name}: pages from different documents: {sorted(found)}")
    blocks = _blocks(lines)
    if not blocks:
        raise ValueError(f"{path.name}: no numbered section headings found.")
    code, edition = found.pop()
    return PdfText(code, edition, total, _markdown(blocks))
