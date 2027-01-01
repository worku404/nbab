import pytest

try:
    import pymupdf  # noqa: F401
except ImportError:
    pytest.importorskip("fitz")

from worker.pdf_extraction.pdf_extractor import to_markdown


def test_to_markdown_keeps_figure_but_omits_ocr_confidence_sidecars():
    pages = [
        {
            "page": 1,
            "elements": [
                {
                    "type": "image",
                    "role": "figure",
                    "file": "images/figure.png",
                    "aside": False,
                    "scan": False,
                    "ocr": {"conf": 61.6, "text": "ee / eee / ee / ce"},
                    "ocr_parts": [
                        {"conf": 52.0, "text": "unreadable fragment"},
                    ],
                    "inner_text": [],
                }
            ],
        }
    ]
    markdown = to_markdown(
        pages,
        {
            "running_heads": False,
            "text_only_scanned_pdf": False,
            "no_scan_images": False,
        },
    )

    assert "![figure p1](images/figure.png)" in markdown
    assert "OCR (conf" not in markdown
    assert "ee / eee / ee / ce" not in markdown
    assert "unreadable fragment" not in markdown
