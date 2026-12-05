#!/usr/bin/env python3
r"""
extract_pdf_ordered.py - reading-order-aware text / image / vector-figure extraction
for scrapbook-style PDFs (Head First style layouts) and scanned books (OCR).

Install:
    pip install pymupdf pillow pytesseract            # + Tesseract binary for OCR
    (optional) pip install paddleocr paddlepaddle

Usage (Windows paths: keep the quotes):
    python extract_pdf_ordered.py "C:\class\CAO\Ch-3_COA.pdf" -o out --debug --pages 1-20
    python extract_pdf_ordered.py "C:\class\book_amh.pdf" -o out --workers 6 --ocr tesseract \
        --tesseract-cmd "C:\Program Files\Tesseract-OCR\tesseract.exe" --lang amh+eng

Outputs (in -o folder):
    book.md        ordered Markdown, images referenced inline
    book.json      same content with bboxes, roles, order, OCR confidence
    manifest.json  settings, counts, skipped/recurring items
    images/        extracted rasters + rendered vector figures
    debug/         (with --debug) page PNGs with numbered reading-order boxes

Pipeline per page
    1. Text blocks (re-segmented so side-by-side notes never share a block).
    2. Raster placements (original bytes, soft masks applied, CMYK -> RGB).
    3. Vector drawings clustered; clusters that are diagrams (curves, diagonals,
       grids) become figures and are rendered to PNG; plain boxes/speech bubbles
       stay as text.
    4. Touching/overlapping rasters + vector figures merge into one composite figure
       (original rasters are still saved as "parts").
    5. Text sitting inside a figure is attached to it (nothing lost, no duplication).
    6. Boxes / sticky notes / text-on-picture become atomic groups.
    7. Main column(s) are detected from body-font text; everything outside them is a
       margin aside. Flow is ordered by recursive XY-cut; asides are inserted after the
       flow element they sit beside (never inside a paragraph).
    8. OCR runs only on original raster images (and text-less vector figures), never on
       renders that already contain real text, and is always labelled as OCR.
"""
from __future__ import annotations

import argparse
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
from collections import Counter, defaultdict
from concurrent.futures import ProcessPoolExecutor, as_completed
from pathlib import Path
from typing import Any, Callable, Optional

try:
    import pymupdf as fitz
except ImportError:  # older PyMuPDF
    import fitz

TEXT_FLAGS = fitz.TEXT_PRESERVE_LIGATURES | fitz.TEXT_PRESERVE_WHITESPACE | fitz.TEXT_MEDIABOX_CLIP
logger = logging.getLogger(__name__)
MONO_RE = re.compile(r"mono|courier|consolas|menlo|lucidacon|source ?code|andale|typewriter|fixed")
BOLD_RE = re.compile(r"bold|black|heavy|semibold|demi")
ITAL_RE = re.compile(r"italic|oblique")
BULLET_RE = re.compile(r"^\s*([\u2022\u25aa\u25e6\u2023\u2219\u00b7\u25cf\u25a0\u25a1\u2013\u2014-]|\d{1,2}[.)])\s+")
SYM_BULLET_RE = re.compile(r"^\s*[\u2022\u25aa\u25e6\u2023\u2219\u00b7\u25cf\u25a0\u25a1\u2013\u2014]\s*")


# ----------------------------------------------------------------------------- geometry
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
    return (min(b[0] for b in boxes), min(b[1] for b in boxes),
            max(b[2] for b in boxes), max(b[3] for b in boxes))


def touches(a, b, tol):
    return a[0] - tol <= b[2] and b[0] - tol <= a[2] and a[1] - tol <= b[3] and b[1] - tol <= a[3]


def x_overlap_frac(a, b):
    w = a[2] - a[0]
    return max(0.0, min(a[2], b[2]) - max(a[0], b[0])) / w if w > 0 else 0.0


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
        self.kind = kind          # text | image | figure | group
        self.bbox = tuple(float(v) for v in bbox)
        self.d = d
        self.kids = []
        self.aside = False
        self.gid = None


# ----------------------------------------------------------------------------- text
def family(name):
    n = name.split("+", 1)[-1]
    return re.split(r"[-,_ ]", n)[0].lower()


def span_style(sp):
    low = sp["font"].lower()
    fl = sp["flags"]
    return (bool(fl & 8) or bool(MONO_RE.search(low)),
            bool(fl & 16) or bool(BOLD_RE.search(low)),
            bool(fl & 2) or bool(ITAL_RE.search(low)))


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
            cb = [min(cb[0], ln["bbox"][0]), min(cb[1], ln["bbox"][1]),
                  max(cb[2], ln["bbox"][2]), max(cb[3], ln["bbox"][3])]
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
            lead, trail, core = t[:len(t) - len(t.lstrip())], t[len(t.rstrip()):], t.strip()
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
            md, plain = m, p
            continue
        if BULLET_RE.match(p):
            m2 = SYM_BULLET_RE.sub("- ", m, count=1)
            md += "\n" + m2
            plain += "\n" + p
        elif dehyphenate and plain.endswith("-") and len(plain) > 1 and plain[-2].isalpha() and p[:1].islower():
            md = md[:-1] + m if md.endswith("-") else md + " " + m
            plain = plain[:-1] + p
        else:
            md += " " + m
            plain += " " + p
    return plain, md


