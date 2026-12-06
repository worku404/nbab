#!/usr/bin/env python3
r"""
extract_pdf_ordered.py - reading-order-aware text / table / image / vector-figure extraction
for scrapbook-style PDFs (Head First style layouts), born-digital books, and scanned books (OCR).

Install:
    pip install pymupdf pillow pytesseract            # + Tesseract binary for OCR
    (optional) pip install numpy                      # faster deskew & shadow flattening
    (optional) pip install paddleocr paddlepaddle

Usage (Windows paths: keep the quotes):
    python extract_pdf_ordered.py "C:\class\CAO\Ch-3_COA.pdf" -o out --debug --pages 1-20
    python extract_pdf_ordered.py "C:\class\book_amh.pdf" -o out --workers 6 --ocr tesseract \
        --tesseract-cmd "C:\Program Files\Tesseract-OCR\tesseract.exe" --lang amh+eng
    python extract_pdf_ordered.py "C:\class\scanned.pdf" -o out --text-only-scans auto --force-ocr

Outputs (in -o folder):
    book.md        ordered Markdown, tables & images referenced inline
    book.json      same content with bboxes, roles, order, OCR confidence
    manifest.json  settings, counts, skipped/recurring items
    images/        extracted rasters + rendered vector figures
    debug/         (with --debug) page PNGs with numbered reading-order boxes
"""
from __future__ import annotations

import argparse
import atexit
import hashlib
import json
import logging
import math
import multiprocessing
import os
import re
import subprocess
import sys
import time
import unicodedata
import uuid
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Callable, Optional


SCANNED_DOCUMENT_PAGE_RATIO = 0.60
SCAN_IMAGE_COVERAGE_THRESHOLD = 0.55
SCAN_IMAGE_WIDTH_RATIO = 0.75
SCAN_IMAGE_HEIGHT_RATIO = 0.75
SCAN_SPREAD_COVERAGE_THRESHOLD = 0.25
SCAN_SPREAD_WIDTH_RATIO = 0.30

try:
    import pymupdf as fitz
except ImportError:  # older PyMuPDF
    import fitz

TEXT_FLAGS = fitz.TEXT_PRESERVE_LIGATURES | fitz.TEXT_PRESERVE_WHITESPACE | fitz.TEXT_MEDIABOX_CLIP
logger = logging.getLogger(__name__)

MONO_RE = re.compile(r"mono|courier|consolas|menlo|lucidacon|source ?code|andale|typewriter|fixed")
BOLD_RE = re.compile(r"bold|black|heavy|semibold|demi")
ITAL_RE = re.compile(r"italic|oblique")
BULLET_RE = re.compile(
    r"^\s*([\u2022\u25aa\u25e6\u2023\u2219\u00b7\u25cf\u25a0\u25a1\u2013\u2014-]|\d{1,2}[.)])\s+"
)
SYM_BULLET_RE = re.compile(r"^\s*[\u2022\u25aa\u25e6\u2023\u2219\u00b7\u25cf\u25a0\u25a1\u2013\u2014]\s*")
CID_RE = re.compile(r"\(cid:\d+\)")
PAGE_NUM_RE = re.compile(
    r"^(?:[-–—•·|]*\s*)?"
    r"(?:(?:page|p\.?|pp\.?)\s*)?"
    r"(?:\d{1,5}|m{0,3}(?:cm|cd|d?c{0,3})(?:xc|xl|l?x{0,3})(?:ix|iv|v?i{0,3}))"
    r"(?:\s*(?:of|/)\s*\d{1,5})?"
    r"(?:\s*[-–—•·|]*)?$",
    re.IGNORECASE,
)

# Map common Tesseract language codes to PaddleOCR language codes
TESS_TO_PADDLE_LANG = {
    "eng": "en",
    "chi_sim": "ch",
    "chi_tra": "chinese_cht",
    "fra": "fr",
    "deu": "german",
    "spa": "es",
    "ita": "it",
    "por": "pt",
    "rus": "ru",
    "ara": "ar",
    "jpn": "japan",
    "kor": "korean",
    "hin": "hi",
    "tur": "tr",
    "vie": "vi",
    "nld": "nl",
    "pol": "pl",
    "lat": "latin",
}


# ----------------------------------------------------------------------------- geometry & helpers
def area(b):
    return max(0.0, b[2] - b[0]) * max(0.0, b[3] - b[1])


def inter(a, b):
    x0, y0, x1, y1 = max(a[0], b[0]), max(a[1], b[1]), min(a[2], b[2]), min(a[3], b[3])
    return (x1 - x0) * (y1 - y0) if x1 > x0 and y1 > y0 else 0.0


def frac_inside(inner, outer):
    a = area(inner)
    if a <= 0:
        cx, cy = (inner[0] + inner[2]) / 2, (inner[1] + inner[3]) / 2
        return 1.0 if outer[0] <= cx <= outer[2] and outer[1] <= cy <= outer[3] else 0.0
    return inter(inner, outer) / a


def union_b(boxes):
    return (
        min(b[0] for b in boxes),
        min(b[1] for b in boxes),
        max(b[2] for b in boxes),
        max(b[3] for b in boxes),
    )


def touches(a, b, tol):
    return (
        a[0] - tol <= b[2]
        and b[0] - tol <= a[2]
        and a[1] - tol <= b[3]
        and b[1] - tol <= a[3]
    )


def x_overlap_frac(a, b):
    w = a[2] - a[0]
    return max(0.0, min(a[2], b[2]) - max(a[0], b[0])) / w if w > 0 else 0.0


def union_coverage_frac(boxes, W, H, grid=32):
    """Approximate fraction of page covered by the union of bounding boxes (handles striped scans)."""
    if not boxes or W <= 0 or H <= 0:
        return 0.0
    dx, dy = W / grid, H / grid
    covered = 0
    for gy in range(grid):
        cy = (gy + 0.5) * dy
        row_boxes = [b for b in boxes if b[1] <= cy <= b[3]]
        if not row_boxes:
            continue
        for gx in range(grid):
            cx = (gx + 0.5) * dx
            if any(b[0] <= cx <= b[2] for b in row_boxes):
                covered += 1
    return covered / (grid * grid)


def is_word_char(c: str) -> bool:
    """True for letters, digits, and non-spacing/spacing combining marks (multilingual-safe)."""
    if c.isalnum():
        return True
    cat = unicodedata.category(c)
    return cat in ("Mn", "Mc")


def normalize_running_text(txt: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"\d+", "#", txt)).strip().lower()


def normalize_title(txt: str) -> str:
    t = unicodedata.normalize("NFKC", txt or "")
    t = re.sub(r"\s+", " ", t).strip().lower()
    return re.sub(r"[^\w\s]", "", t)


def is_standalone_page_number(txt: str) -> bool:
    s = (txt or "").strip()
    if not s or len(s) > 24:
        return False
    return bool(PAGE_NUM_RE.match(s))


class UF:
    def __init__(self, n):
        self.p = list(range(n))

    def find(self, i):
        while self.p[i] != i:
            self.p[i] = self.p[self.p[i]]
            i = self.p[i]
        return i

    def union(self, a, b):
        ra, rb = self.find(a), self.find(b)
        if ra != rb:
            self.p[ra] = rb


def cluster_rects(rects, tol):
    """Connected components of rectangles that touch within tol (sweep over x)."""
    n = len(rects)
    uf = UF(n)
    active = []
    for i in sorted(range(n), key=lambda k: rects[k][0]):
        r = rects[i]
        active = [j for j in active if rects[j][2] + tol >= r[0]]
        for j in active:
            if touches(rects[j], r, tol):
                uf.union(i, j)
        active.append(i)
    groups = defaultdict(list)
    for i in range(n):
        groups[uf.find(i)].append(i)
    return list(groups.values())


# ----------------------------------------------------------------------------- element
class El:
    __slots__ = ("kind", "bbox", "d", "kids", "aside", "gid")

    def __init__(self, kind, bbox, **d):
        self.kind = kind          # text | table | image | figure | group
        self.bbox = tuple(float(v) for v in bbox)
        self.d = d
        self.kids = []
        self.aside = False
        self.gid = None


# ----------------------------------------------------------------------------- text & quality
def family(name):
    n = name.split("+", 1)[-1]
    return re.split(r"[-,_ ]", n)[0].lower()


def span_style(sp):
    low = sp["font"].lower()
    fl = sp["flags"]
    return (
        bool(fl & 8) or bool(MONO_RE.search(low)),
        bool(fl & 16) or bool(BOLD_RE.search(low)),
        bool(fl & 2) or bool(ITAL_RE.search(low)),
    )


def norm_line(l):
    spans = [s for s in l["spans"] if s["text"] != "" and s["size"] > 0.5]
    if not spans or not "".join(s["text"] for s in spans).strip():
        return None
    return {"bbox": tuple(l["bbox"]), "dir": tuple(l["dir"]), "spans": spans}


def axis_aligned(ln):
    return abs(ln["dir"][1]) < 0.05


def segment(lines):
    """Split a MuPDF block into paragraphs/notes that really belong together."""
    out, cur, cb = [], [lines[0]], list(lines[0]["bbox"])
    for ln in lines[1:]:
        prev, split = cur[-1], False
        if abs(prev["dir"][0] * ln["dir"][1] - prev["dir"][1] * ln["dir"][0]) > 0.12:
            split = True
        elif axis_aligned(prev) and axis_aligned(ln):
            pb, lb = prev["bbox"], ln["bbox"]
            size = max(s["size"] for s in ln["spans"])
            vov = min(pb[3], lb[3]) - max(pb[1], lb[1])
            hh = max(0.1, min(pb[3] - pb[1], lb[3] - lb[1]))
            if vov > 0.5 * hh:                                   # same row
                if lb[0] - pb[2] > size or pb[0] - lb[2] > size:
                    split = True                                 # two columns fused by MuPDF
            else:
                if lb[1] - pb[3] > 1.0 * size:                   # paragraph gap
                    split = True
                hov = min(cb[2], lb[2]) - max(cb[0], lb[0])
                if hov < 0.1 * min(cb[2] - cb[0], lb[2] - lb[0]):
                    split = True                                 # shifted completely sideways
        if split:
            out.append(cur)
            cur, cb = [ln], list(ln["bbox"])
        else:
            cur.append(ln)
            cb = [
                min(cb[0], ln["bbox"][0]),
                min(cb[1], ln["bbox"][1]),
                max(cb[2], ln["bbox"][2]),
                max(cb[3], ln["bbox"][3]),
            ]
    out.append(cur)
    return out


def line_markup(ln, allow_bold, allow_ital=True):
    runs = []
    for sp in ln["spans"]:
        _, b, i = span_style(sp)
        b, i = b and allow_bold, i and allow_ital
        if runs and runs[-1][1] == b and runs[-1][2] == i:
            runs[-1][0] += sp["text"]
        else:
            runs.append([sp["text"], b, i])
    out = ""
    for t, b, i in runs:
        if t.strip() and (b or i):
            lead, trail, core = t[: len(t) - len(t.lstrip())], t[len(t.rstrip()) :], t.strip()
            m = "***" if b and i else "**" if b else "*"
            out += lead + m + core + m + trail
        else:
            out += t
    return out


