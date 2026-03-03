from __future__ import annotations

import logging
import re
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

# Chrome / Chromium candidate executables tried in order for headless PDF rendering.
_CHROME_CANDIDATES = [
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Chromium.app/Contents/MacOS/Chromium",
    "google-chrome",
    "chromium",
    "chromium-browser",
]

log = logging.getLogger(__name__)

# Map section name -> filename on disk (all live in out_dir)
_SECTION_FILES: dict[str, str] = {
    "exec_brief": "exec_brief.md",
    "evidence": "evidence.md",
    "economics": "economics.md",
    "competitors": "competitors.md",
    "mvp_prd": "mvp_prd.md",
    "validation_plan": "validation_plan.md",
    "killed": "killed.md",
}

_SECTION_TITLES: dict[str, str] = {
    "exec_brief": "Executive Brief",
    "evidence": "Evidence Pack",
    "economics": "Economics",
    "competitors": "Competitive Landscape",
    "mvp_prd": "MVP PRD",
    "validation_plan": "Validation Plan",
    "killed": "Kill Log",
}

_LATIN1_MAP: dict[str, str] = {
    "\u2022": "-",
    "\u2019": "'",
    "\u2018": "'",
    "\u201c": '"',
    "\u201d": '"',
    "\u2013": "-",
    "\u2014": "--",
    "\u2026": "...",
    "\u2192": "->",
    "\u2190": "<-",
    "\u2265": ">=",
    "\u2264": "<=",
    "\u20b9": "Rs.",
    "\u20ac": "EUR",
    "\u00a0": " ",
}

_GLOSSARY_TERMS: list[tuple[str, tuple[str, ...], str]] = [
    ("SQS", ("sqs", "queue"), "AWS queue service used to decouple jobs so pipeline steps stay reliable under load."),
    ("EventBridge Scheduler", ("eventbridge", "scheduler", "cron"), "AWS scheduler that triggers the weekly ODA run on the configured day and timezone."),
    ("Lambda", ("lambda",), "Serverless compute where ODA pipeline stages execute in AWS."),
    ("Dedup Ledger", ("dedup", "ledger"), "Run memory that avoids repeating the same idea or signal and helps control unnecessary LLM cost."),
    ("IC Score", ("ic score", "investment committee"), "Composite confidence score used in the final decision gate."),
    ("RVS", ("rvs", "risk"), "Risk and viability signal combining execution complexity, demand confidence, and defensibility."),
    ("SHIP / HOLD / KILL", ("ship", "hold", "kill"), "Final recommendation statuses: proceed, wait for evidence, or discard."),
    ("Checkpoint", ("checkpoint", "resume"), "Intermediate saved stage output used to restart from failure without re-running all upstream steps."),
]

