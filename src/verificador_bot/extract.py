"""Convert the approved-candidates PDFs into a plain TXT file.

One-off tool. The bot reads the generated TXT at runtime and never
parses PDFs itself. Run with:

    python -m verificador_bot.extract [pdf_dir] [out]
"""

import argparse
import re
import sys
from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

import pdfplumber

DNI_PATTERN = re.compile(r"\*+\d{4}\*+")
SCORE_PATTERN = re.compile(r"\d+(,\d+)?")
COMMA_SPACING_PATTERN = re.compile(r"\s+,")
LINE_TOLERANCE = 2.0
HEADER_MARKERS = (
    "MINISTERIO",
    "COMISIÓN PERMANENTE",
    "TRANSFORMACIÓN DIGITAL",
    "FUNCIÓN PÚBLICA",
    "PRUEBAS SELECTIVAS",
    "RELACIÓN NOMINATIVA",
    "ORDENADA",
    "ALFABÉTICAMENTE",
    "ACCESO:",
    "D.N.I.",
    "INSTITUTO NACIONAL",
    "ADMINISTRACIÓN PÚBLICA",
    "SELECCIÓN",
    "CONV:",
    "Página",
    "____",
)


@dataclass(slots=True, frozen=True)
class Word:
    """Positioned word extracted from a PDF page.

    Attributes:
        text: Word text as printed in the PDF.
        x0: Horizontal coordinate of the left edge.
        top: Vertical coordinate of the top edge.
    """

    text: str
    x0: float
    top: float


def _to_number(value: object) -> float:
    """Return a numeric coordinate value as a float.

    Args:
        value: Raw coordinate value from a pdfplumber word.

    Returns:
        The coordinate as a float.

    Raises:
        TypeError: If the value is not a number.
    """
    if isinstance(value, bool) or not isinstance(value, int | float):
        msg = f"Expected a numeric coordinate, got {value!r}"
        raise TypeError(msg)
    return float(value)


def _to_word(raw: dict[str, object]) -> Word:
    """Convert a pdfplumber word dictionary into a Word.

    Args:
        raw: Word dictionary returned by pdfplumber.

    Returns:
        The typed Word holding the text and coordinates.
    """
    return Word(
        text=str(raw["text"]),
        x0=_to_number(raw["x0"]),
        top=_to_number(raw["top"]),
    )


def _group_lines(words: list[Word]) -> list[list[str]]:
    """Group words into text lines ordered from top to bottom.

    Args:
        words: Words belonging to a single column of a page.

    Returns:
        Lists of word texts, one list per visual line.
    """
    ordered = sorted(words, key=lambda word: (word.top, word.x0))
    lines: list[tuple[float, list[Word]]] = []
    for word in ordered:
        if lines and word.top - lines[-1][0] <= LINE_TOLERANCE:
            lines[-1][1].append(word)
        else:
            lines.append((word.top, [word]))
    return [
        [word.text for word in sorted(line, key=lambda w: w.x0)]
        for _, line in lines
    ]


def _page_lines(path: Path) -> list[list[str]]:
    """Read every text line of a PDF in reading order.

    Each page is read left column first, then right column.

    Args:
        path: Path to the PDF file.

    Returns:
        Text lines, each one a list of word texts.
    """
    lines: list[list[str]] = []
    with pdfplumber.open(path) as pdf:
        for page in pdf.pages:
            middle = float(page.width) / 2
            raws: list[dict[str, object]] = page.extract_words()
            words = [_to_word(raw) for raw in raws]
            left = [word for word in words if word.x0 < middle]
            right = [word for word in words if word.x0 >= middle]
            lines.extend(_group_lines(left))
            lines.extend(_group_lines(right))
    return lines


def _is_header(tokens: list[str]) -> bool:
    """Check whether a line belongs to the page header or footer.

    Args:
        tokens: Word texts of the line.

    Returns:
        True if the line contains a known header or footer marker.
    """
    text = " ".join(tokens)
    return any(marker in text for marker in HEADER_MARKERS)


def _parse_lines(lines: Iterable[list[str]]) -> list[tuple[str, str]]:
    """Build (name, DNI digits) entries from ordered text lines.

    Lines without a DNI token are name prefixes for the next DNI line.

    Args:
        lines: Text lines in reading order.

    Returns:
        Tuples of the normalized name and the four visible DNI digits.
    """
    entries: list[tuple[str, str]] = []
    prefix: list[str] = []
    for tokens in lines:
        if _is_header(tokens):
            continue
        dni = next(
            (token for token in tokens if DNI_PATTERN.fullmatch(token)),
            None,
        )
        if dni is None:
            prefix.extend(
                token for token in tokens if not SCORE_PATTERN.fullmatch(token)
            )
            continue
        name_tokens = [
            token
            for token in tokens
            if not DNI_PATTERN.fullmatch(token)
            and not SCORE_PATTERN.fullmatch(token)
        ]
        name = " ".join([*prefix, *name_tokens])
        name = COMMA_SPACING_PATTERN.sub(",", name).strip()
        entries.append((name, dni.strip("*")))
        prefix = []
    return entries


def extract_pdf(path: Path) -> list[tuple[str, str]]:
    """Extract (name, DNI digits) entries from one PDF file.

    Args:
        path: Path to the PDF file.

    Returns:
        Tuples of the normalized name and the four visible DNI digits.
    """
    return _parse_lines(_page_lines(path))


def write_txt(pdf_dir: Path, out: Path) -> int:
    """Write the entries of all PDFs in a directory to a TXT file.

    Output lines have the form 'APELLIDOS, NOMBRE|DDDD', sorted and
    deduplicated. Prints the entry count of each PDF.

    Args:
        pdf_dir: Directory containing the source PDF files.
        out: Destination TXT file path.

    Returns:
        Number of unique lines written.
    """
    unique: set[str] = set()
    for pdf_path in sorted(pdf_dir.glob("*.pdf")):
        entries = extract_pdf(pdf_path)
        _ = sys.stdout.write(f"{pdf_path.name}: {len(entries)} entries\n")
        unique.update(f"{name}|{dni}" for name, dni in entries)
    lines = sorted(unique)
    _ = out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return len(lines)


class CliArgs(argparse.Namespace):
    """Typed command line arguments.

    Attributes:
        pdf_dir: Directory containing the source PDF files.
        out: Destination TXT file path.
    """

    pdf_dir: Path
    out: Path

    def __init__(self) -> None:
        """Set the default paths used when no arguments are given."""
        super().__init__()
        self.pdf_dir = Path("docs")
        self.out = Path("docs/aprobados.txt")


def main() -> None:
    """Parse CLI arguments and generate the TXT file."""
    parser = argparse.ArgumentParser(
        description="Convert approved-candidates PDFs into a TXT file.",
    )
    _ = parser.add_argument(
        "pdf_dir",
        nargs="?",
        type=Path,
        default=Path("docs"),
        help="Directory containing the source PDF files.",
    )
    _ = parser.add_argument(
        "out",
        nargs="?",
        type=Path,
        default=Path("docs/aprobados.txt"),
        help="Destination TXT file path.",
    )
    args = parser.parse_args(namespace=CliArgs())
    total = write_txt(args.pdf_dir, args.out)
    _ = sys.stdout.write(f"{total} unique lines written to {args.out}\n")


if __name__ == "__main__":
    main()
