"""Warm in-process native visual grounding & fast local OCR (zero subprocess overhead).

Uses ctypes -> libtesseract.so.5 kept warm in memory (~18-50 ms on crops, ~70-150 ms on
active windows) with OpenCV native-resolution checkbox/radio/input box refinement.

Key capabilities:
  - find_text(img, query, near=..., kind=..., occurrence=1) -> exact native pixel center
  - nearby_text(img, xy, radius_px=140) -> fast ~15 ms diagnostics when a click misses
  - read_crop_ocr(img) -> (text, min_conf, mean_conf, ms) for high-confidence fast reads
  - Frame-keyed OCR index cache so batched calls in one turn pay OCR cost only ONCE
"""
from __future__ import annotations

import ctypes
import difflib
import os
import re
import threading
import time
from concurrent.futures import Future
from dataclasses import dataclass
from pathlib import Path

import cv2
import numpy as np

_LIB_CANDIDATES = [
    "/usr/lib/x86_64-linux-gnu/libtesseract.so.5",
    "/usr/lib/aarch64-linux-gnu/libtesseract.so.5",
    "/usr/lib/libtesseract.so.5",
    "/usr/local/lib/libtesseract.so.5",
    "/opt/homebrew/lib/libtesseract.dylib",
    "libtesseract.so.5",
    "libtesseract.so.4",
    "tesseract53.dll",
    "libtesseract-5.dll",
]

_TESSDATA_CANDIDATES = [
    os.environ.get("TESSDATA_PREFIX", ""),
    "/usr/share/tesseract-ocr/5/tessdata",
    "/usr/share/tesseract-ocr/4.00/tessdata",
    "/usr/share/tessdata",
    "/opt/homebrew/share/tessdata",
    "C:/Program Files/Tesseract-OCR/tessdata",
]


@dataclass(frozen=True)
class WordBox:
    text: str
    norm: str
    x: int
    y: int
    w: int
    h: int
    conf: float
    line_key: tuple[int, int, int]

    @property
    def cx(self) -> int:
        return self.x + self.w // 2

    @property
    def cy(self) -> int:
        return self.y + self.h // 2

    @property
    def x2(self) -> int:
        return self.x + self.w

    @property
    def y2(self) -> int:
        return self.y + self.h


@dataclass(frozen=True)
class MatchBox:
    text: str
    x: int
    y: int
    w: int
    h: int
    click_x: int
    click_y: int
    score: float
    refined: str = ""