def make_text_el(lines, body, heading_sizes, dehyphenate):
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
    heading = (not is_code and not rotated and body is not None and size >= body["size"] * 1.2 and chars <= 250)
    level = 0
    if heading and heading_sizes:
        level = 1 + min(range(len(heading_sizes)), key=lambda i: abs(heading_sizes[i] - size))
    elif heading:
        level = 1
    plain, md = render_text(lines, is_code, heading, dehyphenate)
    bbox = union_b([ln["bbox"] for ln in lines])
    role = "code" if is_code else "heading" if heading else "body" if (body_like and not rotated) else "text"
    return El("text", bbox, text=plain, md=md, chars=chars, size=size, font=fam, role=role,
              level=level, rotated=rotated, body=(body_like and not rotated and not is_code))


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
        tall = sum(1 for g in vg if (lambda b: b[3] - b[1])(union_b([e.bbox for e in g])) >= 0.5 * rh)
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
        for r in rng:
            if min(r[1], x1) - max(r[0], x0) >= 0.5 * min(r[1] - r[0], x1 - x0) or x0 - r[1] < 8:
                r[0], r[1], r[2] = min(r[0], x0), max(r[1], x1), r[2] + w
                break
        else:
            rng.append([x0, x1, w])
    top = max(r[2] for r in rng)
    return [(r[0], r[1]) for r in rng if r[2] >= 0.45 * top]


def order_page(top, W, H, body, cfg):
    """top: top-level elements (no running heads). Returns ordered list."""
    bs = body["size"] if body else 10.0
    min_gutter, min_gap = max(8.0, 0.9 * bs), 1.0
    cols = main_columns([e for e in top if e.kind == "text"])
    if not cols:
        return xy_cut(top, min_gutter, min_gap)
    flow, asides = [], []
    for e in top:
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


# ----------------------------------------------------------------------------- images
def sha(b):
    return hashlib.sha1(b).hexdigest()[:16]


def write_once(path, data):
    if not path.exists():
        path.write_bytes(data)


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
    pix.save(str(img_dir / name))
    return f"images/{name}", pix.width, pix.height