_HTML_TEMPLATE = """<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8" />
  <style>
    @page {
      size: A4;
      margin: 11mm 11mm 13mm 11mm;
    }
    * { box-sizing: border-box; }
    body {
      font-family: -apple-system, BlinkMacSystemFont, "SF Pro Text", "Avenir Next", "Segoe UI", Helvetica, Arial, sans-serif;
      color: #0f172a;
      font-size: 11px;
      line-height: 1.5;
      margin: 0;
      background: linear-gradient(180deg, #f6f8fb 0%, #ffffff 22%);
    }
    .cover {
      position: relative;
      border: 1px solid #d9e2ef;
      border-radius: 16px;
      overflow: hidden;
      margin-bottom: 10px;
      box-shadow: 0 10px 26px rgba(17, 24, 39, 0.08);
    }
    .cover-top {
      position: relative;
      background: linear-gradient(128deg, #0b1325 0%, #1a2a45 58%, #111827 100%);
      color: #ffffff;
      padding: 14px 18px 15px 18px;
    }
    .cover-top::after {
      content: "";
      position: absolute;
      width: 220px;
      height: 220px;
      border-radius: 999px;
      right: -86px;
      top: -120px;
      background: radial-gradient(circle, rgba(250, 251, 255, 0.24), rgba(250, 251, 255, 0.01) 66%);
    }
    .eyebrow {
      opacity: 0.8;
      letter-spacing: 0.08em;
      text-transform: uppercase;
      font-weight: 580;
      font-size: 9px;
      margin-bottom: 5px;
    }
    .title {
      font-size: 26px;
      line-height: 1.06;
      font-weight: 620;
      margin: 0 0 4px 0;
      letter-spacing: -0.01em;
    }
    .subtitle {
      font-size: 11px;
      opacity: 0.9;
      margin: 0;
    }
    .cover-body {
      padding: 12px 16px 14px 16px;
      background: radial-gradient(circle at 84% 7%, #edf3ff 0, #ffffff 44%);
    }
    .opportunity {
      font-size: 16px;
      font-weight: 600;
      margin: 0 0 8px 0;
      letter-spacing: -0.008em;
    }
    .badge {
      display: inline-block;
      padding: 3px 10px;
      border-radius: 999px;
      border: 1px solid #d8dfeb;
      background: #eef3fb;
      font-size: 9px;
      letter-spacing: 0.06em;
      font-weight: 600;
      text-transform: uppercase;
      margin-bottom: 8px;
    }
    .hero-grid {
      display: grid;
      grid-template-columns: 1.08fr 0.92fr;
      gap: 10px;
      align-items: stretch;
    }
    .meta-card {
      border: 1px solid #e4eaf3;
      border-radius: 12px;
      background: #f8fbff;
      padding: 9px 10px;
    }
    .meta-grid {
      display: grid;
      grid-template-columns: 62px 1fr;
      gap: 4px 8px;
    }
    .meta-k {
      color: #64748b;
      text-transform: uppercase;
      font-size: 8px;
      letter-spacing: 0.06em;
      font-weight: 700;
    }
    .meta-v {
      font-size: 10px;
      color: #0f172a;
      word-break: break-word;
    }
    .kpi-row {
      display: grid;
      grid-template-columns: repeat(3, 1fr);
      gap: 7px;
      margin-top: 9px;
    }
    .kpi {
      border: 1px solid #dee6f2;
      border-radius: 9px;
      padding: 6px 8px;
      background: #ffffff;
    }
    .kpi .k {
      font-size: 8px;
      color: #6b7280;
      letter-spacing: 0.06em;
      text-transform: uppercase;
      font-weight: 700;
      margin-bottom: 1px;
    }
    .kpi .v {
      font-size: 12px;
      color: #111827;
      font-weight: 600;
    }
    .method-card {
      border: 1px solid #e4eaf3;
      border-radius: 12px;
      background: linear-gradient(165deg, #fbfdff 0%, #f2f7ff 86%);
      padding: 9px 10px;
    }
    .method-title {
      margin: 0 0 6px 0;
      font-size: 9px;
      letter-spacing: 0.07em;
      text-transform: uppercase;
      font-weight: 700;
      color: #334155;
    }
    .flow {
      display: grid;
      gap: 4px;
    }
    .flow-step {
      border-radius: 8px;
      border: 1px solid #dbe6f7;
      padding: 5px 6px;
      background: #ffffff;
      font-size: 9px;
      color: #1f2937;
      line-height: 1.34;
    }
    .flow-step b {
      display: inline-block;
      margin-right: 5px;
      color: #0b1325;
      font-weight: 620;
    }
    .small-note {
      color: #64748b;
      font-size: 8px;
      margin-top: 8px;
      margin-bottom: 0;
      line-height: 1.4;
    }
    .section {
      border: 1px solid #dfe6f2;
      border-radius: 12px;
      margin-bottom: 9px;
      overflow: hidden;
      page-break-inside: auto;
      break-inside: auto;
    }
    .section-h {
      background: linear-gradient(180deg, #eef4ff, #e9f1ff);
      border-bottom: 1px solid #dce6f6;
      padding: 8px 11px;
      font-size: 12px;
      font-weight: 700;
      color: #0f172a;
      letter-spacing: 0.01em;
    }
    .section-b {
      padding: 9px 11px 10px 11px;
    }
    .section-b h1, .section-b h2, .section-b h3 {
      color: #0b1325;
      margin: 8px 0 5px 0;
      line-height: 1.24;
      font-weight: 700;
    }
    .section-b h1 { font-size: 15px; }
    .section-b h2 { font-size: 13px; }
    .section-b h3 { font-size: 11px; }
    .section-b p {
      margin: 0 0 6px 0;
      color: #1e293b;
    }
    .section-b strong { font-weight: 400; color: inherit; }
    .section-b ul, .section-b ol {
      margin: 0 0 7px 17px;
      padding: 0;
    }
    .section-b ul { list-style-type: disc; }
    .section-b ol { list-style-type: decimal; }
    .section-b li {
      margin-bottom: 2px;
      padding-left: 1px;
    }
    .section-b blockquote {
      margin: 8px 0 7px 0;
      padding: 7px 9px;
      border-left: 3px solid #b8c9e8;
      background: #f4f8ff;
      color: #334155;
      border-radius: 0 7px 7px 0;
    }
    .section-b table {
      width: 100%;
      border-collapse: collapse;
      margin: 8px 0;
      font-size: 9px;
    }
    .section-b th, .section-b td {
      border: 1px solid #dce3ef;
      padding: 5px 6px;
      vertical-align: top;
    }
    .section-b th {
      background: #edf2fb;
      font-weight: 700;
      color: #0f172a;
    }
    .glossary {
      margin-top: 1px;
      border: 1px solid #dfe6f2;
      border-radius: 12px;
      overflow: hidden;
    }
    .glossary-h {
      background: linear-gradient(180deg, #fff6df, #fff2cd);
      border-bottom: 1px solid #f4e4bb;
      color: #3f2f0a;
      padding: 8px 11px;
      font-size: 12px;
      font-weight: 700;
    }
    .glossary-grid {
      padding: 9px 11px 10px 11px;
      display: grid;
      grid-template-columns: 1fr 1fr;
      gap: 6px;
    }
    .term {
      border: 1px solid #e6edf8;
      border-radius: 9px;
      padding: 6px 7px;
      background: #fafcff;
    }
    .term h4 {
      margin: 0 0 3px 0;
      font-size: 10px;
      font-weight: 700;
      color: #0f172a;
      letter-spacing: 0.01em;
    }
    .term p {
      margin: 0;
      color: #334155;
      font-size: 9px;
      line-height: 1.4;
    }
  </style>
</head>
<body>
  <section class="cover">
    <div class="cover-top">
      <div class="eyebrow">Opportunity Discovery Agent</div>
      <h1 class="title">Opportunity Dossier</h1>
      <p class="subtitle">India-first venture intelligence brief</p>
    </div>
    <div class="cover-body">
      <p class="opportunity">{{ slug_title }}</p>
      <span class="badge">{{ run_type }}</span>
      <div class="hero-grid">
        <div class="meta-card">
          <div class="meta-grid">
            <div class="meta-k">Run ID</div><div class="meta-v">{{ run_id }}</div>
            <div class="meta-k">Date</div><div class="meta-v">{{ run_date }}</div>
            <div class="meta-k">Type</div><div class="meta-v">{{ run_type }}</div>
            <div class="meta-k">Slug</div><div class="meta-v">{{ slug }}</div>
          </div>
          <div class="kpi-row">
            <div class="kpi"><div class="k">Sections</div><div class="v">{{ section_count }}</div></div>
            <div class="kpi"><div class="k">Pages</div><div class="v">{{ page_hint }}</div></div>
            <div class="kpi"><div class="k">Market</div><div class="v">India</div></div>
          </div>
        </div>
        <div class="method-card">
          <p class="method-title">Methodology</p>
          <div class="flow">
            <div class="flow-step"><b>S1</b>Signal crawl + LLM extraction from curated India-relevant sources.</div>
            <div class="flow-step"><b>S2</b>Batch filtering and dedupe to keep only decision-grade signals.</div>
            <div class="flow-step"><b>S3-S4</b>Deep synthesis into one thesis + score + ship/hold/kill gate.</div>
            <div class="flow-step"><b>S5-S6</b>Evidence pack and narrative artifacts for direct sharing.</div>
          </div>
        </div>
      </div>
      <p class="small-note">Prepared automatically by ODA from this run's generated artifacts and pipeline checkpoints.</p>
    </div>
  </section>

  {% for sec in sections %}
  <section class="section">
    <div class="section-h">{{ sec.title }}</div>
    <div class="section-b">{{ sec.html | safe }}</div>
  </section>
  {% endfor %}

  {% if glossary %}
  <section class="glossary">
    <div class="glossary-h">Glossary</div>
    <div class="glossary-grid">
      {% for item in glossary %}
      <div class="term">
        <h4>{{ item.term }}</h4>
        <p>{{ item.meaning }}</p>
      </div>
      {% endfor %}
    </div>
  </section>
  {% endif %}
</body>
</html>
"""