def render_text(lines, is_code, heading, dehyphenate=True):
    plains = ["".join(s["text"] for s in ln["spans"]) for ln in lines]
    if is_code:
        size = max(s["size"] for ln in lines for s in ln["spans"])
        base = min(ln["bbox"][0] for ln in lines)
        cw = 0.6 * size
        rows = []
        for ln, p in zip(lines, plains):
            p = p.expandtabs(4)
            lead = len(p) - len(p.lstrip(" "))
            if not lead:
                lead = int(round((ln["bbox"][0] - base) / cw))
            rows.append(" " * lead + p.strip())
        txt = "\n".join(r.rstrip() for r in rows)
        return txt, txt
    chars = sum(len(p.strip()) for p in plains)
    bold_chars = sum(len(s["text"].strip()) for ln in lines for s in ln["spans"] if span_style(s)[1])
    ital_chars = sum(len(s["text"].strip()) for ln in lines for s in ln["spans"] if span_style(s)[2])
    allow_bold = not heading and bold_chars < 0.9 * max(1, chars)
    allow_ital = ital_chars < 0.9 * max(1, chars)
    mds = [line_markup(ln, allow_bold, allow_ital) if not heading else p for ln, p in zip(lines, plains)]
    md, plain = "", ""
    for i, (p, m) in enumerate(zip(plains, mds)):
        p, m = p.strip(), m.strip()
        if i == 0:
            if BULLET_RE.match(p):
                md = SYM_BULLET_RE.sub("- ", m, count=1)
                plain = p
            else:
                md, plain = m, p
            continue
        if BULLET_RE.match(p):
            m2 = SYM_BULLET_RE.sub("- ", m, count=1)
            md += "\n" + m2
            plain += "\n" + p
        elif (
            dehyphenate
            and plain.endswith("-")
            and not plain.endswith("--")
            and len(plain) > 1
            and plain[-2].isalpha()
            and p[:1].islower()
        ):
            md = md[:-1] + m if md.endswith("-") else md + " " + m
            plain = plain[:-1] + p
        else:
            md += " " + m
            plain += " " + p
    return plain, md


def make_text_el(lines, body, heading_sizes, dehyphenate, toc_entries=None):
    tally, chars = Counter(), 0
    for ln in lines:
        for sp in ln["spans"]:
            n = len(sp["text"].strip())
            if n:
                chars += n
                tally[(family(sp["font"]), round(sp["size"] * 2) / 2, span_style(sp)[0])] += n
    if not tally:
        return None
    (fam, size, _), _ = tally.most_common(1)[0]
    mono = sum(n for (_, _, m), n in tally.items() if m)
    is_code = mono >= 0.6 * chars
    ang = math.degrees(math.atan2(lines[0]["dir"][1], lines[0]["dir"][0]))
    rotated = abs(ang) > 3
    body_like = (body is None) or (fam == body["family"] and abs(size - body["size"]) <= 0.75)
    heading = (
        not is_code
        and not rotated
        and body is not None
        and size >= body["size"] * 1.2
        and chars <= 250
    )
    level = 0
    if heading and heading_sizes:
        level = 1 + min(range(len(heading_sizes)), key=lambda i: abs(heading_sizes[i] - size))
    elif heading:
        level = 1

    plain, md = render_text(lines, is_code, heading, dehyphenate)

    # Upgrade heading detection using PDF outline (TOC) when available
    if toc_entries and not is_code and not rotated and chars <= 250:
        norm_p = normalize_title(plain)
        if norm_p:
            for toc_lvl, toc_norm in toc_entries:
                if norm_p == toc_norm or (
                    len(toc_norm) >= 6 and (norm_p.endswith(toc_norm) or toc_norm.endswith(norm_p))
                ):
                    heading = True
                    level = max(1, min(6, toc_lvl))
                    plain, md = render_text(lines, False, True, dehyphenate)
                    break

    bbox = union_b([ln["bbox"] for ln in lines])
    role = "code" if is_code else "heading" if heading else "body" if (body_like and not rotated) else "text"
    return El(
        "text",
        bbox,
        text=plain,
        md=md,
        chars=chars,
        size=size,
        font=fam,
        role=role,
        level=level,
        rotated=rotated,
        body=(body_like and not rotated and not is_code and not heading),
    )


def assess_text_quality(text_els) -> dict[str, Any]:
    """Detect missing/garbled font encodings (broken ToUnicode CMaps, PUA spam, U+FFFD)."""
    full = "\n".join(e.d.get("text", "") for e in text_els)
    non_ws = [c for c in full if not c.isspace()]
    total = len(non_ws)
    if total == 0:
        return {"chars": 0, "healthy": False, "reason": "empty", "bad_ratio": 1.0}

    repl = sum(1 for c in non_ws if c == "\ufffd")
    pua = sum(1 for c in non_ws if (0xE000 <= ord(c) <= 0xF8FF) or (0xF0000 <= ord(c) <= 0xFFFFD))
    ctrl = sum(1 for c in non_ws if ord(c) < 32 or (0x7F <= ord(c) <= 0x9F))
    cid_chars = sum(len(m.group(0)) for m in CID_RE.finditer(full))
    bad = repl + pua + ctrl + cid_chars
    bad_ratio = bad / total

    word_chars = sum(1 for c in non_ws if is_word_char(c))
    word_ratio = word_chars / total

    if bad_ratio >= 0.05:
        return {"chars": total, "healthy": False, "reason": "garbled_encoding", "bad_ratio": round(bad_ratio, 3)}
    if total >= 35 and word_ratio < 0.28:
        return {"chars": total, "healthy": False, "reason": "symbol_garbage", "bad_ratio": round(1.0 - word_ratio, 3)}
    return {"chars": total, "healthy": True, "reason": "ok", "bad_ratio": round(bad_ratio, 3)}


# ----------------------------------------------------------------------------- tables & annotations
def format_table_md(rows: list[list[str]]) -> str:
    if not rows:
        return ""
    ncols = max(len(r) for r in rows)
    clean_rows = []
    for r in rows:
        padded = list(r) + [""] * (ncols - len(r))
        cleaned = [
            re.sub(r"\s*\n\s*", "<br>", (cell or "").strip()).replace("|", r"\|")
            for cell in padded
        ]
        clean_rows.append(cleaned)
    header = "| " + " | ".join(clean_rows[0]) + " |"
    sep = "| " + " | ".join("---" for _ in range(ncols)) + " |"
    body = ["| " + " | ".join(r) + " |" for r in clean_rows[1:]]
    return "\n".join([header, sep] + body)


def extract_tables(page, W, H, pa):
    """Extract structured tables via PyMuPDF find_tables(), guarding against zero-cell tables."""
    if not hasattr(page, "find_tables"):
        return []
    try:
        finder = page.find_tables()
        raw_tables = getattr(finder, "tables", None) or []
    except Exception:
        return []

    table_els = []
    for tbl in raw_tables:
        # Guard against PyMuPDF zero-cell phantom tables (Table.bbox raises ValueError on empty cells)
        cells = getattr(tbl, "cells", None)
        if not cells:
            continue
        try:
            tb = tuple(float(v) for v in tbl.bbox)
        except Exception:
            continue
        tb = (max(0.0, tb[0]), max(0.0, tb[1]), min(W, tb[2]), min(H, tb[3]))
        if area(tb) <= 1.0 or area(tb) >= 0.92 * pa:
            continue
        try:
            rows = tbl.extract() or []
        except Exception:
            continue
        # Drop completely empty rows/columns
        rows = [[(c or "").strip() for c in r] for r in rows if any((c or "").strip() for c in r)]
        if len(rows) < 2:
            continue
        ncols = max(len(r) for r in rows)
        if ncols < 2:
            continue
        non_empty_cells = sum(1 for r in rows for c in r if c)
        if non_empty_cells < 3:
            continue

        md = format_table_md(rows)
        plain = "\n".join("\t".join(r) for r in rows)
        table_els.append(El("table", tb, rows=rows, md=md, text=plain, role="table"))
    return table_els


def extract_annotations(page, W, H):
    """Extract PDF sticky notes / FreeText comments as margin aside elements."""
    annots_out = []
    seen = set()
    try:
        annots = page.annots() or []
    except Exception:
        return []
    for an in annots:
        try:
            info = an.info or {}
            content = (info.get("content") or "").strip()
            if not content:
                continue
            atype = (an.type[1] if an.type and len(an.type) > 1 else "").lower()
            if atype == "popup":
                continue
            r = an.rect
            bb = (max(0.0, r.x0), max(0.0, r.y0), min(W, r.x1), min(H, r.y1))
            key = (round(bb[0], 1), round(bb[1], 1), content)
            if key in seen:
                continue
            seen.add(key)
            author = (info.get("title") or "").strip()
            label = f"**[Note - {author}]:** {content}" if author else f"**[Note]:** {content}"
            el = El(
                "text",
                bb,
                text=content,
                md=label,
                chars=len(content),
                size=9.0,
                font="annot",
                role="annotation",
                level=0,
                rotated=False,
                body=False,
            )
            el.aside = True
            annots_out.append(el)
        except Exception:
            continue
    return annots_out


# ----------------------------------------------------------------------------- reading order
def split_axis(els, axis, min_gap):
    k0, k1 = (0, 2) if axis == 0 else (1, 3)
    srt = sorted(els, key=lambda e: e.bbox[k0])
    groups, end = [[srt[0]]], srt[0].bbox[k1]
    for e in srt[1:]:
        if e.bbox[k0] - end >= min_gap:
            groups.append([e])
            end = e.bbox[k1]
        else:
            groups[-1].append(e)
            end = max(end, e.bbox[k1])
    return groups


def row_sort(els):
    srt = sorted(els, key=lambda e: (e.bbox[1], e.bbox[0]))
    rows = []
    for e in srt:
        if rows:
            rb = union_b([x.bbox for x in rows[-1]])
            ov = min(rb[3], e.bbox[3]) - max(rb[1], e.bbox[1])
            if ov >= 0.5 * min(rb[3] - rb[1], e.bbox[3] - e.bbox[1]):
                rows[-1].append(e)
                continue
        rows.append([e])
    out = []
    for r in rows:
        out += sorted(r, key=lambda e: (round(e.bbox[0] / 10.0), e.bbox[1]))
    return out


def xy_cut(els, min_gutter, min_gap, depth=0):
    if len(els) <= 1 or depth > 40:
        return list(els)
    vg, hg = split_axis(els, 0, min_gutter), split_axis(els, 1, min_gap)
    rb = union_b([e.bbox for e in els])
    rh = max(1.0, rb[3] - rb[1])
    pick = None
    if len(vg) > 1:
        tall = sum(
            1 for g in vg if (lambda b: b[3] - b[1])(union_b([e.bbox for e in g])) >= 0.5 * rh
        )
        if tall >= 2:
            pick = vg                      # real columns beat row cuts
    if pick is None and len(hg) > 1:
        pick = hg
    if pick is None and len(vg) > 1:
        pick = vg
    if pick is None:
        return row_sort(els)
    out = []
    for g in pick:
        out += xy_cut(g, min_gutter, min_gap, depth + 1)
    return out


def main_columns(top_text, body_min_chars=40):
    """x-ranges of the body-text column(s); empty list if the page has no body text."""
    blocks = [e for e in top_text if e.d.get("body") and e.d["chars"] >= body_min_chars]
    if not blocks:
        return []
    rng = []
    for e in sorted(blocks, key=lambda e: e.bbox[0]):
        x0, x1, w = e.bbox[0], e.bbox[2], e.d["chars"]
        bw = max(1.0, x1 - x0)
        best_r = None
        best_ov = 0.0
        for r in rng:
            rw = max(1.0, r[1] - r[0])
            ov = min(r[1], x1) - max(r[0], x0)
            # Only merge blocks that genuinely overlap horizontally; never bridge across gutters
            if ov >= 0.45 * min(rw, bw) and ov > best_ov:
                best_ov = ov
                best_r = r
        if best_r is not None:
            best_r[0] = min(best_r[0], x0)
            best_r[1] = max(best_r[1], x1)
            best_r[2] += w
        else:
            rng.append([x0, x1, w])
    top = max(r[2] for r in rng)
    return [(r[0], r[1]) for r in rng if r[2] >= 0.40 * top]


