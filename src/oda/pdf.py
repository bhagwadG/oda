from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from pathlib import Path

log = logging.getLogger(__name__)

# Map section name → filename on disk (all live in out_dir)
_SECTION_FILES: dict[str, str] = {
    "exec_brief": "exec_brief.md",
    "evidence": "evidence.md",
    "economics": "economics.md",
    "competitors": "competitors.md",
    "mvp_prd": "mvp_prd.md",
    "validation_plan": "validation_plan.md",
    "killed": "killed.md",
}


@dataclass
class PdfBuildResult:
    pdf_path: Path
    pages: int
    bytes_written: int


def build_run_pdf(
    *,
    out_dir: Path,
    run_id: str,
    run_date: str,
    run_type: str,
    slug: str,
    include_sections: list[str],
    filename_template: str,
) -> PdfBuildResult:
    """Build a single PDF for the run, reading markdown files from out_dir.

    The function owns filename_template expansion and returns the final pdf_path.
    Uses fpdf2 (pure-Python) for rendering.  Markdown is rendered as readable plain
    text — headings are preserved, syntax markers stripped.
    """
    try:
        from fpdf import FPDF  # type: ignore[import]
    except ImportError as exc:
        raise ImportError(
            "fpdf2 is required for PDF generation. Install it with: pip install fpdf2"
        ) from exc

    # Expand filename template
    pdf_filename = (
        filename_template
        .replace("{type}", run_type)
        .replace("{date}", run_date)
        .replace("{slug}", slug)
    )
    pdf_path = out_dir / pdf_filename

    pdf = FPDF()
    pdf.set_auto_page_break(auto=True, margin=15)
    pdf.set_margins(left=20, top=20, right=20)

    # Cover page
    pdf.add_page()
    pdf.set_font("Helvetica", style="B", size=18)
    pdf.cell(0, 12, text="ODA Opportunity Report", new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Helvetica", size=12)
    pdf.cell(0, 8, text=f"Run ID : {run_id}", new_x="LMARGIN", new_y="NEXT")
    pdf.cell(0, 8, text=f"Date   : {run_date}", new_x="LMARGIN", new_y="NEXT")
    pdf.cell(0, 8, text=f"Type   : {run_type}", new_x="LMARGIN", new_y="NEXT")
    pdf.cell(0, 8, text=f"Slug   : {slug}", new_x="LMARGIN", new_y="NEXT")

    for section in include_sections:
        fname = _SECTION_FILES.get(section)
        if not fname:
            log.warning("build_run_pdf: unknown section %r — skipping", section)
            continue

        md_path = out_dir / fname
        if not md_path.exists():
            log.warning("build_run_pdf: %s not found — skipping section %r", md_path, section)
            continue

        content = md_path.read_text(encoding="utf-8")
        pdf.add_page()
        _render_markdown_page(pdf, section, content)

    pdf.output(str(pdf_path))

    byte_size = pdf_path.stat().st_size
    pages = pdf.page  # total pages written

    log.debug("PDF written: %s (%d pages, %d bytes)", pdf_path.name, pages, byte_size)
    return PdfBuildResult(pdf_path=pdf_path, pages=pages, bytes_written=byte_size)


# ---------------------------------------------------------------------------
# Internal helpers
# ---------------------------------------------------------------------------

def _render_markdown_page(pdf: "FPDF", section: str, content: str) -> None:  # type: ignore[name-defined]
    """Render a markdown string onto the current page / new pages via auto page-break."""
    for line in content.splitlines():
        # H1 heading
        if line.startswith("# "):
            pdf.set_font("Helvetica", style="B", size=16)
            _safe_cell(pdf, line[2:].strip())
            pdf.ln(4)
            continue
        # H2 heading
        if line.startswith("## "):
            pdf.set_font("Helvetica", style="B", size=13)
            _safe_cell(pdf, line[3:].strip())
            pdf.ln(2)
            continue
        # H3 heading
        if line.startswith("### "):
            pdf.set_font("Helvetica", style="B", size=11)
            _safe_cell(pdf, line[4:].strip())
            pdf.ln(1)
            continue
        # Blank line → small gap
        if not line.strip():
            pdf.ln(3)
            continue
        # Normal body text — strip common markdown symbols
        body = _strip_md(line)
        if not body:
            continue
        pdf.set_font("Helvetica", size=10)
        # Use pdf.epw (effective page width) — avoids 0-width misinterpretation
        # in some fpdf2 builds.
        pdf.set_x(pdf.l_margin)
        pdf.multi_cell(pdf.epw, 6, text=_latin1_safe(body))


def _safe_cell(pdf: "FPDF", text: str) -> None:  # type: ignore[name-defined]
    """Write a single line cell, clipping to avoid FPDF encoding errors."""
    text = _latin1_safe(_strip_md(text))
    pdf.cell(0, 8, text=text, new_x="LMARGIN", new_y="NEXT")


# Characters outside latin-1 that appear commonly in ODA markdown output.
_LATIN1_MAP: dict[str, str] = {
    "\u2022": "-",   # bullet •
    "\u2019": "'",   # right single quote '
    "\u2018": "'",   # left single quote '
    "\u201c": '"',   # left double quote "
    "\u201d": '"',   # right double quote "
    "\u2013": "-",   # en dash –
    "\u2014": "--",  # em dash —
    "\u2026": "...", # ellipsis …
    "\u2192": "->",  # right arrow →
    "\u2190": "<-",  # left arrow ←
    "\u2265": ">=",  # >=
    "\u2264": "<=",  # <=
    "\u20b9": "Rs.", # Indian rupee ₹
    "\u20ac": "EUR", # euro €
    "\u00a0": " ",   # non-breaking space
}


def _latin1_safe(text: str) -> str:
    """Normalise text to latin-1 range so fpdf core fonts can encode it."""
    for ch, repl in _LATIN1_MAP.items():
        text = text.replace(ch, repl)
    return text.encode("latin-1", "replace").decode("latin-1")


_MD_STRIP_RE = re.compile(
    r"(\*\*|__|\*|_|~~|`{1,3})"  # bold/italic/strikethrough/code
    r"|!\[.*?\]\(.*?\)"           # images
    r"|\[([^\]]*)\]\([^\)]*\)"   # links → keep label
    r"|^[-*+]\s"                  # bullet char
    r"|^>\s?"                     # blockquote
    r"|\|"                        # table cell separator
)


def _strip_md(text: str) -> str:
    """Strip most markdown syntax while preserving readable text."""
    # Replace links with their label text
    text = re.sub(r"\[([^\]]*)\]\([^\)]*\)", r"\1", text)
    # Strip remaining markers
    text = re.sub(r"(\*\*|__|\*|_|~~|`{1,3})", "", text)
    text = re.sub(r"^[-*+]\s", "- ", text)
    text = re.sub(r"^>\s?", "", text)
    text = text.replace("|", " | ")
    return text.strip()