@dataclass
class PdfBuildResult:
    pdf_path: Path
    pages: int
    bytes_written: int


def _render_html_to_pdf_chrome(html_doc: str, pdf_path: Path) -> bool:
    """Render html_doc to pdf_path using Chrome/Chromium headless.

    Returns True on success, False if no Chrome binary is found or the
    subprocess exits non-zero.
    """
    chrome = next(
        (c for c in _CHROME_CANDIDATES if shutil.which(c) or Path(c).exists()),
        None,
    )
    if chrome is None:
        return False

    with tempfile.NamedTemporaryFile(suffix=".html", delete=False, mode="w", encoding="utf-8") as fh:
        fh.write(html_doc)
        tmp_html = fh.name

    try:
        result = subprocess.run(
            [
                chrome,
                "--headless=new",
                "--no-sandbox",
                "--disable-gpu",
                "--disable-extensions",
                "--print-to-pdf-no-header",
                f"--print-to-pdf={pdf_path}",
                f"file://{tmp_html}",
            ],
            capture_output=True,
            timeout=60,
        )
        if result.returncode != 0:
            log.warning("Chrome headless exited %d: %s", result.returncode, result.stderr[:200])
            return False
        if not pdf_path.exists():
            log.warning("Chrome headless returned 0 but PDF not found at %s", pdf_path)
            return False
        return True
    except Exception as exc:
        log.warning("Chrome headless failed: %s", exc)
        return False
    finally:
        Path(tmp_html).unlink(missing_ok=True)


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
    """Build a styled PDF for the run from markdown artifacts in out_dir."""
    pdf_filename = (
        filename_template
        .replace("{type}", run_type)
        .replace("{date}", run_date)
        .replace("{slug}", slug)
    )
    pdf_path = out_dir / pdf_filename

    # --- Step 1: build HTML document (jinja2 + markdown) ---
    html_doc: str | None = None
    try:
        from jinja2 import Template
        from markdown import markdown

        sections: list[dict[str, Any]] = []
        combined_md: list[str] = []
        for section in include_sections:
            fname = _SECTION_FILES.get(section)
            if not fname:
                log.warning("build_run_pdf: unknown section %r - skipping", section)
                continue
            md_path = out_dir / fname
            if not md_path.exists():
                log.warning("build_run_pdf: %s not found - skipping section %r", md_path, section)
                continue
            content = md_path.read_text(encoding="utf-8")
            combined_md.append(content)
            html = markdown(
                _normalize_markdown_for_html(content),
                extensions=["tables", "fenced_code", "sane_lists", "nl2br"],
                output_format="html5",
            )
            sections.append({
                "key": section,
                "title": _SECTION_TITLES.get(section, section.replace("_", " ").title()),
                "html": html,
            })

        tpl = Template(_HTML_TEMPLATE)
        html_doc = tpl.render(
            run_id=run_id,
            run_date=run_date,
            run_type=run_type,
            slug=slug,
            slug_title=slug.replace("-", " ").title(),
            section_count=len(sections),
            page_hint=max(2, len(sections) + 2),
            sections=sections,
            glossary=_build_glossary("\n".join(combined_md)),
        )
    except ImportError:
        log.info("build_run_pdf: jinja2/markdown unavailable; HTML path skipped")

    # --- Step 2: WeasyPrint renderer ---
    if html_doc is not None:
        try:
            from weasyprint import HTML
            doc = HTML(string=html_doc, base_url=str(Path.cwd())).render()
            doc.write_pdf(str(pdf_path))
            byte_size = pdf_path.stat().st_size
            pages = len(doc.pages)
            log.debug("PDF written (WeasyPrint): %s (%d pages, %d bytes)", pdf_path.name, pages, byte_size)
            return PdfBuildResult(pdf_path=pdf_path, pages=pages, bytes_written=byte_size)
        except (ImportError, OSError) as exc:
            log.info("WeasyPrint unavailable (%s); trying Chrome headless", exc)

        # --- Step 3: Chrome headless renderer (same HTML, no extra deps) ---
        if _render_html_to_pdf_chrome(html_doc, pdf_path):
            byte_size = pdf_path.stat().st_size
            log.debug("PDF written (Chrome): %s (%d bytes)", pdf_path.name, byte_size)
            return PdfBuildResult(pdf_path=pdf_path, pages=0, bytes_written=byte_size)

    # --- Step 4: fpdf plain-text last resort ---
    return _build_with_fpdf(
        out_dir=out_dir,
        run_id=run_id,
        run_date=run_date,
        run_type=run_type,
        slug=slug,
        include_sections=include_sections,
        pdf_path=pdf_path,
    )