def order_page(top, W, H, body, cfg):
    """top: top-level elements (no running heads). Returns ordered list."""
    bs = body["size"] if body else 10.0
    min_gutter, min_gap = max(8.0, 0.9 * bs), 1.0
    cols = main_columns([e for e in top if e.kind == "text"])
    if not cols:
        pre_asides = [e for e in top if e.aside]
        main_els = [e for e in top if not e.aside]
        ordered = xy_cut(main_els, min_gutter, min_gap) if main_els else []
        if not pre_asides:
            return ordered
        asides = pre_asides
    else:
        flow, asides = [], []
        for e in top:
            if e.aside:
                asides.append(e)
                continue
            wide = (e.bbox[2] - e.bbox[0]) >= 0.6 * W
            hit = max(x_overlap_frac(e.bbox, (c[0] - 6, 0, c[1] + 6, 1)) for c in cols)
            (flow if (wide or hit >= 0.5) else asides).append(e)
        for a in asides:
            a.aside = True
        ordered = xy_cut(flow, min_gutter, min_gap) if flow else []

    asides.sort(key=lambda e: (e.bbox[1], e.bbox[0]))
    if cfg["asides"] == "end":
        return ordered + asides
    for a in asides:
        best, by = -1, -1e9
        for i, e in enumerate(ordered):
            if not e.aside and e.bbox[1] <= a.bbox[1] + 2 and e.bbox[1] >= by:
                best, by = i, e.bbox[1]
        pos = best + 1
        while pos < len(ordered) and ordered[pos].aside and ordered[pos].bbox[1] <= a.bbox[1]:
            pos += 1
        ordered.insert(pos, a)
    return ordered


# ----------------------------------------------------------------------------- images (atomic IO)
def sha(b):
    return hashlib.sha1(b).hexdigest()[:16]


def write_once(path: Path, data: bytes):
    """Process-safe atomic write so parallel workers never corrupt shared image files."""
    if path.exists():
        return
    tmp = path.parent / f".tmp_{os.getpid()}_{uuid.uuid4().hex[:8]}_{path.name}"
    try:
        tmp.write_bytes(data)
        os.replace(tmp, path)
    except (FileExistsError, PermissionError):
        if not path.exists():
            raise
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


def save_raster(doc, xref, img_dir):
    """Save an embedded raster in original quality. Returns (relpath, w, h) or None."""
    try:
        info = doc.extract_image(xref)
    except Exception:
        return None
    if not info:
        return None
    ext, smask, ncomp = info["ext"], info.get("smask", 0), info.get("colorspace", 3)
    try:
        if smask == 0 and ncomp in (1, 3) and ext in ("png", "jpeg", "jpg"):
            data = info["image"]
            name = f"img_{sha(data)}.{'jpg' if ext == 'jpeg' else ext}"
            write_once(img_dir / name, data)
            return f"images/{name}", info["width"], info["height"]
        pix = fitz.Pixmap(doc, xref)
        if pix.colorspace is None:
            return None
        if pix.alpha:
            pix = fitz.Pixmap(pix, 0)
        if pix.colorspace.n > 3:
            pix = fitz.Pixmap(fitz.csRGB, pix)
        if smask:
            try:
                mask = fitz.Pixmap(doc, smask)
                if (mask.width, mask.height) != (pix.width, pix.height):
                    mask = fitz.Pixmap(mask, pix.width, pix.height)  # resample
                pix = fitz.Pixmap(pix, mask)
            except Exception:
                pass
        data = pix.tobytes("png")
        name = f"img_{sha(data)}.png"
        write_once(img_dir / name, data)
        return f"images/{name}", pix.width, pix.height
    except Exception:
        return None


def render_clip(page, bbox, dpi, max_px, img_dir, name, pad=2.0):
    r = fitz.Rect(bbox[0] - pad, bbox[1] - pad, bbox[2] + pad, bbox[3] + pad)
    r.intersect(page.rect)
    if r.is_empty:
        return None
    m = max(r.width, r.height) * dpi / 72.0
    if m > max_px:
        dpi = dpi * max_px / m
    pix = page.get_pixmap(dpi=dpi, clip=r, alpha=False)
    write_once(img_dir / name, pix.tobytes("png"))
    return f"images/{name}", pix.width, pix.height