# ----------------------------------------------------------------------------- OCR
class Ocr:
    PROSE_PSMS = (1, 3, 4, 6)
    MIN_SCAN_OCR_CHARS = 120
    MIN_SCAN_OCR_WORDS = 15

    def __init__(self, cfg, quiet=False):
        self.engine, self.cache, self.ok = None, {}, False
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
                self.paddle = PaddleOCR(use_angle_cls=True, lang="en", show_log=False)
                self.engine, self.ok = "paddle", True
            except Exception as e:
                if mode == "paddle" and not quiet:
                    print(f"[ocr] PaddleOCR unavailable: {e}", file=sys.stderr)

    @staticmethod
    def _installed_langs(cmd):
        try:
            res = subprocess.run([cmd, "--list-langs"], stdout=subprocess.PIPE,
                                 stderr=subprocess.STDOUT, text=True, check=False)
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
        if sum(px[::step]) / max(1, len(px[::step])) < 170:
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
    def _prep(path):
        from PIL import Image, ImageOps, ImageStat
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
        im = Ocr._trim_borders(im)
        w, h = im.size
        target_max = 1800.0
        if max(w, h) < target_max:
            s = min(3.0, target_max / max(w, h))
            im = im.resize((int(w * s), int(h * s)), Image.LANCZOS)
        im = ImageOps.autocontrast(im, cutoff=1)
        if ImageStat.Stat(im).mean[0] < 110:        # light text on dark background
            im = ImageOps.invert(im)
        return ImageOps.expand(im, border=20, fill=255)

    @staticmethod
    def _split_two_page_spread(im):
        """Split a landscape 2-page book scan cleanly along its brightest center gutter."""
        from PIL import ImageOps
        w, h = im.size
        if w <= int(h * 1.15):
            return [im]
        lo = int(w * 0.44)
        hi = int(w * 0.56)
        gray = im.convert("L")
        px = gray.load()
        best_x = w // 2
        best_score = -1
        step_y = max(1, h // 120)
        for x in range(lo, hi):
            col_sum = sum(px[x, y] for y in range(0, h, step_y))
            if col_sum > best_score:
                best_score = col_sum
                best_x = x
        left = ImageOps.expand(im.crop((0, 0, best_x, h)), border=20, fill=255)
        right = ImageOps.expand(im.crop((best_x, 0, w, h)), border=20, fill=255)
        return [left, right]

    def _effective_psm(self, scan):
        if self.cfg.get("psm") is not None:
            return int(self.cfg["psm"])
        return 6 if scan else 11

    @classmethod
    def _usable_scan_text(cls, result):
        if not result or not result.get("text"):
            return False
        text = result["text"]
        alnum_chars = sum(char.isalnum() for char in text)
        words = len(re.findall(r"\S+", text))
        return alnum_chars >= cls.MIN_SCAN_OCR_CHARS and words >= cls.MIN_SCAN_OCR_WORDS

    @staticmethod
    def _scan_text_score(result):
        if not result or not result.get("text"):
            return (0, 0, 0.0)
        text = result["text"]
        return (
            sum(char.isalnum() for char in text),
            len(re.findall(r"\S+", text)),
            float(result.get("conf") or 0.0),
        )

    def _recognize(self, im, scan, psm):
        slices = self._split_two_page_spread(im) if scan else [im]
        parts, confs = [], []
        for piece in slices:
            part = (
                self._tess(piece, psm)
                if self.engine == "tesseract"
                else self._paddle(piece)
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
            if rotation in (90, 180, 270) and confidence >= 2.0:
                return rotation
        except Exception:
            # OSD can fail on sparse/low-quality scans; the bounded rotation
            # candidates below still get a chance to recover the page.
            return None
        return None

    def run(self, abs_path, scan=False):
        """Return {'text','conf'} or None. Low-confidence / non-text-like output is discarded."""
        if not self.ok:
            return None
        psm = self._effective_psm(scan)
        key = (str(abs_path), psm if self.engine == "tesseract" else 0)
        if key in self.cache:
            return self.cache[key]
        res = None
        try:
            im = self._prep(abs_path)
            if im is not None:
                res = self._recognize(im, scan, psm)
                if scan and not self._usable_scan_text(res):
                    suggested_rotation = self._orientation_rotation(im)
                    if suggested_rotation is not None:
                        # Tesseract reports a clockwise correction; Pillow's
                        # positive rotation is counter-clockwise.
                        angles = [(-suggested_rotation) % 360]
                    else:
                        # Orientation detection can be inconclusive for OCR
                        # fragments. Try the two sideways orientations only.
                        angles = [90, 270]

                    best_result = res
                    best_image = im
                    for angle in angles:
                        candidate_image = im.rotate(angle, expand=True)
                        candidate = self._recognize(candidate_image, scan, psm)
                        if self._scan_text_score(candidate) > self._scan_text_score(best_result):
                            best_result = candidate
                            best_image = candidate_image

                    # A dense scan can respond better to block-oriented PSM 4
                    # than PSM 6. Keep this extra pass bounded to weak scans.
                    if (
                        self.engine == "tesseract"
                        and not self._usable_scan_text(best_result)
                        and psm != 4
                    ):
                        alternate = self._recognize(best_image, scan, 4)
                        if self._scan_text_score(alternate) > self._scan_text_score(best_result):
                            best_result = alternate
                    res = best_result
        except Exception as e:
            print(f"[ocr] failed on {abs_path}: {e}", file=sys.stderr)
        self.cache[key] = res
        return res

    def _tess(self, im, psm=None):
        psm = self._effective_psm(False) if psm is None else int(psm)
        d = self.pt.image_to_data(im, lang=self.cfg["lang"], config=f"--psm {psm}",
                                  output_type=self.pt.Output.DICT)
        lines = defaultdict(list)
        for i, t in enumerate(d["text"]):
            t = (t or "").strip()
            try:
                conf = float(d["conf"][i])
            except Exception:
                conf = -1
            if t and conf >= self.cfg["ocr_conf"]:
                lines[(d["block_num"][i], d["par_num"][i], d["line_num"][i])].append(
                    (d["left"][i], d["top"][i], t, conf))
        rows = []
        for (blk, par, ln), ws in lines.items():
            ws.sort(key=lambda w: w[0])
            txt = " ".join(w[2] for w in ws)
            alnum_n = sum(c.isalnum() for c in txt)
            if alnum_n >= 2 or (any(c.isalnum() for c in txt) and len(txt) <= 4):
                rows.append((blk, par, ln, min(w[1] for w in ws), ws[0][0], txt, [w[3] for w in ws]))
        if psm not in self.PROSE_PSMS:
            rows.sort(key=lambda r: (r[3], r[4]))
            return self._finish([r[5] for r in rows], [c for r in rows for c in r[6]])
        paragraphs, confs, prev_bp, buf = [], [], None, []

        def _flush_buf():
            if buf:
                paragraphs.append(" ".join(buf))
                buf.clear()

        for blk, par, _ln, _top, _left, txt, wconfs in rows:
            bp = (blk, par)
            if prev_bp is not None and bp != prev_bp:
                _flush_buf()
            is_short_heading = (len(txt) <= 45 and not txt.endswith((".", "!", "?", "።", "::", ",", "፣")))
            if is_short_heading and not buf:
                paragraphs.append(txt)
            elif is_short_heading and buf and len(rows) > 1:
                buf.append(txt)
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
        out = self.paddle.ocr(np.array(im.convert("RGB")), cls=True)
        rows = []
        for page in out or []:
            for box, (txt, conf) in page or []:
                if conf * 100 >= self.cfg["ocr_conf"] and txt.strip():
                    rows.append((min(p[1] for p in box), min(p[0] for p in box), txt.strip(), conf * 100))
        rows.sort()
        return self._finish([r[2] for r in rows], [r[3] for r in rows])

    @staticmethod
    def _finish(lines, confs):
        text = "\n".join(lines).strip()
        alnum = sum(c.isalnum() for c in text)
        if alnum < 3 or alnum < 0.5 * len(text.replace("\n", "").replace(" ", "")) or not confs:
            return None
        return {"text": text, "conf": round(sum(confs) / len(confs), 1)}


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


def analyse_vectors(page, pa, text_els, cfg):
    """Returns (figure_bboxes, container_bboxes)."""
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
        dr.append((bb, organic_count(d["items"])))
    if not dr:
        return [], []
    figs, conts = [], []
    for members in cluster_rects([x[0] for x in dr], cfg["vec_gap"]):
        D = [dr[i] for i in members]
        B = union_b([x[0] for x in D])
        if area(B) >= 0.8 * pa or max(B[2] - B[0], B[3] - B[1]) < 6:
            continue
        txt = sum(t.d["chars"] for t in text_els if frac_inside(t.bbox, B) >= 0.6)
        if len(D) == 1:
            inner = [] if txt >= 20 else D
        else:
            inner = [x for x in D if area(x[0]) < 0.75 * area(B)]
        organic = sum(x[1] for x in inner)
        n_inner = len(inner)
        if organic == 0 and n_inner < 10:
            conts.append(B)                                     # boxes, rules, small tables
        elif txt >= 20 and n_inner <= 2:
            conts.append(B)                                     # speech bubble / callout shape
        else:
            figs.append(B)
    return figs, conts


# ----------------------------------------------------------------------------- page
def process_page(doc, pno, cfg, info, ocr):
    page = doc[pno]
    W, H = page.rect.width, page.rect.height
    pa = W * H
    out = Path(cfg["out"])
    img_dir = out / "images"
    body, hs = info["body"], info["heading_sizes"]
    skipped = []

    # 1. text
    text_els = []
    for b in page.get_text("dict", flags=TEXT_FLAGS)["blocks"]:
        if b.get("type") != 0:
            continue
        ls = [x for x in (norm_line(l) for l in b["lines"]) if x]
        if not ls:
            continue
        for sub in segment(ls):
            e = make_text_el(sub, body, hs, cfg["dehyphenate"])
            if e:
                text_els.append(e)
    n_chars = sum(e.d["chars"] for e in text_els)

    # 2. rasters
    rasters = []
    page_rect = (0, 0, W, H)
    for im in page.get_image_info(xrefs=True):
        bb = tuple(im["bbox"])
        w, h = bb[2] - bb[0], bb[3] - bb[1]
        xr = im.get("xref", 0)
        if min(w, h) < cfg["min_pt"]:
            skipped.append({"reason": "tiny", "xref": xr, "bbox": [round(v, 1) for v in bb]})
            continue
        bb = (max(0, bb[0]), max(0, bb[1]), min(W, bb[2]), min(H, bb[3]))
        if xr and xr in info["recurring"] and not cfg["keep_recurring"]:
            r = save_raster(doc, xr, img_dir)
            skipped.append({"reason": "recurring", "xref": xr, "file": r[0] if r else None,
                            "bbox": [round(v, 1) for v in bb]})
            continue
        rasters.append({"bbox": bb, "xref": xr, "bg": area(bb) >= 0.8 * pa})

    # 3. vectors
    vec_figs, containers = analyse_vectors(page, pa, text_els, cfg)

    dominant_rasters = [
        r for r in rasters
        if area(r["bbox"]) >= 0.55 * pa
        and (r["bbox"][2] - r["bbox"][0]) >= 0.75 * W
        and (r["bbox"][3] - r["bbox"][1]) >= 0.75 * H
    ]

    # 4. merge ordinary raster figures + vector figures. A page-sized raster
    # stays independent so nearby vector marks cannot hide a scanned page.
    dominant_ids = {id(r) for r in dominant_rasters}
    items = [
        ("r", r) for r in rasters if not r["bg"] and id(r) not in dominant_ids
    ] + [("v", {"bbox": b}) for b in vec_figs]
    comps = []
    for members in cluster_rects([it[1]["bbox"] for it in items], cfg["merge_tol"]):
        ms = [items[i] for i in members]
        if len(ms) > 1 and area(union_b([m[1]["bbox"] for m in ms])) > cfg["max_fig_frac"] * pa:
            comps += [[m] for m in ms]          # safety valve: do not fuse half the page
        else:
            comps.append(ms)
    comps.extend([[('r', r)] for r in dominant_rasters if not r["bg"]])
    comps.sort(key=lambda c: (union_b([m[1]["bbox"] for m in c])[1], union_b([m[1]["bbox"] for m in c])[0]))

    def do_ocr(path, scan=False):
        return ocr.run(out / path, scan=scan) if ocr.ok else None

    # Raster geometry is stronger evidence of a scanned page than the absence
    # of PDF text/vector objects: scans often have noisy hidden text layers or
    # small vector marks. Keep the old sparse-page signal for smaller scans.
    is_scan_page = bool(dominant_rasters) or (n_chars < 15 and bool(rasters))
    if is_scan_page:
        coverage = max((area(r["bbox"]) / pa for r in rasters), default=0.0)
        logger.info(
            "PDF page raster classification: page=%d scan_candidate=true native_text_chars=%d vector_figures=%d raster_coverage=%.3f",
            pno + 1,
            n_chars,
            len(vec_figs),
            coverage,
        )
    visual, k = [], 0
    for ms in comps:
        k += 1
        bb = union_b([m[1]["bbox"] for m in ms])
        if len(ms) == 1 and ms[0][0] == "r":
            r = ms[0][1]
            saved = None if cfg["raster_mode"] == "render" or not r["xref"] else save_raster(doc, r["xref"], img_dir)
            if saved is None:
                saved = render_clip(page, bb, cfg["dpi"], cfg["max_px"], img_dir, f"img_p{pno + 1:04d}_{k:02d}.png")
            if saved is None:
                continue
            is_scan = is_scan_page and area(bb) >= 0.25 * pa
            o = do_ocr(saved[0], scan=is_scan) if min(bb[2] - bb[0], bb[3] - bb[1]) >= cfg["ocr_min_pt"] else None
            ocr_usable = Ocr._usable_scan_text(o) if is_scan else False
            visual.append(El(
                "image", bb, file=saved[0], px=[saved[1], saved[2]],
                role="scan" if is_scan else "image", ocr=o, scan=is_scan,
                ocr_usable=ocr_usable, ocr_incomplete=is_scan and not ocr_usable,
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
        visual.append(El("figure", bb, file=saved[0], px=[saved[1], saved[2]], role="figure",
                         parts=parts, ocr_parts=part_ocr, vector_only=not parts, ocr=None, inner_text=[]))

    # 5. attach text that lives inside figures
    for fg in [v for v in visual if v.kind == "figure"]:
        inside = [t for t in text_els if frac_inside(t.bbox, fg.bbox) >= 0.6
                  and not (t.d["role"] == "body" and t.d["chars"] > 200)]
        for t in inside:
            text_els.remove(t)
        fg.d["inner_text"] = [t.d["text"] for t in xy_cut(inside, 6.0, 1.0)]
        if fg.d["vector_only"] and not inside:
            fg.d["ocr"] = do_ocr(fg.d["file"]) if (ocr.ok and area(fg.bbox) > 40 * 40) else None

    # 6. backgrounds (full-page rasters) are kept, flagged, and placed first
    bg_els = []
    for r in rasters:
        if r["bg"] and r["xref"]:
            s = save_raster(doc, r["xref"], img_dir)
            if s:
                scan = is_scan_page
                o = do_ocr(s[0], scan=scan)
                ocr_usable = Ocr._usable_scan_text(o) if scan else False
                bg_els.append(El(
                    "image", r["bbox"], file=s[0], px=[s[1], s[2]],
                    role="scan" if scan else "background", ocr=o, scan=scan,
                    ocr_usable=ocr_usable, ocr_incomplete=scan and not ocr_usable,
                ))

    scan_elements = [e for e in visual + bg_els if e.d.get("scan")]
    if any(e.d.get("ocr_usable") for e in scan_elements):
        # A good OCR pass replaces the hidden/overlapping PDF text layer for
        # the scanned region, avoiding duplicate paragraphs in the Markdown.
        scan_boxes = [e.bbox for e in scan_elements if e.d.get("ocr_usable")]
        text_els = [
            text_el for text_el in text_els
            if not any(frac_inside(text_el.bbox, box) >= 0.8 for box in scan_boxes)
        ]
    for element in scan_elements:
        logger.info(
            "PDF page OCR quality: page=%d status=%s chars=%d confidence=%s image_retained=%s",
            pno + 1,
            "usable" if element.d.get("ocr_usable") else "incomplete",
            sum(char.isalnum() for char in (element.d.get("ocr") or {}).get("text", "")),
            (element.d.get("ocr") or {}).get("conf", "unavailable"),
            not element.d.get("ocr_usable"),
        )

    # 7. atomic groups: boxes / sticky notes / text on pictures
    els = text_els + [v for v in visual]
    cont = [(c, None) for c in containers] + [(v.bbox, v) for v in visual if v.kind == "image"]
    gid = 0
    for cb, selfel in sorted(cont, key=lambda c: area(c[0])):
        if area(cb) >= 0.6 * pa:
            continue
        members = [e for e in els if e is not selfel and frac_inside(e.bbox, cb) >= 0.8]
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

    # 8. running heads / page numbers, then ordering
    heads, top = [], []
    bs = body["size"] if body else 10.0
    for e in els:
        if (e.kind == "text" and e.d["size"] <= bs * 1.15 and e.d["chars"] <= 100
                and (e.bbox[3] <= 0.07 * H or e.bbox[1] >= 0.93 * H)):
            e.d["role"] = "running_head"
            heads.append(e)
        else:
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
        d = {"order": i, "type": e.kind, "role": e.d.get("role"), "bbox": [round(v, 1) for v in e.bbox],
             "aside": bool(aside), "group": group}
        if e.kind == "text":
            d.update(text=e.d["text"], md=e.d["md"], level=e.d["level"], font=e.d["font"], size=e.d["size"])
        else:
            d.update(file=e.d["file"], px=e.d["px"], ocr=e.d.get("ocr"))
            if e.d.get("scan"):
                d.update(
                    scan=True,
                    ocr_usable=bool(e.d.get("ocr_usable")),
                    ocr_incomplete=bool(e.d.get("ocr_incomplete")),
                )
            if e.kind == "figure":
                d.update(parts=e.d["parts"], ocr_parts=e.d["ocr_parts"], inner_text=e.d["inner_text"])
        elements.append(d)
    head_d = [{"text": h.d["text"], "bbox": [round(v, 1) for v in h.bbox]} for h in heads]

    if cfg["debug"]:
        debug_overlay(page, ordered, heads, out / "debug" / f"page_{pno + 1:04d}.png")
    return {"page": pno + 1, "width": round(W, 1), "height": round(H, 1), "elements": elements,
            "running_heads": head_d, "skipped": skipped}


def debug_overlay(page, ordered, heads, path):
    col = {"text": (0.85, 0.1, 0.1), "image": (0.1, 0.55, 0.1), "figure": (0.1, 0.55, 0.1), "group": (0.8, 0.45, 0.0)}
    for e in heads:
        page.draw_rect(fitz.Rect(e.bbox), color=(0.6, 0.6, 0.6), width=0.6)
    for i, e in enumerate(ordered, 1):
        c = (0.1, 0.2, 0.9) if e.aside else col[e.kind]
        page.draw_rect(fitz.Rect(e.bbox), color=c, width=1.2)
        for kid in e.kids:
            page.draw_rect(fitz.Rect(kid.bbox), color=c, width=0.4)
        p = fitz.Point(e.bbox[0] + 1, e.bbox[1] + 11)
        page.draw_rect(fitz.Rect(p.x - 1, p.y - 10, p.x + 7 + 6 * len(str(i)), p.y + 2), color=c, fill=(1, 1, 1), width=0.5)
        page.insert_text(p, str(i), fontsize=10, color=c)
    path.parent.mkdir(parents=True, exist_ok=True)
    page.get_pixmap(dpi=70).save(str(path))


# ----------------------------------------------------------------------------- document
def scan_document(path: str, sample: int = 60, page_limit: Optional[int] = None) -> dict[str, Any]:
    doc = fitz.open(path)
    n = len(doc)
    inspected_pages = n if page_limit is None else min(n, page_limit)
    tally, sizes = Counter(), Counter()
    idx = sorted({int(i * (inspected_pages - 1) / max(1, min(sample, inspected_pages) - 1)) for i in range(min(sample, inspected_pages))}) if inspected_pages else []
    for i in idx:
        for b in doc[i].get_text("dict", flags=TEXT_FLAGS)["blocks"]:
            if b.get("type") != 0:
                continue
            for ln in b["lines"]:
                for sp in ln["spans"]:
                    c = len(sp["text"].strip())
                    if c and not span_style(sp)[0]:
                        sizes[round(sp["size"] * 2) / 2] += c
                        tally[(family(sp["font"]), round(sp["size"] * 2) / 2)] += c
    body, hs = None, []
    if tally:
        (fam, size), _ = tally.most_common(1)[0]
        body = {"family": fam, "size": size}
        hs = sorted({s for s, c in sizes.items() if s >= size * 1.2 and c >= 20}, reverse=True)[:4]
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
                    info = doc.extract_image(xr)
                    digests[xr] = sha(info["image"]) if info and info.get("image") else None
                except Exception:
                    digests[xr] = None
            if digests[xr]:
                by_hash[digests[xr]].append((xr, p))
        for items in by_hash.values():
            if len({p for _, p in items}) >= thr:
                rec.update(xr for xr, _ in items)
    recurring = sorted(rec)
    meta = dict(doc.metadata or {})
    doc.close()
    return {"pages": n, "body": body, "heading_sizes": hs, "recurring": recurring, "meta": meta}


def worker(args: tuple[Any, ...]) -> list[dict[str, Any]]:
    if len(args) not in (4, 5):
        raise ValueError("worker expects (path, pages, config, info[, progress_callback]).")
    path, pages, cfg, info = args[:4]
    progress_callback: Optional[Callable[[int, int], None]] = args[4] if len(args) == 5 else None
    if progress_callback is not None and not callable(progress_callback):
        raise TypeError("progress_callback must be callable.")
    info = dict(info, recurring=set(info["recurring"]))
    doc = fitz.open(path)
    ocr = Ocr(cfg, quiet=True)
    res = []
    for p in pages:
        page_started = time.perf_counter()
        page_status = "ok"
        logger.info("PDF extraction page started: %d/%d", p + 1, int(info["pages"]))
        try:
            res.append(process_page(doc, p, cfg, info, ocr))
        except Exception as e:                      # never lose the whole book to one bad page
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


def to_markdown(pages, cfg):
    out = []
    inline_ocr = lambda o: " / ".join(ln for ln in o["text"].splitlines() if ln.strip())
    for pg in pages:
        out.append(f"\n<!-- page {pg['page']} -->\n")
        prev = None
        if cfg["running_heads"]:
            for h in pg.get("running_heads", []):
                out.append(f"<!-- running head: {h['text']} -->")
        for e in pg["elements"]:
            q = "> " if e["aside"] else ""
            chunk = ""
            if e["type"] == "text":
                if e["role"] == "heading":
                    chunk = "#" * min(6, max(1, e["level"])) + " " + e["text"].replace("\n", " ")
                elif e["role"] == "code":
                    chunk = "```\n" + e["text"] + "\n```"
                else:
                    chunk = e["md"]
            else:
                if e.get("scan") and e.get("ocr") and e.get("ocr_usable"):
                    if cfg.get("no_scan_images"):
                        chunk = e["ocr"]["text"]
                    else:
                        chunk = f"![{e['role']} p{pg['page']}]({e['file']})\n\n" + e["ocr"]["text"]
                else:
                    chunk = f"![{e['role']} p{pg['page']}]({e['file']})"
                    if e.get("ocr"):
                        chunk += "\n\n> *OCR (conf {conf}):* {t}".format(conf=e["ocr"]["conf"], t=inline_ocr(e["ocr"]))
                    if e.get("scan") and e.get("ocr_incomplete"):
                        chunk = (
                            f"<!-- OCR incomplete on PDF page {pg['page']}; source scan retained for review -->\n"
                            + chunk
                        )
                    for o in e.get("ocr_parts") or []:
                        chunk += "\n\n> *OCR (conf {conf}):* {t}".format(conf=o["conf"], t=inline_ocr(o))
                    if e.get("inner_text"):
                        chunk += "\n\n> *Text in figure:* " + " / ".join(t.replace("\n", " ") for t in e["inner_text"])
            if q:
                same_run = prev is not None and prev["aside"] and e["group"] is not None and prev["group"] == e["group"]
                chunk = "\n".join(q + ln for ln in chunk.splitlines())
                if not same_run:
                    chunk = "> *(side note)*\n" + chunk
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


def main():
    ap = argparse.ArgumentParser(description="Reading-order-aware PDF extraction (text, images, vector figures, OCR)")
    ap.add_argument("pdf")
    ap.add_argument("-o", "--out", default="extracted")
    ap.add_argument("--pages", help="e.g. 1-10,15,20-")
    ap.add_argument("--workers", type=int, default=min(4, multiprocessing.cpu_count()))
    ap.add_argument("--dpi", type=int, default=200, help="render DPI for vector/composite figures")
    ap.add_argument("--max-px", type=int, default=4200, help="max pixels on the long side of a render")
    ap.add_argument("--raster-mode", choices=["extract", "render"], default="extract",
                    help="extract=original embedded bytes; render=what the page shows (clips, rotation baked in)")
    ap.add_argument("--asides", choices=["inline", "end"], default="inline",
                    help="inline=margin notes inserted after the element they sit beside; end=after page flow")
    ap.add_argument("--ocr", choices=["auto", "tesseract", "paddle", "none"], default="auto")
    ap.add_argument("--lang", default="eng", help="Tesseract language(s), e.g. eng or amh+eng")
    ap.add_argument("--psm", type=int, default=None,
                    help="Tesseract PSM (default: auto -> 6 on scanned pages, 11 on diagrams)")
    ap.add_argument("--ocr-conf", type=float, default=60.0, help="drop OCR words below this confidence")
    ap.add_argument("--ocr-min-pt", type=float, default=24.0, help="skip OCR on images smaller than this (pt)")
    ap.add_argument("--tesseract-cmd", help=r"e.g. C:\Program Files\Tesseract-OCR\tesseract.exe")
    ap.add_argument("--tessdata-dir", help="folder containing .traineddata language files (sets TESSDATA_PREFIX)")
    ap.add_argument("--no-scan-images", action="store_true",
                    help="omit page image embeds in Markdown for full-page scans that have OCR text")
    ap.add_argument("--vec-gap", type=float, default=4.0, help="max gap (pt) joining vector paths into one drawing")
    ap.add_argument("--merge-tol", type=float, default=1.5, help="touch tolerance (pt) for merging figure parts")
    ap.add_argument("--max-fig-frac", type=float, default=0.7, help="never merge parts into a figure bigger than this page fraction")
    ap.add_argument("--min-pt", type=float, default=4.0, help="ignore images thinner than this (pt)")
    ap.add_argument("--keep-recurring", action="store_true", help="treat repeated decoration images as content")
    ap.add_argument("--no-parts", action="store_true", help="do not save original rasters inside composite figures")
    ap.add_argument("--no-dehyphenate", action="store_true")
    ap.add_argument("--running-heads", action="store_true", help="emit running heads/page numbers as comments in Markdown")
    ap.add_argument("--debug", action="store_true", help="write numbered reading-order overlays to debug/")
    a = ap.parse_args()

    pdf = Path(a.pdf)
    if not pdf.exists():
        sys.exit(f"File not found: {pdf}")
    out = Path(a.out)
    (out / "images").mkdir(parents=True, exist_ok=True)
    cfg = dict(out=str(out), dpi=a.dpi, max_px=a.max_px, raster_mode=a.raster_mode, asides=a.asides, ocr=a.ocr,
               lang=a.lang, psm=a.psm, ocr_conf=a.ocr_conf, ocr_min_pt=a.ocr_min_pt, tesseract_cmd=a.tesseract_cmd,
               tessdata_dir=a.tessdata_dir, no_scan_images=a.no_scan_images,
               vec_gap=a.vec_gap, merge_tol=a.merge_tol, max_fig_frac=a.max_fig_frac, min_pt=a.min_pt,
               keep_recurring=a.keep_recurring, save_parts=not a.no_parts, dehyphenate=not a.no_dehyphenate,
               running_heads=a.running_heads, debug=a.debug)

    t0 = time.time()
    info = scan_document(str(pdf))
    pages = parse_pages(a.pages, info["pages"])
    print(f"{info['pages']} pages | body font: {info['body']} | heading sizes: {info['heading_sizes']} "
          f"| recurring images: {len(info['recurring'])}")
    probe = Ocr(cfg)
    print(f"OCR engine: {probe.engine if probe.ok else 'none'}")
    del probe

    chunk = max(1, min(25, math.ceil(len(pages) / (max(1, a.workers) * 4))))
    jobs = [(str(pdf), pages[i:i + chunk], cfg, info) for i in range(0, len(pages), chunk)]
    results = {}
    if a.workers <= 1:
        for j in jobs:
            for r in worker(j):
                results[r["page"]] = r
            print(f"  pages done: {len(results)}/{len(pages)}", end="\r")
    else:
        with ProcessPoolExecutor(max_workers=a.workers) as ex:
            for fut in as_completed([ex.submit(worker, j) for j in jobs]):
                for r in fut.result():
                    results[r["page"]] = r
                print(f"  pages done: {len(results)}/{len(pages)}", end="\r")
    print()

    ordered = [results[k] for k in sorted(results)]
    (out / "book.md").write_text(to_markdown(ordered, cfg), encoding="utf-8")
    (out / "book.json").write_text(json.dumps({"meta": info["meta"], "pages": ordered}, ensure_ascii=False, indent=1),
                                   encoding="utf-8")
    counts = Counter(e["type"] for p in ordered for e in p["elements"])
    ocr_els = sum(1 for p in ordered for e in p["elements"] if e.get("ocr") or e.get("ocr_parts"))
    errors = [p["page"] for p in ordered if "error" in p]
    (out / "manifest.json").write_text(json.dumps({
        "source": str(pdf), "pages_processed": len(ordered), "element_counts": counts, "ocr_elements": ocr_els,
        "recurring_xrefs": info["recurring"], "body_font": info["body"], "heading_sizes": info["heading_sizes"],
        "pages_with_errors": errors, "settings": cfg, "seconds": round(time.time() - t0, 1)}, indent=1))
    print(f"Done in {time.time() - t0:.1f}s | elements: {dict(counts)} | ocr blocks: {ocr_els} | pages with errors: {errors or 'none'}")
    print(f"Open {out / 'book.md'}" + (f" and compare against {out / 'debug'}" if a.debug else ""))


if __name__ == "__main__":
    multiprocessing.freeze_support()
    main()