def _build_with_fpdf(
    *,
    out_dir: Path,
    run_id: str,
    run_date: str,
    run_type: str,
    slug: str,
    include_sections: list[str],
    pdf_path: Path,
) -> PdfBuildResult:
    try:
        from fpdf import FPDF  # type: ignore[import]
    except ImportError as exc:
        raise ImportError(
            "PDF generation requires either weasyprint+jinja2+markdown "
            "or fpdf. Install one of these stacks."
        ) from exc

    pdf = FPDF()
    pdf.set_auto_page_break(auto=True, margin=15)
    pdf.set_margins(left=16, top=16, right=16)

    # Cover page (fallback style)
    pdf.add_page()
    pdf.set_fill_color(20, 22, 25)
    pdf.rect(0, 0, 210, 32, style="F")
    pdf.set_text_color(255, 255, 255)
    pdf.set_font("Helvetica", style="B", size=20)
    pdf.set_xy(pdf.l_margin, 10)
    pdf.cell(0, 8, text="ODA Opportunity Dossier", new_x="LMARGIN", new_y="NEXT")
    pdf.set_font("Helvetica", size=10)
    pdf.cell(0, 6, text="Opportunity Discovery Agent", new_x="LMARGIN", new_y="NEXT")
    pdf.set_text_color(25, 25, 25)
    pdf.set_y(46)
    pdf.set_font("Helvetica", style="B", size=14)
    pdf.cell(0, 9, text=_latin1_safe(slug.replace("-", " ").title()), new_x="LMARGIN", new_y="NEXT")
    pdf.set_fill_color(245, 246, 248)
    pdf.rect(pdf.l_margin, pdf.get_y() + 1, pdf.epw, 30, style="F")
    pdf.set_xy(pdf.l_margin + 4, pdf.get_y() + 4)
    pdf.set_font("Helvetica", size=10)
    _safe_cell(pdf, f"Run ID: {run_id}")
    _safe_cell(pdf, f"Date: {run_date}")
    _safe_cell(pdf, f"Type: {run_type}")
    _safe_cell(pdf, f"Slug: {slug}")

    for section in include_sections:
        fname = _SECTION_FILES.get(section)
        if not fname:
            continue
        md_path = out_dir / fname
        if not md_path.exists():
            continue
        content = md_path.read_text(encoding="utf-8")
        pdf.add_page()
        _render_section_header_fallback(pdf, section)
        _render_markdown_fallback(pdf, content)

    pdf.output(str(pdf_path))
    byte_size = pdf_path.stat().st_size
    pages = pdf.page
    log.debug("PDF written (FPDF fallback): %s (%d pages, %d bytes)", pdf_path.name, pages, byte_size)
    return PdfBuildResult(pdf_path=pdf_path, pages=pages, bytes_written=byte_size)


