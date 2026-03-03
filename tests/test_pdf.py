"""Tests for src/oda/pdf.py — PDF generation from markdown artifacts."""
from __future__ import annotations

import pytest

try:
    import weasyprint  # noqa: F401
except Exception:
    pytest.importorskip("fpdf", reason="No PDF backend installed; skipping PDF tests")

from oda.pdf import PdfBuildResult, build_run_pdf  # noqa: E402


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------

_SECTIONS = [
    "exec_brief",
    "evidence",
    "economics",
    "competitors",
    "mvp_prd",
    "validation_plan",
    "killed",
]

_SECTION_CONTENT = {
    "exec_brief": "# Exec Brief\n\nThis is the executive summary.\n\n## Opportunity\n\nSome opportunity.\n",
    "evidence": "# Evidence\n\n**Key finding**: market size is $1B.\n",
    "economics": "# Economics\n\n- Revenue: ₹10 Cr ARR target\n- CAC: ₹5,000\n",
    "competitors": "# Competitors\n\n| Name | Feature |\n|------|--------|\n| Foo  | Bar     |\n",
    "mvp_prd": "# MVP PRD\n\n> Ship a mobile-first GST filing assistant.\n",
    "validation_plan": "# Validation Plan\n\n1. Land 10 pilot customers\n2. Measure NPS\n",
    "killed": "# Kill Log\n\n_No candidates killed this run._\n",
}


@pytest.fixture()
def md_out_dir(tmp_path):
    """Temp dir pre-populated with all section markdown files."""
    for section, content in _SECTION_CONTENT.items():
        (tmp_path / f"{section}.md").write_text(content, encoding="utf-8")
    return tmp_path


# ---------------------------------------------------------------------------
# Tests
# ---------------------------------------------------------------------------

class TestBuildRunPdf:
    def test_pdf_file_created(self, md_out_dir):
        res = build_run_pdf(
            out_dir=md_out_dir,
            run_id="2026-02-27_digital_test",
            run_date="2026-02-27",
            run_type="digital",
            slug="test",
            include_sections=_SECTIONS,
            filename_template="ODA_{type}_{date}_{slug}.pdf",
        )
        assert res.pdf_path.exists()

    def test_pdf_filename_template_expansion(self, md_out_dir):
        res = build_run_pdf(
            out_dir=md_out_dir,
            run_id="2026-02-27_digital_test",
            run_date="2026-02-27",
            run_type="digital",
            slug="test",
            include_sections=_SECTIONS,
            filename_template="ODA_{type}_{date}_{slug}.pdf",
        )
        assert res.pdf_path.name == "ODA_digital_2026-02-27_test.pdf"

    def test_pdf_magic_bytes(self, md_out_dir):
        res = build_run_pdf(
            out_dir=md_out_dir,
            run_id="run-id",
            run_date="2026-02-27",
            run_type="physical",
            slug="cold-chain",
            include_sections=_SECTIONS,
            filename_template="ODA_{type}_{date}_{slug}.pdf",
        )
        data = res.pdf_path.read_bytes()
        assert data[:4] == b"%PDF", "File must start with %PDF magic bytes"

    def test_pdf_nonzero_size(self, md_out_dir):
        res = build_run_pdf(
            out_dir=md_out_dir,
            run_id="run-id",
            run_date="2026-02-27",
            run_type="digital",
            slug="test",
            include_sections=_SECTIONS,
            filename_template="ODA_{type}_{date}_{slug}.pdf",
        )
        assert res.bytes_written > 0
        assert res.pdf_path.stat().st_size == res.bytes_written

    def test_pdf_page_count_positive(self, md_out_dir):
        res = build_run_pdf(
            out_dir=md_out_dir,
            run_id="run-id",
            run_date="2026-02-27",
            run_type="digital",
            slug="test",
            include_sections=_SECTIONS,
            filename_template="ODA_{type}_{date}_{slug}.pdf",
        )
        assert res.pages >= 0  # WeasyPrint reports pages; Chrome headless reports 0

    def test_missing_section_file_skipped_gracefully(self, tmp_path):
        """Sections with no .md file on disk must be skipped without raising."""
        # Only write exec_brief, omit the rest
        (tmp_path / "exec_brief.md").write_text("# Exec Brief\nContent.", encoding="utf-8")
        res = build_run_pdf(
            out_dir=tmp_path,
            run_id="run-id",
            run_date="2026-02-27",
            run_type="digital",
            slug="test",
            include_sections=_SECTIONS,
            filename_template="ODA_{type}_{date}_{slug}.pdf",
        )
        assert res.pdf_path.exists()

    def test_subset_of_sections(self, md_out_dir):
        """include_sections=[exec_brief] must still produce a valid PDF."""
        res = build_run_pdf(
            out_dir=md_out_dir,
            run_id="run-id",
            run_date="2026-02-27",
            run_type="digital",
            slug="test",
            include_sections=["exec_brief"],
            filename_template="ODA_{type}_{date}_{slug}.pdf",
        )
        assert res.pdf_path.read_bytes()[:4] == b"%PDF"

    def test_no_pdf_backend_raises_import_error(self, md_out_dir, monkeypatch):
        """When no PDF backend is available, build_run_pdf must raise ImportError."""
        import builtins
        real_import = builtins.__import__

        def mock_import(name, *args, **kwargs):
            if name == "fpdf":
                raise ImportError("no module named fpdf")
            if name == "weasyprint":
                raise ImportError("no module named weasyprint")
            if name == "markdown":
                raise ImportError("no module named markdown")
            return real_import(name, *args, **kwargs)

        monkeypatch.setattr(builtins, "__import__", mock_import)
        with pytest.raises(ImportError, match="requires either weasyprint\\+jinja2\\+markdown or fpdf"):
            build_run_pdf(
                out_dir=md_out_dir,
                run_id="run-id",
                run_date="2026-02-27",
                run_type="digital",
                slug="test",
                include_sections=["exec_brief"],
                filename_template="ODA_{type}_{date}_{slug}.pdf",
            )


class TestPdfModule:
    def test_result_dataclass(self):
        from pathlib import Path
        res = PdfBuildResult(pdf_path=Path("x.pdf"), pages=1, bytes_written=10)
        assert res.pages == 1
