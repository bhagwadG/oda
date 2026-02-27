"""Unit tests for slug.py — slugify() and unique_output_dir()."""
from __future__ import annotations

from pathlib import Path

from oda.slug import slugify, unique_output_dir


def test_slugify_basic() -> None:
    assert slugify("Hello World") == "hello-world"


def test_slugify_non_ascii() -> None:
    assert slugify("Café au lait") == "cafe-au-lait"


def test_slugify_long_title() -> None:
    long = "a" * 80
    result = slugify(long)
    assert len(result) <= 60


def test_slugify_empty() -> None:
    assert slugify("") == "opportunity"
    assert slugify("   ") == "opportunity"
    assert slugify("!!!") == "opportunity"


def test_slugify_special_chars() -> None:
    assert slugify("AI/ML & Automation (India)") == "ai-ml-automation-india"


def test_slugify_already_clean() -> None:
    assert slugify("gst-copilot") == "gst-copilot"


def test_slugify_idempotent() -> None:
    text = "Some Opportunity Title"
    assert slugify(slugify(text)) == slugify(text)


def test_slugify_truncation_no_trailing_dash() -> None:
    # Truncation at exactly 60 chars should not leave a trailing dash
    text = "word-" * 20  # 100 chars of "word-word-word-..."
    result = slugify(text)
    assert len(result) <= 60
    assert not result.endswith("-")
    assert not result.startswith("-")


def test_unique_output_dir_no_collision(tmp_path: Path) -> None:
    result = unique_output_dir(tmp_path, "2026-02-26", "digital", "gst-copilot")
    assert result == tmp_path / "2026-02-26_digital_gst-copilot"
    assert not result.exists()


def test_unique_output_dir_collision(tmp_path: Path) -> None:
    first = tmp_path / "2026-02-26_digital_gst-copilot"
    first.mkdir()
    result = unique_output_dir(tmp_path, "2026-02-26", "digital", "gst-copilot")
    assert result == tmp_path / "2026-02-26_digital_gst-copilot-2"


def test_unique_output_dir_multiple_collisions(tmp_path: Path) -> None:
    for suffix in ("", "-2", "-3"):
        (tmp_path / f"2026-02-26_digital_gst-copilot{suffix}").mkdir()
    result = unique_output_dir(tmp_path, "2026-02-26", "digital", "gst-copilot")
    assert result == tmp_path / "2026-02-26_digital_gst-copilot-4"