def _render_section_header_fallback(pdf: "FPDF", section: str) -> None:  # type: ignore[name-defined]
    title = _SECTION_TITLES.get(section, section.replace("_", " ").title())
    pdf.set_fill_color(245, 246, 248)
    pdf.rect(pdf.l_margin, pdf.get_y(), pdf.epw, 10, style="F")
    pdf.set_xy(pdf.l_margin + 3, pdf.get_y() + 2)
    pdf.set_font("Helvetica", style="B", size=12)
    pdf.set_text_color(20, 20, 20)
    pdf.cell(0, 6, text=_latin1_safe(title), new_x="LMARGIN", new_y="NEXT")
    pdf.ln(2)


def _render_markdown_fallback(pdf: "FPDF", content: str) -> None:  # type: ignore[name-defined]
    for line in content.splitlines():
        raw = line.rstrip()
        if raw.startswith("# "):
            pdf.set_font("Helvetica", style="B", size=15)
            _safe_cell(pdf, raw[2:].strip())
            pdf.ln(2)
            continue
        if raw.startswith("## "):
            pdf.set_font("Helvetica", style="B", size=12)
            _safe_cell(pdf, raw[3:].strip())
            pdf.ln(1)
            continue
        if raw.startswith("### "):
            pdf.set_font("Helvetica", style="B", size=11)
            _safe_cell(pdf, raw[4:].strip())
            continue
        if not raw.strip():
            pdf.ln(2)
            continue
        pdf.set_font("Helvetica", size=10)
        body = _strip_md(raw)
        if not body:
            continue
        pdf.set_x(pdf.l_margin)
        pdf.multi_cell(pdf.epw, 5.6, text=_latin1_safe(body))