# ----------------------------------------------------------------------------- OCR
class Ocr:
    PROSE_PSMS = (1, 3, 4, 6)
    MIN_SCAN_OCR_CHARS = 120
    MIN_SCAN_OCR_WORDS = 15

    def __init__(self, cfg, quiet=False):
        self.engine, self.cache, self.ok = None, {}, False
        self.paddle_v3 = False
        self.cfg = cfg
        mode = cfg["ocr"]
        if mode in ("auto", "tesseract"):
            try:
                import pytesseract

                if cfg.get("tesseract_cmd"):
                    pytesseract.pytesseract.tesseract_cmd = cfg["tesseract_cmd"]
                if cfg.get("tessdata_dir"):
                    tdir = Path(cfg["tessdata_dir"]).resolve()
                    if not tdir.is_dir():
                        raise FileNotFoundError(f"--tessdata-dir not found: {tdir}")
                    os.environ["TESSDATA_PREFIX"] = str(tdir)
                pytesseract.get_tesseract_version()
                avail = self._installed_langs(pytesseract.pytesseract.tesseract_cmd or "tesseract")
                req = [x.strip() for x in cfg["lang"].split("+") if x.strip()]
                missing = [x for x in req if avail is not None and x not in avail]
                if missing:
                    hints = []
                    for m in missing:
                        dup = next((a for a in avail if a.startswith(m + " ")), None)
                        if dup:
                            hints.append(f"found '{dup}' -> rename '{dup}.traineddata' to '{m}.traineddata'")
                    hint_msg = f" Hint: {'; '.join(hints)}." if hints else ""
                    raise RuntimeError(
                        f"missing language data for {', '.join(missing)} "
                        f"(installed: {', '.join(avail) or 'none'}).{hint_msg}"
                    )
                self.engine, self.pt, self.ok = "tesseract", pytesseract, True
            except Exception as e:
                if mode == "tesseract" and not quiet:
                    print(f"[ocr] Tesseract unavailable: {e}", file=sys.stderr)
        if not self.ok and mode in ("auto", "paddle"):
            try:
                from paddleocr import PaddleOCR

                primary_lang = (cfg.get("lang") or "eng").split("+")[0].strip().lower()
                paddle_lang = TESS_TO_PADDLE_LANG.get(primary_lang, primary_lang if len(primary_lang) <= 6 else "en")
                # Support PaddleOCR 3.x API first (use_textline_orientation=False avoids GPU bold-text bug),
                # then fall back to PaddleOCR 2.x API.
                try:
                    self.paddle = PaddleOCR(
                        lang=paddle_lang,
                        use_doc_orientation_classify=False,
                        use_doc_unwarping=False,
                        use_textline_orientation=False,
                    )
                    self.paddle_v3 = hasattr(self.paddle, "predict")
                except TypeError:
                    self.paddle = PaddleOCR(use_angle_cls=True, lang=paddle_lang, show_log=False)
                    self.paddle_v3 = False
                self.engine, self.ok = "paddle", True
            except Exception as e:
                if mode == "paddle" and not quiet:
                    print(f"[ocr] PaddleOCR unavailable: {e}", file=sys.stderr)

    @staticmethod
    def _installed_langs(cmd):
        try:
            res = subprocess.run(
                [cmd, "--list-langs"],
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                check=False,
            )
        except Exception:
            return None
        langs, started = [], False
        for raw in (res.stdout or "").splitlines():
            line = raw.strip()
            if not line:
                continue
            if line.lower().startswith("list of available languages"):
                started = True
                continue
            if started:
                langs.append(line)
        return langs if started else None

    @staticmethod
    def _trim_borders(im, max_frac=0.045):
        """Strip dark scanner frames on white-page scans without cropping text or dark slides."""
        w, h = im.size
        if w < 100 or h < 100:
            return im
        px = im.tobytes()
        step = max(1, len(px) // 2000)
        if sum(px[::step]) / max(1, len(px[::step])) < 165:
            return im
        mw, mh = int(w * max_frac), int(h * max_frac)
        ys, xs = max(1, (h + 3) // 4), max(1, (w + 3) // 4)
        dark_c = lambda x: sum(1 for y in range(0, h, 4) if px[y * w + x] < 130) / ys > 0.35
        dark_r = lambda y: sum(1 for x in range(0, w, 4) if px[y * w + x] < 130) / xs > 0.35
        x0, x1, y0, y1 = 0, w, 0, h
        while x0 < mw and dark_c(x0):
            x0 += 1
        while w - x1 < mw and dark_c(x1 - 1):
            x1 -= 1
        while y0 < mh and dark_r(y0):
            y0 += 1
        while h - y1 < mh and dark_r(y1 - 1):
            y1 -= 1
        if x0:
            x0 = min(mw, x0 + 4)
        if x1 < w:
            x1 = max(w - mw, x1 - 4)
        if y0:
            y0 = min(mh, y0 + 4)
        if y1 < h:
            y1 = max(h - mh, y1 - 4)
        return im.crop((x0, y0, x1, y1)) if (x0, y0, x1, y1) != (0, 0, w, h) else im

    @staticmethod
    def _load_gray_trimmed(path):
        from PIL import Image

        im = Image.open(path)
        if im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info):
            im = im.convert("RGBA")
            bg = Image.new("RGBA", im.size, (255, 255, 255, 255))
            bg.alpha_composite(im)
            im = bg
        im = im.convert("L")
        w, h = im.size
        if min(w, h) < 24:
            return None
        return Ocr._trim_borders(im)

    @staticmethod
    def _deskew(im):
        """Correct slight scan tilt (-3°..+3°) via horizontal projection variance."""
        from PIL import Image

        w, h = im.size
        if min(w, h) < 200:
            return im
        scale = min(1.0, 420.0 / max(w, h))
        small = im.resize((max(32, int(w * scale)), max(32, int(h * scale))), Image.BILINEAR)
        # Binarize ink=1, bg=0
        try:
            import numpy as np

            arr = np.asarray(small, dtype=np.uint8)
            thr = max(80, min(210, int(arr.mean() - 18)))
            ink = Image.fromarray(((arr < thr).astype(np.uint8) * 255), mode="L")
            use_np = True
        except Exception:
            ink = small.point(lambda p: 255 if p < 180 else 0)
            use_np = False

        def row_var(img_obj):
            if use_np:
                a = np.asarray(img_obj, dtype=np.float32)
                return float(np.var(a.mean(axis=1)))
            sw, sh = img_obj.size
            b = img_obj.tobytes()
            means = [sum(b[y * sw : (y + 1) * sw]) / sw for y in range(0, sh, 2)]
            if not means:
                return 0.0
            mu = sum(means) / len(means)
            return sum((m - mu) ** 2 for m in means) / len(means)

        zero_var = row_var(ink)
        if zero_var <= 1.0:
            return im
        best_angle, best_var = 0.0, zero_var
        for angle in (-3.0, -2.5, -2.0, -1.5, -1.0, -0.5, 0.5, 1.0, 1.5, 2.0, 2.5, 3.0):
            rot = ink.rotate(angle, resample=Image.BILINEAR, fillcolor=0)
            v = row_var(rot)
            if v > best_var:
                best_var, best_angle = v, angle
        if abs(best_angle) >= 0.5 and best_var > zero_var * 1.08:
            return im.rotate(best_angle, resample=Image.BICUBIC, expand=True, fillcolor=255)
        return im

    @staticmethod
    def _enhance_contrast(im, scan=False):
        """Normalize dark backgrounds, uneven scan illumination, and contrast."""
        from PIL import Image, ImageFilter, ImageOps, ImageStat

        if ImageStat.Stat(im).mean[0] < 110:  # light text on dark background
            im = ImageOps.invert(im)
        if scan:
            try:
                import numpy as np

                radius = max(25, min(65, min(im.size) // 35))
                bg = im.filter(ImageFilter.BoxBlur(radius=radius))
                if ImageStat.Stat(bg).stddev[0] > 16.0:
                    arr = np.asarray(im, dtype=np.float32)
                    bg_arr = np.maximum(np.asarray(bg, dtype=np.float32), 1.0)
                    norm = np.clip((arr / bg_arr) * 245.0, 0, 255).astype(np.uint8)
                    im = Image.fromarray(norm, mode="L")
            except Exception:
                pass
        return ImageOps.autocontrast(im, cutoff=1)

    @staticmethod
    def _prep_slice(im, scan=False):
        """Upscale, deskew, flatten lighting, and pad a single page or diagram slice."""
        from PIL import Image, ImageOps

        w, h = im.size
        if min(w, h) < 24:
            return None
        target_max = 2800.0 if scan else 1800.0
        if max(w, h) < target_max:
            s = min(3.0, target_max / max(w, h))
            im = im.resize((int(w * s), int(h * s)), Image.LANCZOS)
        if scan:
            im = Ocr._deskew(im)
        im = Ocr._enhance_contrast(im, scan=scan)
        return ImageOps.expand(im, border=24, fill=255)

    @staticmethod
    def _split_two_page_spread(im):
        """
        Split a landscape 2-page book scan along its quietest center gutter (minimum vertical
        ink-transition energy). Handles both bright gutters AND dark spine shadows, and refuses
        to slice wide single pages or sideways scans lacking a real text-free gutter.
        """
        w, h = im.size
        if w <= int(h * 1.18):
            return [im]

        gray = im.convert("L")
        px = gray.load()
        step_y = max(2, h // 160)
        y_top, y_bot = int(h * 0.08), int(h * 0.92)
        if y_bot - y_top < step_y * 4:
            return [im]

        def col_energy(x):
            total = 0
            prev = px[x, y_top]
            for y in range(y_top + step_y, y_bot, step_y):
                cur = px[x, y]
                diff = abs(cur - prev)
                if diff > 12:
                    total += diff
                prev = cur
            return total

        # Sample baseline text energy across left and right halves
        left_energies = [col_energy(x) for x in range(int(w * 0.12), int(w * 0.40), max(2, w // 120))]
        right_energies = [col_energy(x) for x in range(int(w * 0.60), int(w * 0.88), max(2, w // 120))]
        if not left_energies or not right_energies:
            return [im]
        left_med = sorted(left_energies)[len(left_energies) // 2]
        right_med = sorted(right_energies)[len(right_energies) // 2]
        side_ref = max(left_med, right_med)
        # Require actual content on both halves
        if side_ref < 120 or min(left_med, right_med) < 0.12 * side_ref:
            return [im]

        lo, hi = int(w * 0.43), int(w * 0.57)
        mid = w / 2.0
        best_x = w // 2
        best_score = float("inf")
        best_raw_energy = float("inf")
        for x in range(lo, hi):
            # 3-pixel window smoothing suppresses single-pixel speckle
            e = (col_energy(max(0, x - 1)) + col_energy(x) + col_energy(min(w - 1, x + 1))) / 3.0
            # Slight tie-breaker favoring center
            center_penalty = 1.0 + 0.15 * abs(x - mid) / max(1.0, (hi - lo))
            score = e * center_penalty
            if score < best_score:
                best_score = score
                best_x = x
                best_raw_energy = e

        # Only split if the center gutter is substantially quieter than the text columns
        if best_raw_energy > 0.38 * side_ref:
            return [im]

        left = Ocr._trim_borders(im.crop((0, 0, best_x, h)), max_frac=0.03)
        right = Ocr._trim_borders(im.crop((best_x, 0, w, h)), max_frac=0.03)
        return [left, right]

    def _effective_psm(self, scan):
        if self.cfg.get("psm") is not None:
            return int(self.cfg["psm"])
        # PSM 3 (auto page segmentation) preserves multi-column scans; PSM 11 for sparse diagrams
        return 3 if scan else 11

    @classmethod
    def _usable_scan_text(cls, result):
        if not result or not result.get("text"):
            return False
        text = result["text"]
        alnum_chars = sum(is_word_char(char) for char in text)
        words = len(re.findall(r"\S+", text))
        conf = float(result.get("conf") or 0.0)
        # Full page OR clean short page (title page, chapter opener, short ending page)
        if alnum_chars >= cls.MIN_SCAN_OCR_CHARS and words >= cls.MIN_SCAN_OCR_WORDS and conf >= 45.0:
            return True
        if alnum_chars >= 20 and words >= 3 and conf >= 72.0:
            return True
        return False

    @staticmethod
    def _scan_text_score(result):
        """Confidence-weighted score so sideways garbage cannot beat clean short pages."""
        if not result or not result.get("text"):
            return (0.0, 0, 0.0)
        text = result["text"]
        alnum = sum(is_word_char(char) for char in text)
        words = len(re.findall(r"\S+", text))
        conf = float(result.get("conf") or 0.0)
        weighted = round(alnum * (max(conf, 1.0) / 100.0) ** 1.5, 2)
        return (weighted, words, conf)

    def _recognize(self, raw_im, scan, psm):
        # Split 2-page spreads BEFORE upscaling so each half-page gets full target resolution
        slices = self._split_two_page_spread(raw_im) if scan else [raw_im]
        parts, confs = [], []
        for piece in slices:
            prepped = self._prep_slice(piece, scan=scan)
            if prepped is None:
                continue
            part = (
                self._tess(prepped, psm)
                if self.engine == "tesseract"
                else self._paddle(prepped)
            )
            if part and part.get("text"):
                parts.append(part["text"])
                confs.append(part["conf"])
        if not parts:
            return None
        return {
            "text": "\n\n".join(parts),
            "conf": round(sum(confs) / len(confs), 1),
        }

    def _orientation_rotation(self, im):
        """Return Tesseract's suggested clockwise correction, when confident."""
        if self.engine != "tesseract":
            return None
        try:
            orientation = self.pt.image_to_osd(im, output_type=self.pt.Output.DICT)
            rotation = int(orientation.get("rotate", 0)) % 360
            confidence = float(orientation.get("orientation_conf", 0.0))
            if rotation in (90, 180, 270) and confidence >= 2.5:
                return rotation
        except Exception:
            return None
        return None

    def run(self, abs_path, scan=False):
        """Return {'text','conf'} or None. Low-confidence / non-text-like output is discarded."""
        if not self.ok:
            return None
        psm = self._effective_psm(scan)
        key = (str(abs_path), psm if self.engine == "tesseract" else 0, bool(scan))
        if key in self.cache:
            return self.cache[key]
        res = None
        try:
            raw_im = self._load_gray_trimmed(abs_path)
            if raw_im is not None:
                res = self._recognize(raw_im, scan, psm)
                if scan and not self._usable_scan_text(res):
                    suggested_rotation = self._orientation_rotation(raw_im)
                    if suggested_rotation is not None:
                        angles = [(-suggested_rotation) % 360]
                    else:
                        angles = [90, 270]

                    best_result = res
                    best_image = raw_im
                    base_conf = float((res or {}).get("conf") or 0.0)
                    base_alnum = sum(is_word_char(c) for c in (res or {}).get("text", ""))

                    # Only accept a rotated candidate if it meaningfully beats upright output
                    # and meets minimum confidence (guards clean short pages from rotated junk).
                    for angle in angles:
                        candidate_image = raw_im.rotate(angle, expand=True)
                        candidate = self._recognize(candidate_image, scan, psm)
                        cand_conf = float((candidate or {}).get("conf") or 0.0)
                        if cand_conf < 55.0 and base_alnum >= 10 and base_conf >= 55.0:
                            continue
                        if self._scan_text_score(candidate) > self._scan_text_score(best_result):
                            best_result = candidate
                            best_image = candidate_image

                    # Bounded PSM fallbacks for stubborn single-column or uniform scans
                    if self.engine == "tesseract" and not self._usable_scan_text(best_result):
                        for alt_psm in (4, 6):
                            if alt_psm == psm:
                                continue
                            alternate = self._recognize(best_image, scan, alt_psm)
                            if self._scan_text_score(alternate) > self._scan_text_score(best_result):
                                best_result = alternate
                            if self._usable_scan_text(best_result):
                                break
                    res = best_result
        except Exception as e:
            print(f"[ocr] failed on {abs_path}: {e}", file=sys.stderr)
        self.cache[key] = res
        return res

    def _tess(self, im, psm=None):
        psm = self._effective_psm(False) if psm is None else int(psm)
        d = self.pt.image_to_data(
            im,
            lang=self.cfg["lang"],
            config=f"--psm {psm}",
            output_type=self.pt.Output.DICT,
        )
        raw_lines = defaultdict(list)
        min_conf = float(self.cfg["ocr_conf"])
        rescue_conf = max(12.0, min_conf - 20.0)

        for i, t in enumerate(d["text"]):
            t = (t or "").strip()
            try:
                conf = float(d["conf"][i])
            except Exception:
                conf = -1.0
            if t and conf >= rescue_conf:
                raw_lines[(d["block_num"][i], d["par_num"][i], d["line_num"][i])].append(
                    (d["left"][i], d["top"][i], t, conf)
                )

        rows = []
        for (blk, par, ln), ws in raw_lines.items():
            ws.sort(key=lambda w: w[0])
            line_mean = sum(w[3] for w in ws) / len(ws)
            # Keep rescued low-conf words (e.g. technical terms/numbers/diacritics) on strong lines
            kept = ws if line_mean >= max(60.0, min_conf + 20.0) else [w for w in ws if w[3] >= min_conf]
            if not kept:
                continue
            txt = " ".join(w[2] for w in kept)
            word_n = sum(is_word_char(c) for c in txt)
            if word_n >= 2 or (any(is_word_char(c) for c in txt) and len(txt) <= 4):
                rows.append((blk, par, ln, min(w[1] for w in kept), kept[0][0], txt, [w[3] for w in kept]))

        if psm not in self.PROSE_PSMS:
            rows.sort(key=lambda r: (r[3], r[4]))
            return self._finish([r[5] for r in rows], [c for r in rows for c in r[6]])

        # Preserve Tesseract's block/paragraph/line ordering (which respects columns in PSM 3)
        rows.sort(key=lambda r: (r[0], r[1], r[2]))
        dehyphenate = self.cfg.get("dehyphenate", True)
        paragraphs, confs, prev_bp, buf = [], [], None, []

        def _join_buf(lines_buf):
            joined = ""
            for idx, ln_txt in enumerate(lines_buf):
                if idx == 0:
                    joined = ln_txt
                elif (
                    dehyphenate
                    and joined.endswith("-")
                    and not joined.endswith("--")
                    and len(joined) > 1
                    and joined[-2].isalpha()
                    and ln_txt[:1].islower()
                ):
                    joined = joined[:-1] + ln_txt
                else:
                    joined += " " + ln_txt
            return joined

        def _flush_buf():
            if buf:
                paragraphs.append(_join_buf(buf))
                buf.clear()

        for blk, par, _ln, _top, _left, txt, wconfs in rows:
            bp = (blk, par)
            if prev_bp is not None and bp != prev_bp:
                _flush_buf()
            is_short_heading = (
                len(txt) <= 45
                and not txt.endswith((".", "!", "?", "።", "::", ",", "፣", ";", "-"))
            )
            if is_short_heading and not buf:
                paragraphs.append(txt)
            elif is_short_heading and buf and buf[-1].endswith((".", "!", "?", "።", "::")):
                _flush_buf()
                paragraphs.append(txt)
            else:
                buf.append(txt)
            confs.extend(wconfs)
            prev_bp = bp
        _flush_buf()

        out_lines = []
        for idx, para in enumerate(paragraphs):
            if idx > 0:
                out_lines.append("")
            out_lines.append(para)
        return self._finish(out_lines, confs)

    def _paddle(self, im):
        import numpy as np

        arr = np.array(im.convert("RGB"))
        rows = []
        min_conf = float(self.cfg["ocr_conf"])

        if self.paddle_v3:
            out = self.paddle.predict(arr)
            for item in out or []:
                data = item if isinstance(item, dict) else (getattr(item, "json", None) or {})
                if isinstance(data, dict) and "res" in data and isinstance(data["res"], dict):
                    data = data["res"]
                texts = data.get("rec_texts") or []
                scores = data.get("rec_scores") or []
                polys = data.get("rec_polys") or data.get("dt_polys") or []
                boxes = data.get("rec_boxes") or []
                for idx, txt in enumerate(texts):
                    txt = (txt or "").strip()
                    conf = float(scores[idx]) * 100.0 if idx < len(scores) else 0.0
                    if not txt or conf < min_conf:
                        continue
                    if idx < len(boxes) and len(boxes[idx]) >= 4:
                        x0, y0 = float(boxes[idx][0]), float(boxes[idx][1])
                    elif idx < len(polys) and len(polys[idx]) > 0:
                        y0 = float(min(p[1] for p in polys[idx]))
                        x0 = float(min(p[0] for p in polys[idx]))
                    else:
                        x0, y0 = 0.0, float(idx)
                    rows.append((y0, x0, txt, conf))
        else:
            out = self.paddle.ocr(arr, cls=True)
            for page in out or []:
                for box, (txt, conf) in page or []:
                    if conf * 100 >= min_conf and txt.strip():
                        rows.append((min(p[1] for p in box), min(p[0] for p in box), txt.strip(), conf * 100))

        rows.sort()
        return self._finish([r[2] for r in rows], [r[3] for r in rows])

    @staticmethod
    def _finish(lines, confs):
        text = "\n".join(lines).strip()
        if not text or not confs:
            return None
        non_ws = len(text.replace("\n", "").replace(" ", ""))
        alnum = sum(is_word_char(c) for c in text)
        mean_conf = round(sum(confs) / len(confs), 1)
        # Keep symbol-rich code/math blocks when OCR confidence is strong
        if alnum < 2:
            return None
        if non_ws > 0 and alnum < 0.25 * non_ws and mean_conf < 70.0:
            return None
        return {"text": text, "conf": mean_conf}


# ----------------------------------------------------------------------------- vector analysis
def organic_count(items):
    """curves and non-axis-aligned strokes = arrows, bubbles, hand-drawn shapes."""
    n = 0
    for it in items:
        k = it[0]
        if k == "c":
            n += 1
        elif k == "l":
            if min(abs(it[2].x - it[1].x), abs(it[2].y - it[1].y)) > 0.75:
                n += 1
        elif k == "qu":
            q = it[1]
            pts = [q.ul, q.ur, q.lr, q.ll]
            if any(min(abs(a.x - b.x), abs(a.y - b.y)) > 0.75 for a, b in zip(pts, pts[1:] + pts[:1])):
                n += 1
    return n


def analyse_vectors(page, pa, text_els, cfg, table_bboxes=()):
    """Returns (figure_bboxes, container_bboxes), excluding strokes belonging to tables."""
    try:
        raw = page.get_drawings()
    except Exception:
        return [], []
    dr = []
    for d in raw:
        fill, stroke, r = d.get("fill"), d.get("color"), d["rect"]
        if fill is None and stroke is None:
            continue
        if fill is not None and stroke is None and len(fill) in (1, 3) and all(c >= 0.97 for c in fill):
            continue                                            # white knock-out, invisible
        if d.get("fill_opacity", 1) == 0 and d.get("stroke_opacity", 1) == 0:
            continue
        bb = (r.x0 - 0.5, r.y0 - 0.5, r.x1 + 0.5, r.y1 + 0.5)
        if area(bb) >= 0.85 * pa:
            continue                                            # page frame / background fill
        if table_bboxes and any(frac_inside(bb, tb) >= 0.75 for tb in table_bboxes):
            continue                                            # grid lines of an extracted table
        dr.append((bb, organic_count(d["items"])))
    if not dr:
        return [], []
    figs, conts = [], []
    for members in cluster_rects([x[0] for x in dr], cfg["vec_gap"]):
        D = [dr[i] for i in members]
        B = union_b([x[0] for x in D])
        if area(B) >= 0.8 * pa or max(B[2] - B[0], B[3] - B[1]) < 6:
            continue
        if table_bboxes and any(frac_inside(B, tb) >= 0.65 for tb in table_bboxes):
            continue
        txt = sum(t.d["chars"] for t in text_els if frac_inside(t.bbox, B) >= 0.6)
        if len(D) == 1:
            inner = [] if txt >= 20 else D
        else:
            inner = [x for x in D if area(x[0]) < 0.75 * area(B)]
        organic = sum(x[1] for x in inner)
        n_inner = len(inner)
        if organic == 0 and n_inner < 10:
            conts.append(B)                                     # boxes, rules, small callout frames
        elif txt >= 20 and n_inner <= 2:
            conts.append(B)                                     # speech bubble / callout shape
        else:
            figs.append(B)
    return figs, conts


# ----------------------------------------------------------------------------- page
def process_page(doc, pno, cfg, info, ocr):
    page = doc[pno]
    W, H = page.rect.width, page.rect.height
    pa = max(1.0, W * H)
    out = Path(cfg["out"])
    img_dir = out / "images"
    body, hs = info["body"], info["heading_sizes"]
    toc_entries = (info.get("toc_by_page") or {}).get(pno + 1) or []
    running_templates = info.get("running_templates") or set()
    skipped = []

    # 1. native text
    text_els = []
    for b in page.get_text("dict", flags=TEXT_FLAGS)["blocks"]:
        if b.get("type") != 0:
            continue
        ls = [x for x in (norm_line(l) for l in b["lines"]) if x]
        if not ls:
            continue
        for sub in segment(ls):
            e = make_text_el(sub, body, hs, cfg["dehyphenate"], toc_entries=toc_entries)
            if e:
                text_els.append(e)

    text_quality = assess_text_quality(text_els)
    n_chars = text_quality["chars"]
    has_good_native_text = text_quality["healthy"] and n_chars >= 40
    text_only_scan = bool(cfg.get("text_only_scanned_pdf"))
    force_ocr = bool(cfg.get("force_ocr"))

    # 1b. born-digital tables (before vector analysis so grids don't become PNGs)
    table_els = []
    if cfg.get("extract_tables", True) and text_quality["healthy"] and n_chars >= 15:
        table_els = extract_tables(page, W, H, pa)
        if table_els:
            table_boxes = [t.bbox for t in table_els]
            text_els = [
                t for t in text_els
                if not any(frac_inside(t.bbox, tb) >= 0.6 for tb in table_boxes)
            ]
    table_bboxes = [t.bbox for t in table_els]

    # 1c. PDF annotations (sticky notes, FreeText comments)
    annot_els = extract_annotations(page, W, H) if cfg.get("include_annots", True) else []

    # 2. rasters
    rasters = []
    for im in page.get_image_info(xrefs=True):
        bb = tuple(im["bbox"])
        w, h = bb[2] - bb[0], bb[3] - bb[1]
        xr = im.get("xref", 0)
        if min(w, h) < cfg["min_pt"]:
            skipped.append({"reason": "tiny", "xref": xr, "bbox": [round(v, 1) for v in bb]})
            continue
        bb = (max(0.0, bb[0]), max(0.0, bb[1]), min(W, bb[2]), min(H, bb[3]))
        if xr and xr in info["recurring"] and not cfg["keep_recurring"]:
            if text_only_scan and area(bb) >= SCAN_SPREAD_COVERAGE_THRESHOLD * pa:
                pass
            else:
                if not text_only_scan:
                    r = save_raster(doc, xr, img_dir)
                    skipped.append({
                        "reason": "recurring",
                        "xref": xr,
                        "file": r[0] if r else None,
                        "bbox": [round(v, 1) for v in bb],
                    })
                else:
                    skipped.append({
                        "reason": "recurring_text_only",
                        "xref": xr,
                        "bbox": [round(v, 1) for v in bb],
                    })
                continue
        rasters.append({"bbox": bb, "xref": xr, "bg": area(bb) >= 0.8 * pa})

    # 3. vectors
    vec_figs, containers = analyse_vectors(page, pa, text_els, cfg, table_bboxes=table_bboxes)

    dominant_rasters = [
        r for r in rasters
        if area(r["bbox"]) >= SCAN_IMAGE_COVERAGE_THRESHOLD * pa
        and (r["bbox"][2] - r["bbox"][0]) >= SCAN_IMAGE_WIDTH_RATIO * W
        and (r["bbox"][3] - r["bbox"][1]) >= SCAN_IMAGE_HEIGHT_RATIO * H
    ]

    # Detect tiled/striped scanned pages (e.g., 20 horizontal JBIG2/CCITT strips covering the page)
    total_raster_cov = union_coverage_frac([r["bbox"] for r in rasters], W, H) if rasters else 0.0
    is_striped_scan = (
        not dominant_rasters
        and len(rasters) >= 2
        and total_raster_cov >= SCAN_IMAGE_COVERAGE_THRESHOLD
        and (not has_good_native_text or force_ocr)
    )
    is_scan_page = bool(dominant_rasters) or is_striped_scan or (n_chars < 15 and bool(rasters))
    is_garbled_digital = (
        not is_scan_page
        and n_chars >= 15
        and not text_quality["healthy"]
        and ocr.ok
    )

    def do_ocr(path, scan=False):
        return ocr.run(out / path, scan=scan) if ocr.ok else None

    if is_scan_page:
        logger.info(
            "PDF page raster classification: page=%d scan_candidate=true striped=%s "
            "native_text_chars=%d native_healthy=%s raster_coverage=%.3f",
            pno + 1,
            is_striped_scan,
            n_chars,
            text_quality["healthy"],
            total_raster_cov,
        )

    visual, bg_els = [], []

    # Fast path A: Striped/tiled scan -> render full composite once & OCR it
    if is_striped_scan:
        scan_bb = union_b([r["bbox"] for r in rasters])
        saved = render_clip(page, scan_bb, cfg["dpi"], cfg["max_px"], img_dir, f"scan_p{pno + 1:04d}_composite.png")
        if saved is not None:
            o = do_ocr(saved[0], scan=True)
            ocr_usable = Ocr._usable_scan_text(o)
            bg_els.append(El(
                "image",
                scan_bb,
                file=saved[0],
                px=[saved[1], saved[2]],
                role="scan",
                ocr=o,
                scan=True,
                ocr_usable=ocr_usable,
                ocr_incomplete=not ocr_usable,
                native_text_trusted=False,
            ))

    # Fast path B: Born-digital page with broken/garbled custom font CMap -> render & OCR recovery
    elif is_garbled_digital:
        logger.warning(
            "PDF page garbled native text detected: page=%d reason=%s bad_ratio=%.3f -> OCR fallback",
            pno + 1,
            text_quality["reason"],
            text_quality["bad_ratio"],
        )
        saved = render_clip(page, (0, 0, W, H), cfg["dpi"], cfg["max_px"], img_dir, f"ocr_garbled_p{pno + 1:04d}.png")
        if saved is not None:
            o = do_ocr(saved[0], scan=True)
            if o and o.get("text", "").strip():
                text_els = [El(
                    "text",
                    (0, 0, W, H),
                    text=o["text"],
                    md=o["text"],
                    chars=len(o["text"]),
                    size=body["size"] if body else 10.0,
                    font="ocr_fallback",
                    role="body",
                    level=0,
                    rotated=False,
                    body=True,
                )]
                table_els = []

    # Standard visual + raster pipeline (when not collapsed into a single striped scan)
    if not is_striped_scan:
        dominant_ids = {id(r) for r in dominant_rasters}
        items = [
            ("r", r) for r in rasters if not r["bg"] and id(r) not in dominant_ids
        ] + [("v", {"bbox": b}) for b in vec_figs]
        comps = []
        for members in cluster_rects([it[1]["bbox"] for it in items], cfg["merge_tol"]):
            ms = [items[i] for i in members]
            if len(ms) > 1 and area(union_b([m[1]["bbox"] for m in ms])) > cfg["max_fig_frac"] * pa:
                comps += [[m] for m in ms]
            else:
                comps.append(ms)
        comps.extend([[("r", r)] for r in dominant_rasters if not r["bg"]])
        comps.sort(key=lambda c: (union_b([m[1]["bbox"] for m in c])[1], union_b([m[1]["bbox"] for m in c])[0]))

        k = 0
        for ms in comps:
            k += 1
            bb = union_b([m[1]["bbox"] for m in ms])
            if len(ms) == 1 and ms[0][0] == "r":
                r = ms[0][1]
                is_scan = is_scan_page and area(bb) >= 0.25 * pa
                trust_native = is_scan and has_good_native_text and not force_ocr

                saved = None if (
                    text_only_scan or cfg["raster_mode"] == "render" or not r["xref"]
                ) else save_raster(doc, r["xref"], img_dir)
                if saved is None:
                    saved = render_clip(page, bb, cfg["dpi"], cfg["max_px"], img_dir, f"img_p{pno + 1:04d}_{k:02d}.png")
                if saved is None:
                    continue

                if trust_native:
                    o, ocr_usable = None, False
                else:
                    is_scan_ocr = is_scan or text_only_scan
                    o = (
                        do_ocr(saved[0], scan=is_scan_ocr)
                        if min(bb[2] - bb[0], bb[3] - bb[1]) >= cfg["ocr_min_pt"]
                        else None
                    )
                    ocr_usable = Ocr._usable_scan_text(o) if is_scan else False

                visual.append(El(
                    "image",
                    bb,
                    file=saved[0],
                    px=[saved[1], saved[2]],
                    role="scan" if is_scan else "image",
                    ocr=o,
                    scan=is_scan,
                    ocr_usable=ocr_usable,
                    ocr_incomplete=is_scan and not trust_native and not ocr_usable,
                    native_text_trusted=trust_native,
                ))
                continue

            parts, part_ocr = [], []
            for kind, r in ms:
                if kind == "r" and cfg["save_parts"] and r["xref"]:
                    s = save_raster(doc, r["xref"], img_dir)
                    if s:
                        parts.append(s[0])
                        o = do_ocr(s[0])
                        if o:
                            part_ocr.append(o)
            saved = render_clip(page, bb, cfg["dpi"], cfg["max_px"], img_dir, f"fig_p{pno + 1:04d}_{k:02d}.png")
            if saved is None:
                continue
            figure_ocr = do_ocr(saved[0], scan=True) if text_only_scan else None
            visual.append(El(
                "figure",
                bb,
                file=saved[0],
                px=[saved[1], saved[2]],
                role="figure",
                parts=parts,
                ocr_parts=part_ocr,
                vector_only=not parts,
                ocr=figure_ocr,
                inner_text=[],
            ))

        # 5. attach text that lives inside figures
        for fg in [v for v in visual if v.kind == "figure"]:
            inside = [
                t for t in text_els
                if frac_inside(t.bbox, fg.bbox) >= 0.6
                and not (t.d["role"] == "body" and t.d["chars"] > 200)
            ]
            for t in inside:
                text_els.remove(t)
            fg.d["inner_text"] = [t.d["text"] for t in xy_cut(inside, 6.0, 1.0)]
            if fg.d["vector_only"] and not inside and not fg.d.get("ocr"):
                fg.d["ocr"] = do_ocr(fg.d["file"]) if (ocr.ok and area(fg.bbox) > 40 * 40) else None

        # 6. backgrounds (full-page rasters) with indexed filenames to avoid collisions
        bg_idx = 0
        for r in rasters:
            if r["bg"] and r["xref"]:
                bg_idx += 1
                scan = is_scan_page
                trust_native = scan and has_good_native_text and not force_ocr
                s = (
                    render_clip(
                        page, r["bbox"], cfg["dpi"], cfg["max_px"], img_dir,
                        f"ocr_p{pno + 1:04d}_bg_{bg_idx:02d}.png",
                    )
                    if text_only_scan
                    else save_raster(doc, r["xref"], img_dir)
                )
                if s:
                    if trust_native:
                        o, ocr_usable = None, False
                    else:
                        o = do_ocr(s[0], scan=scan or text_only_scan)
                        ocr_usable = Ocr._usable_scan_text(o) if scan else False
                    bg_els.append(El(
                        "image",
                        r["bbox"],
                        file=s[0],
                        px=[s[1], s[2]],
                        role="scan" if scan else "background",
                        ocr=o,
                        scan=scan,
                        ocr_usable=ocr_usable,
                        ocr_incomplete=scan and not trust_native and not ocr_usable,
                        native_text_trusted=trust_native,
                    ))

    # Drop hidden PDF text layers behind scan OCR ONLY when we actually ran OCR and recovered text
    scan_elements = [e for e in visual + bg_els if e.d.get("scan") and not e.d.get("native_text_trusted")]
    ocr_backed_elements = [
        e for e in visual + bg_els
        if not e.d.get("native_text_trusted") and (e.d.get("ocr") or {}).get("text", "").strip()
    ]
    if text_only_scan:
        scan_boxes = [e.bbox for e in ocr_backed_elements]
    else:
        scan_boxes = [
            e.bbox for e in scan_elements
            if e.d.get("ocr_usable") or (not text_quality["healthy"] and (e.d.get("ocr") or {}).get("text", "").strip())
        ]
    if scan_boxes:
        text_els = [
            text_el for text_el in text_els
            if not any(frac_inside(text_el.bbox, box) >= 0.8 for box in scan_boxes)
        ]

    logged_ocr_elements = ocr_backed_elements if text_only_scan else scan_elements
    for element in logged_ocr_elements:
        ocr_result = element.d.get("ocr") or {}
        ocr_text = ocr_result.get("text", "")
        logger.info(
            "PDF page OCR result: page=%d status=%s chars=%d confidence=%s image_retained=%s",
            pno + 1,
            "text_recovered" if ocr_text.strip() else "no_text_recovered",
            sum(is_word_char(char) for char in ocr_text),
            ocr_result.get("conf", "unavailable"),
            not text_only_scan and not element.d.get("ocr_usable"),
        )

    # 7. atomic groups: boxes / sticky notes / text on pictures
    els = text_els + table_els + annot_els + [v for v in visual]
    cont = [(c, None) for c in containers] + [(v.bbox, v) for v in visual if v.kind == "image"]
    gid = 0
    for cb, selfel in sorted(cont, key=lambda c: area(c[0])):
        if area(cb) >= 0.6 * pa:
            continue
        members = [
            e for e in els
            if e is not selfel and e.kind != "table" and frac_inside(e.bbox, cb) >= 0.8
        ]
        total = members + ([selfel] if selfel is not None and selfel in els else [])
        if len(total) < 2:
            continue
        chars = sum(e.d.get("chars", 0) for e in total if e.kind == "text")
        if n_chars > 200 and chars > 0.7 * n_chars:
            continue
        gid += 1
        g = El("group", union_b([cb] + [e.bbox for e in total]), gid=gid)
        g.kids = total
        els = [e for e in els if e not in total] + [g]

    # 8. running heads / page numbers (cross-page template + standalone page-number aware)
    heads, top = [], []
    bs = body["size"] if body else 10.0
    for e in els:
        in_top = e.bbox[3] <= 0.08 * H
        in_bot = e.bbox[1] >= 0.92 * H
        if (
            e.kind == "text"
            and e.d.get("role") != "annotation"
            and e.d["size"] <= bs * 1.15
            and e.d["chars"] <= 120
            and (in_top or in_bot)
        ):
            band = "top" if in_top else "bot"
            norm_t = normalize_running_text(e.d["text"])
            is_running = (
                is_standalone_page_number(e.d["text"])
                or (band, norm_t) in running_templates
                # Fallback heuristic only for single-page / tiny PDFs with no sampled templates
                or (not running_templates and info.get("pages", 0) < 4 and (e.bbox[3] <= 0.05 * H or e.bbox[1] >= 0.95 * H) and e.d["chars"] <= 60)
            )
            if is_running:
                e.d["role"] = "running_head"
                heads.append(e)
                continue
        top.append(e)

    ordered = order_page(top, W, H, body, cfg)

    # flatten
    flat = []

    def walk(lst, group, aside):
        for e in lst:
            if e.kind == "group":
                kids = xy_cut(e.kids, max(6.0, 0.6 * bs), 1.0)
                walk(kids, e.d["gid"], aside or e.aside)
            else:
                flat.append((e, group, aside or e.aside))

    walk(bg_els + ordered, None, False)
    elements = []
    for i, (e, group, aside) in enumerate(flat, 1):
        d = {
            "order": i,
            "type": e.kind,
            "role": e.d.get("role"),
            "bbox": [round(v, 1) for v in e.bbox],
            "aside": bool(aside),
            "group": group,
        }
        if e.kind == "text":
            d.update(text=e.d["text"], md=e.d["md"], level=e.d["level"], font=e.d["font"], size=e.d["size"])
        elif e.kind == "table":
            d.update(text=e.d["text"], md=e.d["md"], rows=e.d["rows"])
        else:
            d.update(file=e.d["file"], px=e.d["px"], ocr=e.d.get("ocr"))
            if e.d.get("scan"):
                d.update(
                    scan=True,
                    ocr_usable=bool(e.d.get("ocr_usable")),
                    ocr_incomplete=bool(e.d.get("ocr_incomplete")),
                    native_text_trusted=bool(e.d.get("native_text_trusted")),
                )
            if e.kind == "figure":
                d.update(parts=e.d["parts"], ocr_parts=e.d["ocr_parts"], inner_text=e.d["inner_text"])
        elements.append(d)
    head_d = [{"text": h.d["text"], "bbox": [round(v, 1) for v in h.bbox]} for h in heads]

    if cfg["debug"]:
        debug_overlay(page, ordered, heads, out / "debug" / f"page_{pno + 1:04d}.png")
    return {
        "page": pno + 1,
        "width": round(W, 1),
        "height": round(H, 1),
        "elements": elements,
        "running_heads": head_d,
        "skipped": skipped,
    }


def debug_overlay(page, ordered, heads, path):
    col = {
        "text": (0.85, 0.1, 0.1),
        "table": (0.55, 0.1, 0.75),
        "image": (0.1, 0.55, 0.1),
        "figure": (0.1, 0.55, 0.1),
        "group": (0.8, 0.45, 0.0),
    }
    for e in heads:
        page.draw_rect(fitz.Rect(e.bbox), color=(0.6, 0.6, 0.6), width=0.6)
    for i, e in enumerate(ordered, 1):
        c = (0.1, 0.2, 0.9) if e.aside else col.get(e.kind, (0.3, 0.3, 0.3))
        page.draw_rect(fitz.Rect(e.bbox), color=c, width=1.2)
        for kid in e.kids:
            page.draw_rect(fitz.Rect(kid.bbox), color=c, width=0.4)
        p = fitz.Point(e.bbox[0] + 1, e.bbox[1] + 11)
        page.draw_rect(
            fitz.Rect(p.x - 1, p.y - 10, p.x + 7 + 6 * len(str(i)), p.y + 2),
            color=c,
            fill=(1, 1, 1),
            width=0.5,
        )
        page.insert_text(p, str(i), fontsize=10, color=c)
    path.parent.mkdir(parents=True, exist_ok=True)
    page.get_pixmap(dpi=70).save(str(path))


# ----------------------------------------------------------------------------- document scan
def scan_document(
    path: str,
    sample: int = 60,
    page_limit: Optional[int] = None,
    scanned_page_ratio_threshold: float = SCANNED_DOCUMENT_PAGE_RATIO,
    analyze_recurring_images: bool = True,
) -> dict[str, Any]:
    doc = fitz.open(path)
    n = len(doc)
    inspected_pages = n if page_limit is None else min(n, page_limit)
    tally, sizes = Counter(), Counter()
    idx = (
        sorted({
            int(i * (inspected_pages - 1) / max(1, min(sample, inspected_pages) - 1))
            for i in range(min(sample, inspected_pages))
        })
        if inspected_pages
        else []
    )

    scanned_sample_count = 0
    margin_seen: dict[tuple[str, str], set[int]] = defaultdict(set)

    for i in idx:
        page = doc[i]
        W, H = page.rect.width, page.rect.height
        native_text_chars = 0
        for b in page.get_text("dict", flags=TEXT_FLAGS)["blocks"]:
            if b.get("type") != 0:
                continue
            bb = b.get("bbox", (0, 0, 0, 0))
            block_txt = []
            for ln in b["lines"]:
                for sp in ln["spans"]:
                    t = sp["text"].strip()
                    c = len(t)
                    native_text_chars += c
                    if t:
                        block_txt.append(t)
                    if c and not span_style(sp)[0]:
                        sizes[round(sp["size"] * 2) / 2] += c
                        tally[(family(sp["font"]), round(sp["size"] * 2) / 2)] += c
            if block_txt:
                joined = " ".join(block_txt)
                if len(joined) <= 120:
                    if bb[3] <= 0.08 * H:
                        margin_seen[("top", normalize_running_text(joined))].add(i)
                    elif bb[1] >= 0.92 * H:
                        margin_seen[("bot", normalize_running_text(joined))].add(i)

        page_area = max(1.0, W * H)
        image_placements = page.get_image_info(xrefs=True)
        img_boxes = [tuple(image.get("bbox", (0, 0, 0, 0))) for image in image_placements]
        dominant_scan_image = any(
            area(bb) >= SCAN_IMAGE_COVERAGE_THRESHOLD * page_area
            and (bb[2] - bb[0]) >= SCAN_IMAGE_WIDTH_RATIO * W
            and (bb[3] - bb[1]) >= SCAN_IMAGE_HEIGHT_RATIO * H
            for bb in img_boxes
        )
        scan_spread_image = any(
            area(bb) >= SCAN_SPREAD_COVERAGE_THRESHOLD * page_area
            and (bb[2] - bb[0]) >= SCAN_SPREAD_WIDTH_RATIO * W
            and (bb[3] - bb[1]) >= SCAN_IMAGE_HEIGHT_RATIO * H
            for bb in img_boxes
        )
        striped_scan = (
            len(img_boxes) >= 2
            and native_text_chars < 40
            and union_coverage_frac(img_boxes, W, H, grid=24) >= SCAN_IMAGE_COVERAGE_THRESHOLD
        )
        sparse_text_scan = native_text_chars < 15 and any(area(bb) >= 0.25 * page_area for bb in img_boxes)
        if dominant_scan_image or scan_spread_image or striped_scan or sparse_text_scan:
            scanned_sample_count += 1

    body, hs = None, []
    if tally:
        (fam, size), _ = tally.most_common(1)[0]
        body = {"family": fam, "size": size}
        hs = sorted({s for s, c in sizes.items() if s >= size * 1.2 and c >= 20}, reverse=True)[:4]

    # Cross-page recurring running heads / footers
    running_templates = []
    if len(idx) >= 4:
        run_thr = max(3, int(0.25 * len(idx)))
        running_templates = [
            key for key, pages_set in margin_seen.items()
            if len(pages_set) >= run_thr and key[1]
        ]

    # PDF Outline (Table of Contents) for accurate heading levels
    toc_by_page: dict[int, list[tuple[int, str]]] = defaultdict(list)
    try:
        for level, title, pnum in doc.get_toc(simple=True) or []:
            norm = normalize_title(title)
            if norm and isinstance(pnum, int) and pnum >= 1:
                toc_by_page[pnum].append((int(level), norm))
    except Exception:
        pass

    recurring = []
    if analyze_recurring_images:
        pages_of = defaultdict(set)
        by_dim = defaultdict(list)
        for p in range(inspected_pages):
            for im in doc.get_page_images(p):
                xr, w, h = im[0], im[2], im[3]
                pages_of[xr].add(p)
                if w and h:
                    by_dim[(w, h)].append((xr, p))
        thr = max(8, int(0.3 * inspected_pages))
        rec = {x for x, ps in pages_of.items() if len(ps) >= thr}
        digests = {}
        for (_w, _h), pairs in by_dim.items():
            if len({p for _, p in pairs}) < thr:
                continue
            by_hash = defaultdict(list)
            for xr, p in pairs:
                if xr in rec:
                    continue
                if xr not in digests:
                    try:
                        info_im = doc.extract_image(xr)
                        digests[xr] = sha(info_im["image"]) if info_im and info_im.get("image") else None
                    except Exception:
                        digests[xr] = None
                if digests[xr]:
                    by_hash[digests[xr]].append((xr, p))
            for items in by_hash.values():
                if len({p for _, p in items}) >= thr:
                    rec.update(xr for xr, _ in items)
        recurring = sorted(rec)

    scanned_page_ratio = scanned_sample_count / len(idx) if idx else 0.0
    is_scanned_pdf = bool(idx) and scanned_page_ratio >= scanned_page_ratio_threshold
    meta = dict(doc.metadata or {})
    doc.close()
    return {
        "pages": n,
        "body": body,
        "heading_sizes": hs,
        "recurring": recurring,
        "running_templates": running_templates,
        "toc_by_page": dict(toc_by_page),
        "meta": meta,
        "sampled_pages": len(idx),
        "scanned_sample_pages": scanned_sample_count,
        "scanned_page_ratio": scanned_page_ratio,
        "is_scanned_pdf": is_scanned_pdf,
    }


# ----------------------------------------------------------------------------- persistent workers
_WORKER_DOC = None
_WORKER_OCR = None
_WORKER_CFG = None
_WORKER_INFO = None


def _close_worker():
    global _WORKER_DOC
    if _WORKER_DOC is not None:
        try:
            _WORKER_DOC.close()
        except Exception:
            pass
        _WORKER_DOC = None


def _init_worker(path: str, cfg: dict[str, Any], info: dict[str, Any]):
    global _WORKER_DOC, _WORKER_OCR, _WORKER_CFG, _WORKER_INFO
    _WORKER_CFG = cfg
    _WORKER_INFO = dict(
        info,
        recurring=set(info.get("recurring") or []),
        running_templates=set(tuple(x) for x in (info.get("running_templates") or [])),
    )
    _WORKER_DOC = fitz.open(path)
    _WORKER_OCR = Ocr(cfg, quiet=True)
    atexit.register(_close_worker)


def _worker_chunk(pages: list[int]) -> list[dict[str, Any]]:
    res = []
    total_pages = int(_WORKER_INFO["pages"])
    for p in pages:
        page_started = time.perf_counter()
        page_status = "ok"
        logger.info("PDF extraction page started: %d/%d", p + 1, total_pages)
        try:
            res.append(process_page(_WORKER_DOC, p, _WORKER_CFG, _WORKER_INFO, _WORKER_OCR))
        except Exception as e:
            page_status = "error"
            res.append({"page": p + 1, "error": repr(e), "elements": [], "running_heads": [], "skipped": []})
            print(f"[page {p + 1}] ERROR {e!r}", file=sys.stderr)
        finally:
            logger.info(
                "PDF extraction page finished: %d/%d elapsed_seconds=%.3f status=%s",
                p + 1,
                total_pages,
                time.perf_counter() - page_started,
                page_status,
            )
    return res


def worker(args: tuple[Any, ...]) -> list[dict[str, Any]]:
    """Standalone worker entry point (single-worker mode & backward compatibility)."""
    if len(args) not in (4, 5):
        raise ValueError("worker expects (path, pages, config, info[, progress_callback]).")
    path, pages, cfg, info = args[:4]
    progress_callback: Optional[Callable[[int, int], None]] = args[4] if len(args) == 5 else None
    if progress_callback is not None and not callable(progress_callback):
        raise TypeError("progress_callback must be callable.")
    info = dict(
        info,
        recurring=set(info.get("recurring") or []),
        running_templates=set(tuple(x) for x in (info.get("running_templates") or [])),
    )
    doc = fitz.open(path)
    ocr = Ocr(cfg, quiet=True)
    res = []
    for p in pages:
        page_started = time.perf_counter()
        page_status = "ok"
        logger.info("PDF extraction page started: %d/%d", p + 1, int(info["pages"]))
        try:
            res.append(process_page(doc, p, cfg, info, ocr))
        except Exception as e:
            page_status = "error"
            res.append({"page": p + 1, "error": repr(e), "elements": [], "running_heads": [], "skipped": []})
            print(f"[page {p + 1}] ERROR {e!r}", file=sys.stderr)
        finally:
            logger.info(
                "PDF extraction page finished: %d/%d elapsed_seconds=%.3f status=%s",
                p + 1,
                int(info["pages"]),
                time.perf_counter() - page_started,
                page_status,
            )
            if progress_callback is not None:
                progress_callback(p + 1, int(info["pages"]))
    doc.close()
    return res


# ----------------------------------------------------------------------------- markdown output
def _compute_cross_page_overrides(pages, cfg) -> dict[tuple[int, int], str]:
    """Repair hyphenated words split across consecutive page boundaries without mutating JSON data."""
    if not (cfg.get("join_cross_page", True) and cfg.get("dehyphenate", True)):
        return {}
    overrides: dict[tuple[int, int], str] = {}

    def get_md(pi, ei):
        return overrides.get((pi, ei), pages[pi]["elements"][ei].get("md", ""))

    for pi in range(len(pages) - 1):
        els_a = pages[pi].get("elements") or []
        els_b = pages[pi + 1].get("elements") or []
        last_idx = next(
            (i for i in range(len(els_a) - 1, -1, -1)
             if els_a[i]["type"] == "text" and not els_a[i]["aside"] and els_a[i]["role"] in ("body", "text")),
            None,
        )
        first_idx = next(
            (i for i in range(len(els_b))
             if els_b[i]["type"] == "text" and not els_b[i]["aside"] and els_b[i]["role"] in ("body", "text")),
            None,
        )
        if last_idx is None or first_idx is None:
            continue
        md_a = get_md(pi, last_idx).rstrip()
        md_b = get_md(pi + 1, first_idx).lstrip()
        if not md_a.endswith("-") or md_a.endswith("--") or len(md_a) < 2 or not md_a[-2].isalpha():
            continue
        m = re.match(r"^([a-z]+(?:['’][a-z]+)?)([,.;:!?)]*)(\s+|$)", md_b)
        if not m:
            continue
        frag, punct = m.group(1), m.group(2)
        overrides[(pi, last_idx)] = md_a[:-1] + frag + punct
        overrides[(pi + 1, first_idx)] = md_b[m.end() :].lstrip()
    return overrides


def to_markdown(pages, cfg):
    out = []
    overrides = _compute_cross_page_overrides(pages, cfg)
    inline_ocr = lambda o: " / ".join(ln for ln in o["text"].splitlines() if ln.strip())

    for pi, pg in enumerate(pages):
        out.append(f"\n<!-- page {pg['page']} -->\n")
        prev = None
        if cfg["running_heads"]:
            for h in pg.get("running_heads", []):
                out.append(f"<!-- running head: {h['text']} -->")
        for ei, e in enumerate(pg["elements"]):
            q = "> " if e["aside"] else ""
            chunk = ""
            if e["type"] == "text":
                md_val = overrides.get((pi, ei), e["md"])
                if not md_val.strip():
                    continue
                if e["role"] == "heading":
                    chunk = "#" * min(6, max(1, e["level"])) + " " + e["text"].replace("\n", " ")
                elif e["role"] == "code":
                    chunk = "```\n" + e["text"] + "\n```"
                else:
                    chunk = md_val
            elif e["type"] == "table":
                chunk = e["md"]
            elif e.get("native_text_trusted"):
                # Clean embedded text layer was already emitted; skip redundant full-page scan image
                if cfg.get("no_scan_images") or cfg.get("text_only_scanned_pdf"):
                    continue
                chunk = f"![{e['role']} p{pg['page']}]({e['file']})"
            elif cfg.get("text_only_scanned_pdf"):
                ocr_text = (e.get("ocr") or {}).get("text", "").strip()
                if not ocr_text:
                    ocr_text = "\n".join(e.get("inner_text") or [])
                if ocr_text:
                    chunk = ocr_text
                else:
                    chunk = f"<!-- OCR could not recover text from this visual region on PDF page {pg['page']} -->"
            else:
                if e.get("scan") and e.get("ocr") and e.get("ocr_usable"):
                    if cfg.get("no_scan_images"):
                        chunk = e["ocr"]["text"]
                    else:
                        chunk = f"![{e['role']} p{pg['page']}]({e['file']})\n\n" + e["ocr"]["text"]
                else:
                    chunk = f"![{e['role']} p{pg['page']}]({e['file']})"
                    if e.get("ocr"):
                        chunk += "\n\n> *OCR (conf {conf}):* {t}".format(
                            conf=e["ocr"]["conf"], t=inline_ocr(e["ocr"])
                        )
                    if e.get("scan") and e.get("ocr_incomplete"):
                        chunk = (
                            f"<!-- OCR incomplete on PDF page {pg['page']}; source scan retained for review -->\n"
                            + chunk
                        )
                    for o in e.get("ocr_parts") or []:
                        chunk += "\n\n> *OCR (conf {conf}):* {t}".format(conf=o["conf"], t=inline_ocr(o))
                    if e.get("inner_text"):
                        chunk += "\n\n> *Text in figure:* " + " / ".join(
                            t.replace("\n", " ") for t in e["inner_text"]
                        )
            if q and chunk:
                same_run = (
                    prev is not None
                    and prev["aside"]
                    and e["group"] is not None
                    and prev["group"] == e["group"]
                )
                chunk = "\n".join(q + ln for ln in chunk.splitlines())
                if not same_run:
                    chunk = "> *(side note)*\n" + chunk
            if chunk:
                out.append(chunk + "\n")
                prev = e
    return "\n".join(out)


def parse_pages(spec, n):
    if not spec:
        return list(range(n))
    sel = set()
    for part in spec.split(","):
        part = part.strip()
        if "-" in part:
            a, b = part.split("-", 1)
            a, b = int(a or 1), int(b or n)
            sel.update(range(a - 1, min(b, n)))
        elif part:
            sel.add(int(part) - 1)
    return sorted(p for p in sel if 0 <= p < n)


# ----------------------------------------------------------------------------- CLI
def main():
    ap = argparse.ArgumentParser(
        description="Reading-order-aware PDF extraction (text, tables, images, vector figures, OCR)"
    )
    ap.add_argument("pdf")
    ap.add_argument("-o", "--out", default="extracted")
    ap.add_argument("--pages", help="e.g. 1-10,15,20-")
    ap.add_argument("--workers", type=int, default=min(4, multiprocessing.cpu_count()))
    ap.add_argument("--dpi", type=int, default=300, help="render DPI for scans and composite figures (default: 300)")
    ap.add_argument("--max-px", type=int, default=4200, help="max pixels on the long side of a render")
    ap.add_argument(
        "--raster-mode",
        choices=["extract", "render"],
        default="extract",
        help="extract=original embedded bytes; render=what the page shows (clips, rotation baked in)",
    )
    ap.add_argument(
        "--asides",
        choices=["inline", "end"],
        default="inline",
        help="inline=margin notes inserted after the element they sit beside; end=after page flow",
    )
    ap.add_argument("--ocr", choices=["auto", "tesseract", "paddle", "none"], default="auto")
    ap.add_argument("--lang", default="eng", help="OCR language(s), e.g. eng or amh+eng")
    ap.add_argument(
        "--psm",
        type=int,
        default=None,
        help="Tesseract PSM (default: auto -> 3 on scanned pages, 11 on diagrams)",
    )
    ap.add_argument("--ocr-conf", type=float, default=30.0, help="drop OCR words below this confidence (default: 30)")
    ap.add_argument("--ocr-min-pt", type=float, default=24.0, help="skip OCR on images smaller than this (pt)")
    ap.add_argument("--tesseract-cmd", help=r"e.g. C:\Program Files\Tesseract-OCR\tesseract.exe")
    ap.add_argument("--tessdata-dir", help="folder containing .traineddata language files (sets TESSDATA_PREFIX)")
    ap.add_argument(
        "--force-ocr",
        action="store_true",
        help="re-run OCR on scanned pages even if a healthy embedded text layer already exists",
    )
    ap.add_argument(
        "--text-only-scans",
        choices=["never", "auto", "always"],
        default="never",
        help="emit OCR text only (no image links) for scanned PDFs: never | auto | always",
    )
    ap.add_argument(
        "--no-scan-images",
        action="store_true",
        help="omit page image embeds in Markdown for full-page scans that have usable OCR or native text",
    )
    ap.add_argument("--vec-gap", type=float, default=4.0, help="max gap (pt) joining vector paths into one drawing")
    ap.add_argument("--merge-tol", type=float, default=1.5, help="touch tolerance (pt) for merging figure parts")
    ap.add_argument(
        "--max-fig-frac",
        type=float,
        default=0.7,
        help="never merge parts into a figure bigger than this page fraction",
    )
    ap.add_argument("--min-pt", type=float, default=4.0, help="ignore images thinner than this (pt)")
    ap.add_argument("--keep-recurring", action="store_true", help="treat repeated decoration images as content")
    ap.add_argument("--no-parts", action="store_true", help="do not save original rasters inside composite figures")
    ap.add_argument("--no-tables", action="store_true", help="disable native PDF table extraction")
    ap.add_argument("--no-annots", action="store_true", help="disable PDF annotation/sticky-note extraction")
    ap.add_argument("--no-dehyphenate", action="store_true")
    ap.add_argument("--no-join-pages", action="store_true", help="do not stitch hyphenated words across page breaks")
    ap.add_argument("--running-heads", action="store_true", help="emit running heads/page numbers as comments")
    ap.add_argument("--debug", action="store_true", help="write numbered reading-order overlays to debug/")
    a = ap.parse_args()

    pdf = Path(a.pdf)
    if not pdf.exists():
        sys.exit(f"File not found: {pdf}")
    out = Path(a.out)
    (out / "images").mkdir(parents=True, exist_ok=True)

    t0 = time.time()
    info = scan_document(str(pdf))
    text_only_scanned_pdf = (a.text_only_scans == "always") or (
        a.text_only_scans == "auto" and bool(info["is_scanned_pdf"])
    )

    cfg = dict(
        out=str(out),
        dpi=a.dpi,
        max_px=a.max_px,
        raster_mode=a.raster_mode,
        asides=a.asides,
        ocr=a.ocr,
        lang=a.lang,
        psm=a.psm,
        ocr_conf=a.ocr_conf,
        ocr_min_pt=a.ocr_min_pt,
        tesseract_cmd=a.tesseract_cmd,
        tessdata_dir=a.tessdata_dir,
        force_ocr=a.force_ocr,
        text_only_scanned_pdf=text_only_scanned_pdf,
        no_scan_images=a.no_scan_images,
        vec_gap=a.vec_gap,
        merge_tol=a.merge_tol,
        max_fig_frac=a.max_fig_frac,
        min_pt=a.min_pt,
        keep_recurring=a.keep_recurring,
        save_parts=not a.no_parts,
        extract_tables=not a.no_tables,
        include_annots=not a.no_annots,
        dehyphenate=not a.no_dehyphenate,
        join_cross_page=not a.no_join_pages,
        running_heads=a.running_heads,
        debug=a.debug,
    )

    pages = parse_pages(a.pages, info["pages"])
    print(
        f"{info['pages']} pages | scanned: {info['is_scanned_pdf']} ({info['scanned_page_ratio']:.0%}) "
        f"| body font: {info['body']} | heading sizes: {info['heading_sizes']} "
        f"| recurring images: {len(info['recurring'])} | TOC entries: {sum(len(v) for v in info['toc_by_page'].values())}"
    )

    probe = Ocr(cfg)
    engine_name = probe.engine if probe.ok else "none"
    print(f"OCR engine: {engine_name} | text-only scan mode: {text_only_scanned_pdf}")
    del probe

    effective_workers = max(1, a.workers)
    if engine_name == "paddle" and effective_workers > 2:
        print(f"[ocr] Capping workers from {effective_workers} to 2 for PaddleOCR to prevent RAM exhaustion.")
        effective_workers = 2

    chunk = max(1, min(25, math.ceil(len(pages) / (effective_workers * 4))))
    page_chunks = [pages[i : i + chunk] for i in range(0, len(pages), chunk)]
    results = {}

    if effective_workers <= 1:
        for ch in page_chunks:
            for r in worker((str(pdf), ch, cfg, info)):
                results[r["page"]] = r
            print(f"  pages done: {len(results)}/{len(pages)}", end="\r")
    else:
        with ProcessPoolExecutor(
            max_workers=effective_workers,
            initializer=_init_worker,
            initargs=(str(pdf), cfg, info),
        ) as ex:
            futs = [ex.submit(_worker_chunk, ch) for ch in page_chunks]
            for fut in as_completed(futs):
                for r in fut.result():
                    results[r["page"]] = r
                print(f"  pages done: {len(results)}/{len(pages)}", end="\r")
    print()

    ordered = [results[k] for k in sorted(results)]
    (out / "book.md").write_text(to_markdown(ordered, cfg), encoding="utf-8")
    (out / "book.json").write_text(
        json.dumps({"meta": info["meta"], "pages": ordered}, ensure_ascii=False, indent=1),
        encoding="utf-8",
    )
    counts = Counter(e["type"] for p in ordered for e in p["elements"])
    ocr_els = sum(1 for p in ordered for e in p["elements"] if e.get("ocr") or e.get("ocr_parts"))
    errors = [p["page"] for p in ordered if "error" in p]
    (out / "manifest.json").write_text(
        json.dumps(
            {
                "source": str(pdf),
                "pages_processed": len(ordered),
                "is_scanned_pdf": info["is_scanned_pdf"],
                "scanned_page_ratio": round(info["scanned_page_ratio"], 3),
                "element_counts": counts,
                "ocr_elements": ocr_els,
                "recurring_xrefs": info["recurring"],
                "running_templates": len(info["running_templates"]),
                "body_font": info["body"],
                "heading_sizes": info["heading_sizes"],
                "pages_with_errors": errors,
                "settings": cfg,
                "seconds": round(time.time() - t0, 1),
            },
            indent=1,
        ),
        encoding="utf-8",
    )
    print(
        f"Done in {time.time() - t0:.1f}s | elements: {dict(counts)} "
        f"| ocr blocks: {ocr_els} | pages with errors: {errors or 'none'}"
    )
    print(f"Open {out / 'book.md'}" + (f" and compare against {out / 'debug'}" if a.debug else ""))


if __name__ == "__main__":
    multiprocessing.freeze_support()
    main()