def _norm_token(s: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", s.casefold())


def _norm_phrase(s: str) -> str:
    return " ".join(re.sub(r"[^a-z0-9+$€£%@._/-]+", " ", s.casefold()).split())


def _norm_alnum_phrase(s: str) -> str:
    return " ".join(re.sub(r"[^a-z0-9]+", " ", s.casefold()).split())


def _find_tessdata() -> str | None:
    for cand in _TESSDATA_CANDIDATES:
        if not cand:
            continue
        p = Path(cand)
        if (p / "eng.traineddata").is_file():
            return str(p)
        if (p / "tessdata" / "eng.traineddata").is_file():
            return str(p / "tessdata")
    return None


class _WarmTesseract:
    """Thread-safe warm libtesseract C API handle (zero subprocess spawn cost)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._lib = None
        self._api = None
        self._init_done = False
        self._available = False

    @property
    def available(self) -> bool:
        self._ensure_init()
        return self._available

    def _ensure_init(self) -> None:
        if self._init_done:
            return
        with self._lock:
            if self._init_done:
                return
            self._init_done = True
            tessdata = _find_tessdata()
            if not tessdata:
                return
            for lib_path in _LIB_CANDIDATES:
                try:
                    lib = ctypes.CDLL(lib_path)
                    if not hasattr(lib, "TessBaseAPIGetTsvText"):
                        continue
                    lib.TessBaseAPICreate.restype = ctypes.c_void_p
                    lib.TessBaseAPIInit3.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_char_p]
                    lib.TessBaseAPIInit3.restype = ctypes.c_int
                    lib.TessBaseAPISetPageSegMode.argtypes = [ctypes.c_void_p, ctypes.c_int]
                    lib.TessBaseAPISetVariable.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_char_p]
                    lib.TessBaseAPISetVariable.restype = ctypes.c_int
                    lib.TessBaseAPISetImage.argtypes = [
                        ctypes.c_void_p, ctypes.c_void_p,
                        ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                    ]
                    lib.TessBaseAPIGetTsvText.argtypes = [ctypes.c_void_p, ctypes.c_int]
                    lib.TessBaseAPIGetTsvText.restype = ctypes.c_void_p
                    lib.TessDeleteText.argtypes = [ctypes.c_void_p]
                    lib.TessBaseAPIDelete.argtypes = [ctypes.c_void_p]

                    api = lib.TessBaseAPICreate()
                    if not api:
                        continue
                    rc = lib.TessBaseAPIInit3(api, tessdata.encode("utf-8"), b"eng")
                    if rc != 0:
                        lib.TessBaseAPIDelete(api)
                        continue
                    lib.TessBaseAPISetVariable(api, b"user_defined_dpi", b"96")
                    lib.TessBaseAPISetPageSegMode(api, 6)
                    self._lib = lib
                    self._api = api
                    self._available = True
                    return
                except Exception:
                    continue

    def scan_tsv(self, gray: np.ndarray, psm: int = 11) -> str:
        """Run OCR on a contiguous uint8 grayscale image and return TSV output."""
        self._ensure_init()
        if not self._available or self._lib is None or self._api is None:
            return ""
        if not gray.flags["C_CONTIGUOUS"]:
            gray = np.ascontiguousarray(gray)
        h, w = gray.shape[:2]
        if w < 4 or h < 4 or _is_noisy_image(gray):
            return ""
        with self._lock:
            self._lib.TessBaseAPISetPageSegMode(self._api, int(psm))
            self._lib.TessBaseAPISetImage(self._api, gray.ctypes.data, w, h, 1, gray.strides[0])
            ptr = self._lib.TessBaseAPIGetTsvText(self._api, 0)
            if not ptr:
                return ""
            try:
                return ctypes.string_at(ptr).decode("utf-8", "ignore")
            finally:
                self._lib.TessDeleteText(ptr)

    def close(self) -> None:
        with self._lock:
            if self._lib is not None and self._api is not None:
                try:
                    self._lib.TessBaseAPIDelete(self._api)
                except Exception:
                    pass
            self._api = None
            self._available = False


def _is_noisy_image(gray: np.ndarray) -> bool:
    """Fast 0.2 ms check: reject pure random noise / extreme high-frequency grain that stalls OCR."""
    if gray.shape[0] < 8 or gray.shape[1] < 8:
        return False
    sub = gray[::4, ::4].astype(np.int16)
    if sub.shape[1] < 3 or sub.shape[0] < 3:
        return False
    # Clean UI text screens have large flat areas (mean adjacent diff ~1..18);
    # dense random noise has mean adjacent diff ~85 (uniform 0..255).
    hd = float(np.mean(np.abs(sub[:, 1:] - sub[:, :-1])))
    vd = float(np.mean(np.abs(sub[1:, :] - sub[:-1, :])))
    return min(hd, vd) > 42.0


def _prepare_gray(img: np.ndarray, max_dim: int = 1440, min_upscale_h: int = 140) -> tuple[np.ndarray, float]:
    """Convert BGR/BGRA/gray to high-contrast dark-on-light grayscale; returns (gray, inv_scale)."""
    if img.ndim == 3:
        if img.shape[2] == 4:
            gray = cv2.cvtColor(img, cv2.COLOR_BGRA2GRAY)
        else:
            gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)
    else:
        gray = img

    h, w = gray.shape[:2]
    scale = 1.0
    if max(w, h) > max_dim:
        scale = max_dim / float(max(w, h))
        gray = cv2.resize(gray, (max(2, round(w * scale)), max(2, round(h * scale))), interpolation=cv2.INTER_AREA)
    elif h < min_upscale_h and w < 640:
        scale = 2.0
        gray = cv2.resize(gray, (w * 2, h * 2), interpolation=cv2.INTER_CUBIC)

    # Auto-invert dark-mode surfaces so OCR sees crisp dark ink on light background.
    sample = gray[::4, ::4]
    if float(np.median(sample)) < 118.0:
        gray = 255 - gray

    if not gray.flags["C_CONTIGUOUS"]:
        gray = np.ascontiguousarray(gray)
    return gray, 1.0 / scale


def _parse_tsv(tsv: str, inv_scale: float) -> list[WordBox]:
    words: list[WordBox] = []
    if not tsv:
        return words
    for line in tsv.splitlines()[1:]:
        cols = line.split("\t")
        if len(cols) < 12:
            continue
        txt = cols[11].strip()
        if not txt:
            continue
        try:
            conf = float(cols[10])
            if conf < 15.0:
                continue
            bx = round(int(cols[6]) * inv_scale)
            by = round(int(cols[7]) * inv_scale)
            bw = max(1, round(int(cols[8]) * inv_scale))
            bh = max(1, round(int(cols[9]) * inv_scale))
            lk = (int(cols[2]), int(cols[3]), int(cols[4]))
        except ValueError:
            continue
        words.append(WordBox(txt, _norm_token(txt), bx, by, bw, bh, conf, lk))
    return words


def _group_lines(words: list[WordBox]) -> list[list[WordBox]]:
    """Group OCR words into visual horizontal lines sorted top-to-bottom, left-to-right."""
    if not words:
        return []
    # Merge words that share close vertical centers (Tesseract PSM 11 sometimes splits same-row words).
    sorted_w = sorted(words, key=lambda w: (w.cy, w.x))
    lines: list[list[WordBox]] = []
    for w in sorted_w:
        placed = False
        for ln in reversed(lines[-6:]):
            avg_cy = sum(x.cy for x in ln) / len(ln)
            avg_h = max(10.0, sum(x.h for x in ln) / len(ln))
            if abs(w.cy - avg_cy) <= avg_h * 0.65:
                ln.append(w)
                placed = True
                break
        if not placed:
            lines.append([w])
    for ln in lines:
        ln.sort(key=lambda w: w.x)
    lines.sort(key=lambda ln: (sum(w.cy for w in ln) / len(ln), ln[0].x))
    return lines


def _span_box(span: list[WordBox]) -> tuple[int, int, int, int, str]:
    x0 = min(w.x for w in span)
    y0 = min(w.y for w in span)
    x1 = max(w.x2 for w in span)
    y1 = max(w.y2 for w in span)
    return x0, y0, max(1, x1 - x0), max(1, y1 - y0), " ".join(w.text for w in span)


def _match_phrases_in_lines(lines: list[list[WordBox]], query: str) -> list[tuple[int, int, int, int, str, float]]:
    """Find candidate phrase boxes matching `query` with quality score in [0, 1]."""
    q_raw = query.strip()
    if not q_raw:
        return []
    q_norm = _norm_phrase(q_raw)
    q_alnum = _norm_alnum_phrase(q_raw)
    q_compact = q_alnum.replace(" ", "")
    q_tokens = [t for t in q_alnum.split() if t]
    if not q_tokens:
        q_tokens = [t for t in q_norm.split() if t]
    if not q_tokens:
        return []

    n_q = len(q_tokens)
    results: list[tuple[int, int, int, int, str, float]] = []

    for ln in lines:
        n_ln = len(ln)
        if n_ln == 0:
            continue
        # Evaluate sliding windows down to 1 token so RapidOCR fused tokens
        # (e.g. "Auto-SaveLogs" for "Auto-Save Logs") still match cleanly.
        min_k = 1
        max_k = min(n_ln, n_q + 2)
        best_in_line: list[tuple[int, int, int, int, str, float]] = []
        for i in range(n_ln):
            for k in range(min_k, max_k + 1):
                j = i + k
                if j > n_ln:
                    break
                span = ln[i:j]
                # Reject spans crossing huge horizontal gaps (> 6x average char height) — separate columns!
                gap_bad = False
                for m in range(len(span) - 1):
                    gap = span[m + 1].x - span[m].x2
                    if gap > max(68, max(span[m].h, span[m + 1].h) * 4.5):
                        gap_bad = True
                        break
                if gap_bad:
                    continue

                raw_s = " ".join(w.text for w in span)
                s_norm = _norm_phrase(raw_s)
                s_alnum = _norm_alnum_phrase(raw_s)
                s_compact = s_alnum.replace(" ", "")
                if not s_alnum and not s_norm:
                    continue

                score = 0.0
                if s_norm == q_norm and q_norm:
                    score = 1.0
                elif s_alnum == q_alnum and q_alnum:
                    score = 0.98
                elif s_compact == q_compact and q_compact:
                    score = 0.97
                elif q_alnum and q_alnum in s_alnum and k == n_q:
                    # Tight substring match inside a word/label (e.g. "Search" in "Search...")
                    ratio = len(q_alnum) / max(1, len(s_alnum))
                    score = 0.86 + 0.10 * ratio
                elif n_q == 1 and q_alnum and len(q_alnum) >= 3 and s_alnum.startswith(q_alnum):
                    score = 0.88
                else:
                    # Fuzzy sequence match (handles single OCR character slips like l/I, 0/O)
                    if q_alnum and s_alnum:
                        r = difflib.SequenceMatcher(None, q_alnum, s_alnum).ratio()
                        if q_compact and s_compact:
                            r = max(r, difflib.SequenceMatcher(None, q_compact, s_compact).ratio() * 0.97)
                        if r >= 0.80:
                            score = r * 0.92

                if score >= 0.74:
                    x0, y0, bw, bh, txt = _span_box(span)
                    best_in_line.append((x0, y0, bw, bh, txt, score))

        # Non-maximum suppression within the same line so overlapping spans collapse to the tightest best hit.
        best_in_line.sort(key=lambda item: (-item[5], item[2]))
        kept: list[tuple[int, int, int, int, str, float]] = []
        for cand in best_in_line:
            cx0, cy0, cw, ch, _, _ = cand
            cx1 = cx0 + cw
            overlaps = False
            for kx0, ky0, kw, kh, _, _ in kept:
                kx1 = kx0 + kw
                inter = max(0, min(cx1, kx1) - max(cx0, kx0))
                if inter > 0.35 * min(cw, kw):
                    overlaps = True
                    break
            if not overlaps:
                kept.append(cand)
        results.extend(kept)

    return results


# ---------------------------------------------------------------------------
# OpenCV Native-Resolution Control Refinement (Checkboxes, Radios, Inputs)
# ---------------------------------------------------------------------------
def _refine_checkbox_or_radio(img: np.ndarray, bx: int, by: int, bw: int, bh: int) -> tuple[int, int, str]:
    """Locate a small square checkbox or circular radio control immediately left of the label."""
    h_img, w_img = img.shape[:2]
    cy = by + bh // 2
    # Search native 1:1 patch immediately left of the text label; also extend slightly into bx
    # because RapidOCR bounding boxes sometimes swallow a leading checkbox/radio glyph.
    rx0 = max(0, bx - max(48, int(bh * 3.0)))
    rx1 = min(w_img, bx + max(28, int(bh * 1.8)))
    ry0 = max(0, cy - max(18, bh))
    ry1 = min(h_img, cy + max(18, bh))
    if rx1 - rx0 < 12 or ry1 - ry0 < 12:
        return bx + bw // 2, cy, "label_center"

    patch = img[ry0:ry1, rx0:rx1]
    gray = cv2.cvtColor(patch, cv2.COLOR_BGRA2GRAY) if patch.ndim == 3 and patch.shape[2] == 4 else (
        cv2.cvtColor(patch, cv2.COLOR_BGR2GRAY) if patch.ndim == 3 else patch
    )
    edges = cv2.Canny(gray, 45, 130)
    edges = cv2.dilate(edges, np.ones((2, 2), np.uint8), iterations=1)
    cnts, _ = cv2.findContours(edges, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)

    best = None
    best_score = 1e9
    patch_cy = cy - ry0
    bx_local = bx - rx0
    for c in cnts:
        cx, ctop, cw, ch = cv2.boundingRect(c)
        if 9 <= cw <= 30 and 9 <= ch <= 30:
            ar = cw / float(ch)
            if 0.72 <= ar <= 1.38:
                ccy = ctop + ch / 2.0
                if abs(ccy - patch_cy) <= max(14, bh * 0.9):
                    roi = edges[ctop : ctop + ch, cx : cx + cw]
                    top_cov = float((roi[:2, :] > 0).mean())
                    bot_cov = float((roi[-2:, :] > 0).mean())
                    lft_cov = float((roi[:, :2] > 0).mean())
                    rgt_cov = float((roi[:, -2:] > 0).mean())
                    closed_box = (min(top_cov, bot_cov, lft_cov, rgt_cov) >= 0.45)
                    # Prefer closed square/circle boxes over open letter strokes, and closest to label left edge `bx`.
                    edge_dist = abs((cx + cw) - bx_local) if (cx + cw) <= bx_local else max(0, cx - bx_local)
                    score = edge_dist + abs(ccy - patch_cy) * 1.8 - (28.0 if closed_box else 0.0)
                    if score < best_score:
                        best_score = score
                        best = (rx0 + cx + cw // 2, ry0 + ctop + ch // 2)
    if best is not None:
        return best[0], best[1], "checkbox_box"
    return bx + bw // 2, cy, "label_center"


def _find_input_rect(gray: np.ndarray, rx0: int, ry0: int, rx1: int, ry1: int) -> tuple[int, int] | None:
    """Find a crisp bordered text input rectangle inside gray[ry0:ry1, rx0:rx1]."""
    h, w = gray.shape[:2]
    x0, y0 = max(0, rx0), max(0, ry0)
    x1, y1 = min(w, rx1), min(h, ry1)
    if x1 - x0 < 50 or y1 - y0 < 18:
        return None
    patch = gray[y0:y1, x0:x1]
    edges = cv2.Canny(patch, 35, 110)
    edges = cv2.dilate(edges, np.ones((2, 2), np.uint8), iterations=1)
    cnts, _ = cv2.findContours(edges, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    best = None
    best_area = 0
    for c in cnts:
        cx, ctop, cw, ch = cv2.boundingRect(c)
        if cw >= 55 and 18 <= ch <= 64 and cw > ch * 1.4:
            area = cw * ch
            if area > best_area:
                best_area = area
                best = (x0 + cx + cw // 2, y0 + ctop + ch // 2)
    return best


def _refine_input_field(img: np.ndarray, bx: int, by: int, bw: int, bh: int) -> tuple[int, int, str]:
    """If text is placeholder inside input, click it; if it's a label, click the input below/right."""
    h_img, w_img = img.shape[:2]
    gray = cv2.cvtColor(img, cv2.COLOR_BGRA2GRAY) if img.ndim == 3 and img.shape[2] == 4 else (
        cv2.cvtColor(img, cv2.COLOR_BGR2GRAY) if img.ndim == 3 else img
    )
    cy = by + bh // 2

    # 1. Check if the text itself is already enclosed inside an input border (placeholder text!)
    around = _find_input_rect(gray, bx - 36, by - 22, bx + max(bw + 140, 220), by + bh + 22)
    if around is not None:
        # Verify the found box actually encloses the matched text vertically
        if abs(around[1] - cy) <= max(16, bh):
            return around[0], around[1], "input_placeholder"

    # 2. Check directly BELOW the label (most common form layout: <label> above <input>)
    below = _find_input_rect(gray, bx - 14, by + bh, bx + max(bw + 160, 280), by + bh + 66)
    if below is not None:
        return below[0], below[1], "input_below"

    # 3. Check directly to the RIGHT of the label (inline horizontal form layout)
    right = _find_input_rect(gray, bx + bw + 4, cy - 26, bx + bw + 280, cy + 26)
    if right is not None:
        return right[0], right[1], "input_right"

    return bx + bw // 2, cy, "label_center"


# ---------------------------------------------------------------------------
# Public Grounder Class (cached per frame_seq + rect)
# ---------------------------------------------------------------------------
class _WarmRapidOCR:
    """Lazy ONNX Runtime OCR fallback (catches faint placeholders, dark/colored CTAs, styled fonts)."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._ocr = None
        self._init_done = False
        self._available = False

    @property
    def available(self) -> bool:
        self._ensure_init()
        return self._available

    def _ensure_init(self) -> None:
        if self._init_done:
            return
        with self._lock:
            if self._init_done:
                return
            self._init_done = True
            try:
                from rapidocr_onnxruntime import RapidOCR
                # A thread pool per model per CPU core makes small desktop scans
                # much slower on large machines, especially alongside Whisper.
                self._ocr = RapidOCR(use_cls=False, intra_op_num_threads=2, inter_op_num_threads=1)
                self._available = True
            except Exception:
                self._ocr = None
                self._available = False

    def scan_words(self, img: np.ndarray, max_dim: int = 1120) -> list[WordBox]:
        self._ensure_init()
        if not self._available or self._ocr is None or img is None or img.size == 0:
            return []
        bgr = img[:, :, :3] if (img.ndim == 3 and img.shape[2] == 4) else img
        h, w = bgr.shape[:2]
        scale = 1.0
        if max(w, h) > max_dim:
            scale = max_dim / float(max(w, h))
            bgr = cv2.resize(bgr, (max(2, round(w * scale)), max(2, round(h * scale))), interpolation=cv2.INTER_AREA)
        inv = 1.0 / scale
        with self._lock:
            try:
                res, _ = self._ocr(bgr)
            except Exception:
                return []
        words: list[WordBox] = []
        for idx, item in enumerate(res or []):
            if not item or len(item) < 3:
                continue
            pts, txt, conf = item[0], str(item[1] or "").strip(), float(item[2] or 0.0)
            if not txt or conf < 0.45:
                continue
            xs = [p[0] for p in pts]
            ys = [p[1] for p in pts]
            x0, x1 = round(min(xs) * inv), round(max(xs) * inv)
            y0, y1 = round(min(ys) * inv), round(max(ys) * inv)
            bw, bh = max(1, x1 - x0), max(1, y1 - y0)
            # Split multi-word RapidOCR lines proportionally into word boxes so phrase/near matching works cleanly.
            parts = txt.split()
            if len(parts) <= 1:
                words.append(WordBox(txt, _norm_token(txt), x0, y0, bw, bh, conf * 100.0, (99, 0, idx)))
            else:
                total_ch = max(1, sum(len(p) for p in parts) + len(parts) - 1)
                cur_x = x0
                for p_i, part in enumerate(parts):
                    pw = max(2, round(bw * len(part) / total_ch))
                    words.append(WordBox(part, _norm_token(part), cur_x, y0, pw, bh, conf * 100.0, (99, 0, idx)))
                    cur_x += pw + max(1, round(bw / total_ch))
        return words


def _detect_icon_candidates(img: np.ndarray, icon_name: str) -> list[tuple[int, int, int, int, float]]:
    """Fast OpenCV geometric detector for unlabeled UI icons (close, menu, plus, search, back)."""
    if img is None or img.size == 0:
        return []
    name = icon_name.strip().lower()
    gray = cv2.cvtColor(img, cv2.COLOR_BGRA2GRAY) if (img.ndim == 3 and img.shape[2] == 4) else (
        cv2.cvtColor(img, cv2.COLOR_BGR2GRAY) if img.ndim == 3 else img
    )
    h, w = gray.shape[:2]
    edges = cv2.Canny(gray, 55, 150)
    dil = cv2.dilate(edges, np.ones((2, 2), np.uint8), iterations=1)
    cnts, _ = cv2.findContours(dil, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)

    out: list[tuple[int, int, int, int, float]] = []
    for c in cnts:
        bx, by, bw, bh = cv2.boundingRect(c)
        if not (10 <= bw <= 42 and 10 <= bh <= 42):
            continue
        ar = bw / float(bh)
        if not (0.65 <= ar <= 1.55):
            continue
        roi = dil[by : by + bh, bx : bx + bw]
        edge_density = float(np.count_nonzero(roi)) / max(1, bw * bh)
        if not (0.10 <= edge_density <= 0.72):
            continue

        # Geometric stroke descriptors inside the candidate icon box
        if name in ("close", "x", "dismiss", "cross"):
            # Two diagonals intersecting near center, prefer top-right region
            d_roi = cv2.dilate(roi, np.ones((3, 3), np.uint8), iterations=1)
            diag1 = np.mean([d_roi[min(bh - 1, int(i * bh / bw)), i] for i in range(bw)])
            diag2 = np.mean([d_roi[min(bh - 1, int((bw - 1 - i) * bh / bw)), i] for i in range(bw)])
            score = (diag1 + diag2) / 510.0
            if bx > w * 0.5 and by < h * 0.35:
                score += 0.20
            if score >= 0.55:
                out.append((bx, by, bw, bh, score))
        elif name in ("menu", "hamburger", "bars"):
            # Three distinct horizontal stroke rows
            row_sums = (roi > 0).mean(axis=1)
            peaks = int(np.sum((row_sums[1:-1] > 0.35) & (row_sums[1:-1] >= row_sums[:-2]) & (row_sums[1:-1] >= row_sums[2:])))
            if peaks >= 2 and by < h * 0.28:
                out.append((bx, by, bw, bh, 0.72 + 0.08 * min(peaks, 3)))
        elif name in ("plus", "add", "new"):
            mid_r = float((roi[bh // 2 - 1 : bh // 2 + 2, :] > 0).mean())
            mid_c = float((roi[:, bw // 2 - 1 : bw // 2 + 2] > 0).mean())
            corners = float((roi[:3, :3] > 0).mean() + (roi[-3:, -3:] > 0).mean())
            if mid_r > 0.42 and mid_c > 0.42 and corners < 0.25:
                out.append((bx, by, bw, bh, (mid_r + mid_c) * 0.5))
        elif name in ("search", "find", "magnifying glass"):
            # Circular loop in upper-left + handle towards bottom-right
            ul = roi[: int(bh * 0.72), : int(bw * 0.72)]
            br = roi[int(bh * 0.55) :, int(bw * 0.55) :]
            if float((ul > 0).mean()) > 0.14 and float((br > 0).mean()) > 0.10:
                out.append((bx, by, bw, bh, 0.75))
        elif name in ("back", "left", "previous", "arrow_left"):
            if bx < w * 0.35 and by < h * 0.28:
                left_d = float((roi[:, : bw // 2] > 0).mean())
                right_d = float((roi[:, bw // 2 :] > 0).mean())
                if left_d > right_d * 1.15:
                    out.append((bx, by, bw, bh, 0.72))

    out.sort(key=lambda item: -item[4])
    return out


class LocalGrounder:
    """Fast native-resolution text, ONNX OCR & UI icon grounder with frame-level caching."""

    def __init__(self) -> None:
        self._tess = _WarmTesseract()
        self._rapid = _WarmRapidOCR()
        self._cache_lock = threading.Lock()
        self._cache_key: tuple | None = None
        self._cache_lines: list[list[WordBox]] = []
        self._cache_has_contrast = False
        self._cache_has_rapid = False

    def warmup(self) -> bool:
        return self._tess.available or self._rapid.available

    @property
    def available(self) -> bool:
        return self._tess.available or self._rapid.available

    def close(self) -> None:
        self._tess.close()

    def _scan_contrast_buttons(self, gray: np.ndarray, inv_scale: float) -> list[WordBox]:
        """Detect opposite-polarity buttons/tabs (e.g. dark primary CTAs on light pages) in ~15 ms."""
        h, w = gray.shape[:2]
        if w < 80 or h < 40:
            return []
        mask = (gray < 95).astype(np.uint8) * 255
        kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (11, 7))
        closed = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel)
        cnts, _ = cv2.findContours(closed, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
        boxes: list[tuple[int, int, int, int]] = []
        for c in cnts:
            bx, by, bw, bh = cv2.boundingRect(c)
            if 36 <= bw <= int(w * 0.85) and 18 <= bh <= 84 and bw >= bh * 1.15:
                roi = gray[by : by + bh, bx : bx + bw]
                if float(np.percentile(roi, 20)) < 95 and float(np.percentile(roi, 95)) > 155:
                    boxes.append((bx, by, bw, bh))
        if not boxes:
            return []
        # Prefer content-area buttons before browser titlebar chrome (by > 70)
        boxes.sort(key=lambda b: (0 if b[1] > 70 else 1, b[1], b[0]))
        extra: list[WordBox] = []
        for bx, by, bw, bh in boxes[:6]:
            patch = 255 - gray[by : by + bh, bx : bx + bw]
            pad = 6
            padded = cv2.copyMakeBorder(patch, pad, pad, pad, pad, cv2.BORDER_CONSTANT, value=255)
            up = 2 if bh < 42 else 1
            if up > 1:
                padded = cv2.resize(padded, (padded.shape[1] * up, padded.shape[0] * up), interpolation=cv2.INTER_CUBIC)
            tsv = self._tess.scan_tsv(padded, psm=7)
            for wb in _parse_tsv(tsv, inv_scale / float(up)):
                gx = round(bx * inv_scale) + wb.x - round(pad * inv_scale)
                gy = round(by * inv_scale) + wb.y - round(pad * inv_scale)
                extra.append(WordBox(wb.text, wb.norm, max(0, gx), max(0, gy), wb.w, wb.h, wb.conf, wb.line_key))
        return extra

    def _scan_lines(
        self,
        img: np.ndarray,
        cache_key: tuple | None = None,
        psm: int = 11,
        max_dim: int = 1080,
        include_contrast: bool = False,
    ) -> list[list[WordBox]]:
        if cache_key is not None:
            with self._cache_lock:
                if self._cache_key == cache_key and (not include_contrast or getattr(self, "_cache_has_contrast", False)):
                    return self._cache_lines
        gray, inv_scale = _prepare_gray(img, max_dim=max_dim)
        if _is_noisy_image(gray):
            return []
        if include_contrast and cache_key is not None:
            with self._cache_lock:
                if self._cache_key == cache_key and not getattr(self, "_cache_has_contrast", False):
                    extra = self._scan_contrast_buttons(gray, inv_scale)
                    if extra:
                        all_w = [w for ln in self._cache_lines for w in ln] + extra
                        self._cache_lines = _group_lines(all_w)
                    self._cache_has_contrast = True
                    return self._cache_lines
        tsv = self._tess.scan_tsv(gray, psm=psm)
        words = _parse_tsv(tsv, inv_scale)
        if include_contrast and max_dim >= 700:
            words.extend(self._scan_contrast_buttons(gray, inv_scale))
        lines = _group_lines(words)
        if cache_key is not None:
            with self._cache_lock:
                self._cache_key = cache_key
                self._cache_lines = lines
                self._cache_has_contrast = bool(include_contrast)
                self._cache_has_rapid = False
        return lines

    def find_icon(self, img: np.ndarray, icon_name: str, occurrence: int = 1) -> MatchBox | None:
        """Locate an unlabeled UI icon (close, menu, plus, search, back) via OpenCV geometry."""
        cands = _detect_icon_candidates(img, icon_name)
        if not cands:
            return None
        idx = max(0, min(len(cands) - 1, int(occurrence) - 1))
        bx, by, bw, bh, score = cands[idx]
        return MatchBox(icon_name, bx, by, bw, bh, bx + bw // 2, by + bh // 2, score, "icon_geo")

    def find_target(
        self,
        img: np.ndarray,
        target: str,
        *,
        near: str = "",
        kind: str = "auto",
        occurrence: int = 1,
        cache_key: tuple | None = None,
        deadline: float = float("inf"),
    ) -> MatchBox | None:
        """Find `target` text or icon inside `img` and refine click point for checkbox/radio/input."""
        if img is None or img.size == 0:
            return None
        k_req = (kind or "auto").strip().lower()
        if k_req == "icon":
            return self.find_icon(img, target, occurrence=occurrence)
        if not self.available:
            return None
        ran_rapid = False
        if self._tess.available:
            lines = self._scan_lines(img, cache_key=cache_key, psm=11, include_contrast=False)
        elif cache_key is not None:
            with self._cache_lock:
                if self._cache_key == cache_key and self._cache_has_rapid:
                    lines = self._cache_lines
                    ran_rapid = True
                else:
                    lines = []
        else:
            lines = []
        cands = _match_phrases_in_lines(lines, target) if lines else []
        if not cands and time.monotonic() < deadline and self._tess.available:
            # Lazy scan of opposite-polarity dark/light CTA buttons (~15 ms, then cached!)
            lines = self._scan_lines(img, cache_key=cache_key, psm=11, include_contrast=True)
            cands = _match_phrases_in_lines(lines, target)
        if not cands and time.monotonic() < deadline and self._tess.available:
            # Fallback with PSM 6 (uniform block) for dense tables/cards where PSM 11 misses short words.
            lines6 = self._scan_lines(img, cache_key=None, psm=6, include_contrast=False)
            cands = _match_phrases_in_lines(lines6, target)
            if cands:
                lines = lines6
        if not cands and not ran_rapid and time.monotonic() < deadline and self._rapid.available:
            # Tier 2 ONNX RapidOCR fallback (catches faint gray placeholders & styled buttons!)
            rwords = self._rapid.scan_words(img)
            if rwords:
                rlines = _group_lines([w for ln in lines for w in ln] + rwords) if lines else _group_lines(rwords)
                cands = _match_phrases_in_lines(rlines, target)
                if cands:
                    lines = rlines
                    if cache_key is not None:
                        with self._cache_lock:
                            self._cache_key = cache_key
                            self._cache_lines = rlines
                            self._cache_has_rapid = True
        if not cands:
            return None

        chosen = None
        if near.strip():
            anchors = _match_phrases_in_lines(lines, near.strip())
            if anchors:
                # Pick highest-scoring anchor(s), then pick the target candidate closest on the same row.
                best_anc_score = max(a[5] for a in anchors)
                top_anchors = [a for a in anchors if a[5] >= best_anc_score - 0.12]
                scored_cands = []
                for c in cands:
                    ccx, ccy = c[0] + c[2] / 2.0, c[1] + c[3] / 2.0
                    min_d = min(
                        abs(ccy - (a[1] + a[3] / 2.0)) * 3.5 + abs(ccx - (a[0] + a[2] / 2.0))
                        for a in top_anchors
                    )
                    scored_cands.append((min_d, -c[5], c))
                scored_cands.sort(key=lambda item: (item[0], item[1]))
                chosen = scored_cands[0][2]

        if chosen is None:
            # Sort cleanly: prefer high score tier, then reading order (top-to-bottom, left-to-right).
            top_score = max(c[5] for c in cands)
            good = [c for c in cands if c[5] >= top_score - 0.12]
            good.sort(key=lambda c: (c[1] // 14, c[0]))
            idx = max(0, min(len(good) - 1, int(occurrence) - 1))
            chosen = good[idx]

        bx, by, bw, bh, matched_txt, score = chosen
        k = (kind or "auto").strip().lower()
        if k in ("checkbox", "radio", "toggle"):
            cx, cy, ref = _refine_checkbox_or_radio(img, bx, by, bw, bh)
        elif k in ("input", "field", "textbox", "search"):
            cx, cy, ref = _refine_input_field(img, bx, by, bw, bh)
        else:
            cx, cy, ref = bx + bw // 2, by + bh // 2, "text_center"
        return MatchBox(matched_txt, bx, by, bw, bh, cx, cy, score, ref)

    def read_crop_ocr(self, img: np.ndarray) -> tuple[str, float, float, float]:
        """Fast local OCR on a cropped region. Returns (text, min_conf, mean_conf, elapsed_ms)."""
        if not self.available or img is None or img.size == 0:
            return "", 0.0, 0.0, 0.0
        t0 = time.perf_counter()
        gray, inv_scale = _prepare_gray(img, max_dim=1600, min_upscale_h=160)
        if _is_noisy_image(gray):
            return "", 0.0, 0.0, (time.perf_counter() - t0) * 1000.0
        if self._tess.available:
            tsv = self._tess.scan_tsv(gray, psm=6)
            words = _parse_tsv(tsv, inv_scale)
        else:
            words = self._rapid.scan_words(img, max_dim=1600)
        ms = (time.perf_counter() - t0) * 1000.0
        if not words:
            return "", 0.0, 0.0, ms
        lines = _group_lines(words)
        text = "\n".join(" ".join(w.text for w in ln) for ln in lines).strip()
        confs = [w.conf for w in words]
        return text, min(confs), sum(confs) / len(confs), ms

    def nearby_labels(
        self,
        img: np.ndarray,
        local_xy: tuple[int, int],
        radius_x: int = 160,
        radius_y: int = 100,
        limit: int = 5,
    ) -> list[tuple[str, int, int]]:
        """Scan a tiny local patch around a missed click (~15 ms) and return nearby text labels."""
        if not self.available or img is None or img.size == 0:
            return []
        h, w = img.shape[:2]
        px, py = int(local_xy[0]), int(local_xy[1])
        x0 = max(0, px - radius_x)
        y0 = max(0, py - radius_y)
        x1 = min(w, px + radius_x)
        y1 = min(h, py + radius_y)
        if x1 - x0 < 20 or y1 - y0 < 16:
            return []
        patch = img[y0:y1, x0:x1]
        if self._tess.available:
            lines = self._scan_lines(patch, cache_key=None, psm=11, max_dim=640)
        else:
            gray, _ = _prepare_gray(patch, max_dim=640)
            if _is_noisy_image(gray):
                return []
            lines = _group_lines(self._rapid.scan_words(patch, max_dim=640))
        items: list[tuple[float, str, int, int]] = []
        for ln in lines:
            bx, by, bw, bh, txt = _span_box(ln)
            txt = txt.strip()
            if not txt or len(txt) < 2:
                continue
            gx = x0 + bx + bw // 2
            gy = y0 + by + bh // 2
            dist = ((gx - px) ** 2 + (gy - py) ** 2) ** 0.5
            items.append((dist, txt[:36], gx, gy))
        items.sort(key=lambda it: it[0])
        return [(txt, gx, gy) for _, txt, gx, gy in items[:limit]]

    def describe_point(
        self,
        img: np.ndarray,
        local_xy: tuple[int, int],
        cache_key: tuple | None = None,
    ) -> str:
        """Fast semantic label of what sits at/near `local_xy` (for History action memory)."""
        if not self.available or img is None or img.size == 0:
            return ""
        px, py = int(local_xy[0]), int(local_xy[1])
        # Instant <0.3 ms lookup if this frame was already indexed!
        if cache_key is not None:
            with self._cache_lock:
                if self._cache_key == cache_key and self._cache_lines:
                    best = None
                    for ln in self._cache_lines:
                        bx, by, bw, bh, txt = _span_box(ln)
                        if not txt.strip():
                            continue
                        dx = max(0, bx - px, px - (bx + bw))
                        dy = max(0, by - py, py - (by + bh))
                        dist = (dx * dx + (dy * 2.5) ** 2) ** 0.5
                        if dist <= 130 and (best is None or dist < best[0]):
                            best = (dist, txt.strip()[:40])
                    return best[1] if best else ""
        # Tiny local 220x80 patch scan (~10-14 ms)
        hits = self.nearby_labels(img, (px, py), radius_x=120, radius_y=42, limit=2)
        if not hits:
            return ""
        return " | ".join(h[0] for h in hits[:2])[:48]


class TargetReader:
    """One bounded OCR scan at a time, independent of the click approval reader."""

    def __init__(self) -> None:
        self._reader = LocalGrounder()
        self._lock = threading.Lock()
        self._busy = self._closed = False

    def find(self, img: np.ndarray, target: str, *, deadline: float, **kwargs) -> MatchBox | None:
        with self._lock:
            if self._closed or self._busy or time.monotonic() >= deadline:
                raise TimeoutError
            self._busy = True
        # The worker only sees a private image copy. Late results have no
        # callback into the task and can never dispatch input.
        result = Future()

        def scan() -> None:
            try:
                match = self._reader.find_target(img, target, deadline=deadline, **kwargs)
            except Exception as error:
                result.set_exception(error)
                return
            finally:
                with self._lock:
                    self._busy = False
                    if self._closed:
                        self._reader.close()
            result.set_result(match)

        threading.Thread(target=scan, name="target-ocr", daemon=True).start()
        return result.result(timeout=max(0, deadline - time.monotonic()))

    def close(self) -> None:
        with self._lock:
            self._closed = True
            if not self._busy:
                self._reader.close()