def _safe_cell(pdf: "FPDF", text: str) -> None:  # type: ignore[name-defined]
    text = _latin1_safe(_strip_md(text))
    pdf.cell(0, 7, text=text, new_x="LMARGIN", new_y="NEXT")


def _latin1_safe(text: str) -> str:
    for ch, repl in _LATIN1_MAP.items():
        text = text.replace(ch, repl)
    return text.encode("latin-1", "replace").decode("latin-1")


def _strip_md(text: str) -> str:
    text = re.sub(r"\[([^\]]*)\]\([^\)]*\)", r"\1", text)
    text = re.sub(r"(\*\*|__|\*|_|~~|`{1,3})", "", text)
    text = re.sub(r"^[-*+]\s", "- ", text)
    text = re.sub(r"^>\s?", "", text)
    text = text.replace("|", " | ")
    return text.strip()


def _normalize_markdown_for_html(content: str) -> str:
    """Coerce loose dash-lines into proper markdown lists for cleaner PDF bullets."""
    lines = content.replace("\r\n", "\n").replace("\r", "\n").split("\n")
    out: list[str] = []
    in_list = False

    for idx, line in enumerate(lines):
        stripped = line.strip()
        is_list_line = bool(re.match(r"^[-*+]\s+\S", stripped))
        prev_out = out[-1] if out else ""

        if is_list_line and not in_list and prev_out.strip():
            out.append("")

        out.append(line)

        if is_list_line:
            in_list = True
            continue

        if in_list and stripped:
            # Non-list non-empty line means list ended on the previous line.
            out.insert(len(out) - 1, "")
            in_list = False
        elif not stripped and in_list:
            in_list = False

        # Preserve spacing before large headings when coming from dense markdown.
        if idx + 1 < len(lines):
            nxt = lines[idx + 1].strip()
            if nxt.startswith("## ") and stripped and stripped != "":
                out.append("")

    return "\n".join(out).strip() + "\n"


def _build_glossary(markdown_corpus: str) -> list[dict[str, str]]:
    text = markdown_corpus.lower()
    selected: list[dict[str, str]] = []
    seen: set[str] = set()

    for term, aliases, meaning in _GLOSSARY_TERMS:
        if any(alias in text for alias in aliases):
            selected.append({"term": term, "meaning": meaning})
            seen.add(term)

    for term, _, meaning in _GLOSSARY_TERMS:
        if len(selected) >= 8:
            break
        if term in seen:
            continue
        selected.append({"term": term, "meaning": meaning})
        seen.add(term)

    return selected
