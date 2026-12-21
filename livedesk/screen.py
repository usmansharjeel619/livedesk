"""Always-on high-FPS screen feed (X11 XShm zero-copy with mss fallback).

Grabs 2560x1600 frames in ~5 ms (~200 FPS capable) via MIT-SHM (XShmGetImage),
runs sub-millisecond change detection on a strided slice, and only downscales
when the screen actually changes so a model-ready frame is always waiting with
near-zero CPU overhead.
"""
from __future__ import annotations

import base64
import ctypes
import threading
import math
import time
from dataclasses import dataclass

import os
import cv2
import numpy as np

# Prevent non-headless opencv-python from hijacking PyQt5's xcb plugin path
if "cv2" in os.environ.get("QT_QPA_PLATFORM_PLUGIN_PATH", ""):
    os.environ.pop("QT_QPA_PLATFORM_PLUGIN_PATH", None)


# --------------------------------------------------------------------------
# X11 MIT-SHM (XShmGetImage) zero-copy capture
# --------------------------------------------------------------------------
class _XShmSegmentInfo(ctypes.Structure):
    _fields_ = [
        ("shmseg", ctypes.c_ulong),
        ("shmid", ctypes.c_int),
        ("shmaddr", ctypes.c_void_p),
        ("readOnly", ctypes.c_int),
    ]


class _XImage(ctypes.Structure):
    _fields_ = [
        ("width", ctypes.c_int),
        ("height", ctypes.c_int),
        ("xoffset", ctypes.c_int),
        ("format", ctypes.c_int),
        ("data", ctypes.c_void_p),
        ("byte_order", ctypes.c_int),
        ("bitmap_unit", ctypes.c_int),
        ("bitmap_bit_order", ctypes.c_int),
        ("bitmap_pad", ctypes.c_int),
        ("depth", ctypes.c_int),
        ("bytes_per_line", ctypes.c_int),
        ("bits_per_pixel", ctypes.c_int),
    ]


class _XShmGrabber:
    """Thread-local X11 XShm screen grabber (~4-5 ms for 2560x1600)."""

    def __init__(self, monitor_rect: tuple[int, int, int, int] | None = None):
        self.libc = ctypes.CDLL("libc.so.6")
        self.x11 = ctypes.CDLL("libX11.so.6")
        self.xext = ctypes.CDLL("libXext.so.6")

        self.x11.XOpenDisplay.restype = ctypes.c_void_p
        self.x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
        self.x11.XDefaultScreen.argtypes = [ctypes.c_void_p]
        self.x11.XDefaultRootWindow.restype = ctypes.c_ulong
        self.x11.XDefaultRootWindow.argtypes = [ctypes.c_void_p]
        self.x11.XDefaultVisual.restype = ctypes.c_void_p
        self.x11.XDefaultVisual.argtypes = [ctypes.c_void_p, ctypes.c_int]
        self.x11.XDefaultDepth.argtypes = [ctypes.c_void_p, ctypes.c_int]
        self.x11.XDisplayWidth.argtypes = [ctypes.c_void_p, ctypes.c_int]
        self.x11.XDisplayHeight.argtypes = [ctypes.c_void_p, ctypes.c_int]
        self.x11.XDestroyImage.argtypes = [ctypes.c_void_p]
        self.x11.XCloseDisplay.argtypes = [ctypes.c_void_p]

        self.xext.XShmQueryExtension.argtypes = [ctypes.c_void_p]
        self.xext.XShmCreateImage.restype = ctypes.POINTER(_XImage)
        self.xext.XShmCreateImage.argtypes = [
            ctypes.c_void_p, ctypes.c_void_p, ctypes.c_uint, ctypes.c_int,
            ctypes.c_void_p, ctypes.POINTER(_XShmSegmentInfo), ctypes.c_uint, ctypes.c_uint,
        ]
        self.xext.XShmAttach.argtypes = [ctypes.c_void_p, ctypes.POINTER(_XShmSegmentInfo)]
        self.xext.XShmDetach.argtypes = [ctypes.c_void_p, ctypes.POINTER(_XShmSegmentInfo)]
        self.xext.XShmGetImage.argtypes = [
            ctypes.c_void_p, ctypes.c_ulong, ctypes.POINTER(_XImage),
            ctypes.c_int, ctypes.c_int, ctypes.c_ulong,
        ]

        self.libc.shmget.argtypes = [ctypes.c_int, ctypes.c_size_t, ctypes.c_int]
        self.libc.shmget.restype = ctypes.c_int
        self.libc.shmat.argtypes = [ctypes.c_int, ctypes.c_void_p, ctypes.c_int]
        self.libc.shmat.restype = ctypes.c_void_p
        self.libc.shmdt.argtypes = [ctypes.c_void_p]
        self.libc.shmctl.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_void_p]

        self.dpy = self.x11.XOpenDisplay(None)
        if not self.dpy:
            raise RuntimeError("XOpenDisplay failed")
        if not self.xext.XShmQueryExtension(self.dpy):
            self.x11.XCloseDisplay(self.dpy)
            raise RuntimeError("XShm extension not available")

        scr = self.x11.XDefaultScreen(self.dpy)
        self.root = self.x11.XDefaultRootWindow(self.dpy)
        depth = self.x11.XDefaultDepth(self.dpy, scr)
        vis = self.x11.XDefaultVisual(self.dpy, scr)
        if monitor_rect:
            self.left, self.top, self.width, self.height = monitor_rect
        else:
            self.left, self.top = 0, 0
            self.width = self.x11.XDisplayWidth(self.dpy, scr)
            self.height = self.x11.XDisplayHeight(self.dpy, scr)

        self.shminfo = _XShmSegmentInfo()
        self.ximg = self.xext.XShmCreateImage(
            self.dpy, vis, depth, 2, None, ctypes.byref(self.shminfo), self.width, self.height
        )
        if not self.ximg:
            self.x11.XCloseDisplay(self.dpy)
            raise RuntimeError("XShmCreateImage failed")
        bpp = self.ximg.contents.bits_per_pixel
        if bpp != 32:
            self.x11.XDestroyImage(self.ximg)
            self.x11.XCloseDisplay(self.dpy)
            raise RuntimeError(f"Unsupported X11 bits_per_pixel={bpp}")

        nbytes = self.ximg.contents.bytes_per_line * self.ximg.contents.height
        shmid = self.libc.shmget(0, nbytes, 0o1000 | 0o600)
        if shmid < 0:
            self.x11.XDestroyImage(self.ximg)
            self.x11.XCloseDisplay(self.dpy)
            raise RuntimeError("shmget failed")
        shmaddr = self.libc.shmat(shmid, None, 0)
        if shmaddr in (None, ctypes.c_void_p(-1).value):
            self.libc.shmctl(shmid, 0, None)
            self.x11.XDestroyImage(self.ximg)
            self.x11.XCloseDisplay(self.dpy)
            raise RuntimeError("shmat failed")

        self.shminfo.shmid = shmid
        self.shminfo.shmaddr = shmaddr
        self.shminfo.readOnly = 0
        self.ximg.contents.data = shmaddr
        ok = self.xext.XShmAttach(self.dpy, ctypes.byref(self.shminfo))
        # Mark segment for auto-removal as soon as last process detaches (even on crash).
        self.libc.shmctl(shmid, 0, None)
        if not ok:
            self.libc.shmdt(shmaddr)
            self.ximg.contents.data = None
            self.x11.XDestroyImage(self.ximg)
            self.x11.XCloseDisplay(self.dpy)
            raise RuntimeError("XShmAttach failed")

        self._shmaddr = shmaddr
        stride_px = self.ximg.contents.bytes_per_line // 4
        buf = (ctypes.c_uint8 * nbytes).from_address(shmaddr)
        self.bgra = np.frombuffer(buf, dtype=np.uint8).reshape((self.height, stride_px, 4))

    def grab(self) -> np.ndarray:
        """Refresh the shared memory buffer in-place and return a BGRA view (H, W, 4)."""
        self.xext.XShmGetImage(self.dpy, self.root, self.ximg, self.left, self.top, 0xFFFFFFFF)
        return self.bgra[:, :self.width, :]

    def close(self) -> None:
        if getattr(self, "dpy", None):
            try:
                self.xext.XShmDetach(self.dpy, ctypes.byref(self.shminfo))
            except Exception:
                pass
            if getattr(self, "ximg", None):
                self.ximg.contents.data = None
                self.x11.XDestroyImage(self.ximg)
                self.ximg = None
            if getattr(self, "_shmaddr", None):
                self.libc.shmdt(self._shmaddr)
                self._shmaddr = None
            self.x11.XCloseDisplay(self.dpy)
            self.dpy = None


# --------------------------------------------------------------------------
# Frame + ScreenFeed
# --------------------------------------------------------------------------
@dataclass
class Frame:
    seq: int
    t: float                  # time.perf_counter() when captured
    small_bgra: np.ndarray    # model-resolution BGRA (fast direct cv2.imencode target)
    grab_ms: float
    raw: np.ndarray | None = None  # optional full-res BGR (populated lazily or when requested)

    @property
    def small(self) -> np.ndarray:
        """Model-resolution BGR view (compatible with cv2 & legacy code)."""
        return self.small_bgra[:, :, :3]


class ScreenFeed:
    def __init__(self, model_width: int = 1024, fps: float = 25.0, monitor: int = 1,
                 keep_raw: bool = False, start_active: bool = True, idle_fps: float = 2.0):
        self.model_width = model_width
        self.fps = fps
        self.idle_fps = max(0.5, float(idle_fps))
        self.monitor_index = monitor
        self.keep_raw = keep_raw
        self._lock = threading.Lock()
        self._frame: Frame | None = None
        self._last_change_t = 0.0
        self._last_detail_t = 0.0
        self._stop = threading.Event()
        self._active = threading.Event()
        if start_active:
            self._active.set()
        self._wake = threading.Event()
        self._boost = threading.Event()   # burst to ~33 FPS while settling
        self._ready = threading.Event()
        self._thread = threading.Thread(target=self._run, name="screen-feed", daemon=True)
        self.screen_x: int = 0
        self.screen_y: int = 0
        self.screen_w = self.screen_h = 0
        self.model_h = 0
        self.scale = 1.0  # screen pixels per model pixel
        self.backend = "unknown"
        self._latest_bgra_ref: np.ndarray | None = None
        self._shm_lock = threading.Lock()
        self._published = threading.Condition(self._lock)
        self.animated_fraction = 0.0

    def set_active(self, active: bool) -> None:
        """Switch between high-FPS active capture (tasks) and low-CPU idle capture (~2 FPS)."""
        if active:
            self._active.set()
            self._wake.set()
        else:
            self._active.clear()

    def grab_now(self, timeout: float = 0.25, *, require_fresh: bool = False) -> Frame:
        """Wait for a capture started after this request, even during an in-flight grab."""
        start = time.perf_counter()
        with self._published:
            prev_seq = self._frame.seq if self._frame is not None else -1
            self._wake.set()
            fresh = self._published.wait_for(
                lambda: self._frame is not None and self._frame.seq > prev_seq and self._frame.t >= start,
                timeout,
            )
            if self._frame is None or (require_fresh and not fresh):
                raise TimeoutError("No fresh screen frame available")
            return self._frame

    # ---- lifecycle -------------------------------------------------------
    def start(self) -> "ScreenFeed":
        if not self._thread.is_alive():
            self._stop.clear()
            self._ready.clear()
            self._thread.start()
        if not self._ready.wait(5):
            raise RuntimeError("screen capture did not start")
        return self

    def stop(self) -> None:
        self._stop.set()
        self._wake.set()
        if self._thread.is_alive():
            self._thread.join(timeout=2)

    def close(self) -> None:
        self.stop()

    def monitor_rect(self) -> tuple[int, int, int, int]:
        return (self.screen_x, self.screen_y, self.screen_w, self.screen_h)

    def _init_grabber(self):
        import sys
        # On Windows, enable DPI awareness and use mss directly (fast DXGI/GDI capture)
        if sys.platform == "win32":
            from .platform_win import enable_windows_dpi_awareness
            enable_windows_dpi_awareness()
            import mss
            sct = mss.MSS()
            mon = sct.monitors[self.monitor_index]
            self.backend = "mss-win32"
            return (sct, mon)

        # Resolve monitor rectangle via mss if multi-monitor, else full root display.
        mon_rect = None
        try:
            import mss
            with mss.MSS() as sct:
                if self.monitor_index < len(sct.monitors):
                    m = sct.monitors[self.monitor_index]
                    mon_rect = (m["left"], m["top"], m["width"], m["height"])
        except Exception:
            mon_rect = None
        try:
            g = _XShmGrabber(mon_rect)
            self.backend = "xshm"
            return g
        except Exception:
            import mss
            sct = mss.MSS()
            mon = sct.monitors[self.monitor_index]
            self.backend = "mss"
            return (sct, mon)

    def _run(self) -> None:
        grabber = self._init_grabber()
        try:
            if self.backend == "xshm":
                self.screen_x = int(getattr(grabber, "left", 0))
                self.screen_y = int(getattr(grabber, "top", 0))
                self.screen_w, self.screen_h = int(grabber.width), int(grabber.height)
            else:
                sct, mon = grabber
                self.screen_x = int(mon.get("left", 0))
                self.screen_y = int(mon.get("top", 0))
                self.screen_w, self.screen_h = int(mon["width"]), int(mon["height"])

            self.scale = self.screen_w / self.model_width
            self.model_h = round(self.screen_h / self.scale)
            period = 1.0 / self.fps
            prev_tiny: np.ndarray | None = None
            last_small: np.ndarray | None = None
            seq = 0
            # Per-block "is this constantly moving?" heat (video, animated ads, spinners). Blocks that keep
            # changing on most frames for over a second are ignored for change detection; otherwise a playing
            # video keeps every settle wait running to its timeout.
            heat: np.ndarray | None = None
            prev_t = time.perf_counter()

            while not self._stop.is_set():
                self._wake.clear()
                t0 = time.perf_counter()
                with self._shm_lock:
                    if self.backend == "xshm":
                        bgra = grabber.grab()
                    else:
                        bgra = np.asarray(sct.grab(mon))
                    self._latest_bgra_ref = bgra
                    # Separate frame freshness from motion that should delay settling.
                    # A red badge, a video or the UI behind our HUD can still be relevant.
                    # Ignore the top-center Live Orb strip only for settle timing.
                    tiny = bgra[::8, ::8].copy()
                    if prev_tiny is None:
                        visual_changed = True
                        major_changed = detail_changed = True
                        prev_tiny = tiny
                    else:
                        delta = cv2.absdiff(tiny, prev_tiny)
                        b, g, r, _ = cv2.split(delta)
                        diff = cv2.max(cv2.max(b, g), r)
                        visual_changed = int(diff.max()) > 10
                        prev_tiny = tiny
                        th, tw = diff.shape
                        cx8 = tw // 2
                        diff[: min(th, 22), max(0, cx8 - 18) : min(tw, cx8 + 18)] = 0
                        dt_h = max(0.0, t0 - prev_t)
                        k = math.exp(-dt_h / 1.0)
                        # 8x8-cell blocks (64x64 screen px). A playing video changes its blocks on most frames.
                        bh, bw = th // 8, tw // 8
                        blk = diff[: bh * 8, : bw * 8].reshape(bh, 8, bw, 8).max(axis=(1, 3))
                        if heat is None or heat.shape != blk.shape:
                            heat = np.zeros(blk.shape, np.float32)
                        heat *= k
                        # A single change after a long idle interval is not an animation.
                        heat += (blk > 15).astype(np.float32) * min(0.25, 1.0 - k)
                        anim = np.zeros(diff.shape, bool)
                        hot = cv2.dilate((heat > 0.4).astype(np.uint8), np.ones((3, 3), np.uint8)) > 0
                        anim[: bh * 8, : bw * 8] = np.repeat(np.repeat(hot, 8, axis=0), 8, axis=1)
                        if anim.any():
                            diff[anim] = 0
                        self.animated_fraction = float(anim.mean())
                        major_changed = visual_changed and np.count_nonzero(diff > 15) >= 14
                        # At stride 8 a changed 14px checkbox may hit just one sample.
                        # Count that as evidence without extending page-load waits for blinking carets.
                        detail_changed = major_changed or int(diff.max()) >= 64

                    if visual_changed or last_small is None:
                        small_bgra = cv2.resize(
                            bgra, (self.model_width, self.model_h),
                            interpolation=cv2.INTER_LINEAR,
                        )
                        raw_copy = bgra[:, :, :3].copy() if self.keep_raw else None
                        last_small = small_bgra
                    else:
                        small_bgra = last_small
                        raw_copy = None

                prev_t = t0
                t1 = time.perf_counter()
                seq += 1
                with self._published:
                    if raw_copy is None and self._frame is not None and self.keep_raw:
                        raw_copy = self._frame.raw
                    self._frame = Frame(seq, t0, small_bgra, (t1 - t0) * 1000, raw_copy)
                    if major_changed:
                        self._last_change_t = t0
                    if detail_changed:
                        self._last_detail_t = t0
                    self._published.notify_all()
                self._ready.set()

                dt = time.perf_counter() - t0
                if self._boost.is_set():
                    target_period = 0.032
                elif self._active.is_set():
                    target_period = period
                else:
                    target_period = 1.0 / self.idle_fps
                wait_s = target_period - dt
                if wait_s > 0:
                    self._wake.wait(wait_s)
        finally:
            with self._shm_lock:
                self._latest_bgra_ref = None
            if self.backend == "xshm":
                grabber.close()
            else:
                grabber[0].close()

    # ---- access ----------------------------------------------------------
    def latest(self) -> Frame:
        with self._lock:
            assert self._frame is not None
            return self._frame

    def last_change(self) -> float:
        with self._lock:
            return self._last_change_t

    def crop_full_res_live(self, box: tuple[int, int, int, int], max_side: int = 1024) -> np.ndarray:
        """Crop a model-space box directly from the latest full-res buffer (0.2 ms)."""
        x0, y0, x1, y1 = (round(v * self.scale) for v in box)
        with self._shm_lock:
            if self._latest_bgra_ref is not None:
                crop = self._latest_bgra_ref[y0:y1, x0:x1, :3].copy()
            else:
                f = self.latest()
                return crop_full_res(f, box, self.scale, max_side)
        h, w = crop.shape[:2]
        m = max(h, w)
        if m > max_side:
            s = max_side / m
            crop = cv2.resize(crop, (max(1, round(w * s)), max(1, round(h * s))),
                              interpolation=cv2.INTER_AREA)
        return crop

    def wait_settled(self, since: float, quiet_ms: float = 110.0, no_change_ms: float = 260.0,
                     timeout_s: float = 1.5) -> float:
        ms, _ = self.wait_settled_ex(since, quiet_ms=quiet_ms, no_change_ms=no_change_ms, timeout_s=timeout_s)
        return ms

    def wait_settled_ex(self, since: float, quiet_ms: float = 65.0, no_change_ms: float = 220.0,
                        timeout_s: float = 1.5) -> tuple[float, bool]:
        """Wait until the screen changed after `since` and stayed quiet for `quiet_ms`.

        Returns (waited_ms, screen_changed).
        """
        t_start = time.perf_counter()
        self._boost.set()
        self._wake.set()
        try:
            # Input may itself take longer than the quiet interval (e.g. filling
            # a field). Count early changes, but always see the final keystroke.
            with self._published:
                while True:
                    now = time.perf_counter()
                    major = self._last_change_t > since
                    detail = self._last_detail_t > since
                    fresh = self._frame is not None and self._frame.t >= t_start
                    if major:
                        deadline = max(t_start, self._last_change_t) + quiet_ms / 1000
                    elif detail:
                        # Small UI toggles (checkboxes/radios/focus) painted; wait enough for compositor
                        # (~50 ms) without sitting out the full no_change_ms navigation wait!
                        deadline = max(t_start, self._last_detail_t) + min(quiet_ms, 55.0) / 1000
                    else:
                        deadline = t_start + no_change_ms / 1000
                    limit = t_start + timeout_s
                    if now >= limit or (fresh and now >= deadline):
                        break
                    self._published.wait((min(deadline, limit) if fresh else limit) - now)
                changed = (self._last_change_t > since) or (self._last_detail_t > since)
        finally:
            self._boost.clear()
        return (time.perf_counter() - t_start) * 1000, changed

    def wait_adaptive(self, since: float, action_kind: str = "click") -> tuple[float, bool]:
        """Action-aware ultra-fast settle: ~25-45 ms for clicks/typing, zero double-wait on OS calls."""
        if action_kind in ("open_app", "open_url"):
            # Ensure initial web/app paint actually commits before capturing step 1!
            t0 = time.perf_counter()
            waited, _ = self.wait_settled_ex(t0, quiet_ms=90.0, no_change_ms=260.0 if action_kind == "open_url" else 130.0,
                                             timeout_s=1.2 if action_kind == "open_url" else 0.7)
            return waited, True
        if action_kind in ("focus_window", "tile_window", "annotate", "draw_screen"):
            time.sleep(0.015)
            return 15.0, True
        if action_kind == "browser_click":
            # Fast enough for in-page UI controls, patient enough for link navigations & 60Hz compositor paint.
            return self.wait_settled_ex(since, quiet_ms=80.0, no_change_ms=260.0, timeout_s=1.25)
        if action_kind == "browser_batch":
            # Multi-action browser batch: wait >=75 ms after final input so Chrome paints all DOM updates!
            return self.wait_settled_ex(since, quiet_ms=80.0, no_change_ms=160.0, timeout_s=1.1)
        if action_kind in ("type", "key", "paste", "scroll"):
            return self.wait_settled_ex(since, quiet_ms=50.0, no_change_ms=110.0, timeout_s=0.55)
        if action_kind == "navigate":
            return self.wait_settled_ex(since, quiet_ms=90.0, no_change_ms=300.0, timeout_s=1.35)
        return self.wait_settled_ex(since, quiet_ms=28.0, no_change_ms=105.0, timeout_s=0.7)

    def crop_native_rect(self, rect: tuple[int, int, int, int]) -> tuple[np.ndarray, int]:
        """Grab a native 1:1 pixel copy of virtual-desktop rect (x, y, w, h) + frame seq for local grounding."""
        rx, ry, rw, rh = rect
        lx, ly = rx - self.screen_x, ry - self.screen_y
        x0 = max(0, min(self.screen_w - 1, lx))
        y0 = max(0, min(self.screen_h - 1, ly))
        x1 = max(x0 + 1, min(self.screen_w, lx + rw))
        y1 = max(y0 + 1, min(self.screen_h, ly + rh))
        with self._shm_lock:
            seq = self._frame.seq if self._frame is not None else 0
            if self._latest_bgra_ref is not None:
                return self._latest_bgra_ref[y0:y1, x0:x1].copy(), seq
        patch, _ = self.crop_screen_rect(rect, max_width=max(rw, rh, 1440))
        return patch, (self._frame.seq if self._frame is not None else 0)

    def crop_screen_rect(self, rect: tuple[int, int, int, int], max_width: int = 800) -> tuple[np.ndarray, float]:
        """Grab a virtual-desktop rectangle (x, y, w, h) directly from the live capture buffer.

        Returns (bgra_resized, crop_scale) where crop_scale = rect_w / resized_w.
        """
        rx, ry, rw, rh = rect
        lx, ly = rx - self.screen_x, ry - self.screen_y
        x0 = max(0, min(self.screen_w - 1, lx))
        y0 = max(0, min(self.screen_h - 1, ly))
        x1 = max(x0 + 1, min(self.screen_w, lx + rw))
        y1 = max(y0 + 1, min(self.screen_h, ly + rh))
        with self._shm_lock:
            if self._latest_bgra_ref is not None:
                # Resize directly from the protected XShm view. Only the result
                # may escape this lock, never the mutable capture buffer.
                patch = self._latest_bgra_ref[y0:y1, x0:x1]
                ph, pw = patch.shape[:2]
                m = max(pw, ph)
                if m <= max_width:
                    return patch.copy(), 1.0
                nw = max(1, round(pw * max_width / m))
                nh = max(1, round(ph * max_width / m))
                return cv2.resize(patch, (nw, nh), interpolation=cv2.INTER_LINEAR), pw / nw
            else:
                f = self.latest()
                sx0, sy0 = round(x0 / self.scale), round(y0 / self.scale)
                sx1, sy1 = round(x1 / self.scale), round(y1 / self.scale)
                patch = f.small_bgra[sy0:sy1, sx0:sx1].copy()
                return patch, (x1 - x0) / max(1, patch.shape[1])

    # ---- model-space helpers --------------------------------------------
    def to_screen(self, x: float, y: float) -> tuple[int, int]:
        return self.screen_x + round(x * self.scale), self.screen_y + round(y * self.scale)

    def from_screen(self, sx: float, sy: float) -> tuple[int, int]:
        return round((sx - self.screen_x) / self.scale), round((sy - self.screen_y) / self.scale)


class _ActiveWinQuery:
    """Persistent X11 connection for sub-millisecond active-window geometry lookups (~0.2 ms)."""

    def __init__(self):
        self.x11 = ctypes.CDLL("libX11.so.6")
        self.x11.XOpenDisplay.restype = ctypes.c_void_p
        self.x11.XOpenDisplay.argtypes = [ctypes.c_char_p]
        self.x11.XDefaultRootWindow.restype = ctypes.c_ulong
        self.x11.XDefaultRootWindow.argtypes = [ctypes.c_void_p]
        self.x11.XInternAtom.restype = ctypes.c_ulong
        self.x11.XInternAtom.argtypes = [ctypes.c_void_p, ctypes.c_char_p, ctypes.c_int]
        self.x11.XGetWindowProperty.restype = ctypes.c_int
        self.x11.XGetWindowProperty.argtypes = [
            ctypes.c_void_p, ctypes.c_ulong, ctypes.c_ulong,
            ctypes.c_long, ctypes.c_long, ctypes.c_int, ctypes.c_ulong,
            ctypes.POINTER(ctypes.c_ulong), ctypes.POINTER(ctypes.c_int),
            ctypes.POINTER(ctypes.c_ulong), ctypes.POINTER(ctypes.c_ulong),
            ctypes.POINTER(ctypes.c_void_p),
        ]
        self.x11.XGetGeometry.restype = ctypes.c_int
        self.x11.XGetGeometry.argtypes = [
            ctypes.c_void_p, ctypes.c_ulong,
            ctypes.POINTER(ctypes.c_ulong), ctypes.POINTER(ctypes.c_int), ctypes.POINTER(ctypes.c_int),
            ctypes.POINTER(ctypes.c_uint), ctypes.POINTER(ctypes.c_uint),
            ctypes.POINTER(ctypes.c_uint), ctypes.POINTER(ctypes.c_uint),
        ]
        self.x11.XTranslateCoordinates.restype = ctypes.c_int
        self.x11.XTranslateCoordinates.argtypes = [
            ctypes.c_void_p, ctypes.c_ulong, ctypes.c_ulong,
            ctypes.c_int, ctypes.c_int,
            ctypes.POINTER(ctypes.c_int), ctypes.POINTER(ctypes.c_int),
            ctypes.POINTER(ctypes.c_ulong),
        ]
        self.x11.XFree.argtypes = [ctypes.c_void_p]
        self.dpy = self.x11.XOpenDisplay(None)
        if not self.dpy:
            raise RuntimeError("XOpenDisplay failed")
        self.root = self.x11.XDefaultRootWindow(self.dpy)
        self.atom_active = self.x11.XInternAtom(self.dpy, b"_NET_ACTIVE_WINDOW", 0)
        self.atom_wm_name = self.x11.XInternAtom(self.dpy, b"_NET_WM_NAME", 0)
        self.atom_legacy_name = self.x11.XInternAtom(self.dpy, b"WM_NAME", 0)
        self._lock = threading.Lock()

    def query(self) -> tuple[str, tuple[int, int, int, int] | None]:
        with self._lock:
            atype = ctypes.c_ulong()
            afmt = ctypes.c_int()
            nitems = ctypes.c_ulong()
            after = ctypes.c_ulong()
            prop = ctypes.c_void_p()
            if self.x11.XGetWindowProperty(
                self.dpy, self.root, self.atom_active, 0, 1, 0, 0,
                ctypes.byref(atype), ctypes.byref(afmt), ctypes.byref(nitems),
                ctypes.byref(after), ctypes.byref(prop),
            ) != 0 or not prop.value or nitems.value == 0:
                return "", None
            wid = ctypes.c_ulong.from_address(prop.value).value
            self.x11.XFree(prop)
            if not wid:
                return "", None

            # Title
            title = ""
            for atom in (self.atom_wm_name, self.atom_legacy_name):
                p2 = ctypes.c_void_p()
                if self.x11.XGetWindowProperty(
                    self.dpy, wid, atom, 0, 64, 0, 0,
                    ctypes.byref(atype), ctypes.byref(afmt), ctypes.byref(nitems),
                    ctypes.byref(after), ctypes.byref(p2),
                ) == 0 and p2.value and nitems.value > 0:
                    title = ctypes.string_at(p2.value, nitems.value).decode("utf-8", "ignore")
                    self.x11.XFree(p2)
                    if title:
                        break

            # Exact root-relative geometry via XGetGeometry + XTranslateCoordinates
            r_ret, child = ctypes.c_ulong(), ctypes.c_ulong()
            gx, gy = ctypes.c_int(), ctypes.c_int()
            gw, gh, bw, dep = ctypes.c_uint(), ctypes.c_uint(), ctypes.c_uint(), ctypes.c_uint()
            rx, ry = ctypes.c_int(), ctypes.c_int()
            if not self.x11.XGetGeometry(
                self.dpy, wid, ctypes.byref(r_ret), ctypes.byref(gx), ctypes.byref(gy),
                ctypes.byref(gw), ctypes.byref(gh), ctypes.byref(bw), ctypes.byref(dep),
            ):
                return title, None
            if not self.x11.XTranslateCoordinates(
                self.dpy, wid, self.root, 0, 0, ctypes.byref(rx), ctypes.byref(ry), ctypes.byref(child),
            ):
                return title, None
            if gw.value > 100 and gh.value > 80:
                return title, (rx.value, ry.value, gw.value, gh.value)
            return title, None


_ACTIVE_WIN_QUERY: _ActiveWinQuery | None = None


def active_window_rect() -> tuple[str, tuple[int, int, int, int] | None]:
    """Exact active window title and absolute screen rect (x, y, w, h) — Linux X11 or Windows Win32."""
    import sys
    if sys.platform == "win32":
        try:
            from .platform_win import WinDesktopWM
            w = WinDesktopWM().active_window()
            return (w.title, w.rect) if w else ("", None)
        except Exception:
            return "", None
    global _ACTIVE_WIN_QUERY
    try:
        if _ACTIVE_WIN_QUERY is None:
            _ACTIVE_WIN_QUERY = _ActiveWinQuery()
        return _ACTIVE_WIN_QUERY.query()
    except Exception:
        return "", None


def list_monitors() -> list[tuple[int, str]]:
    """Return available displays as [(monitor_index_1based, label), ...]."""
    try:
        import mss
        with mss.MSS() as sct:
            mons = sct.monitors[1:]
            if mons:
                out = []
                for idx, m in enumerate(mons, start=1):
                    name = m.get("output") or f"Display {idx}"
                    prim = " · Primary" if m.get("is_primary") or idx == 1 else ""
                    out.append((idx, f"#{idx} {name} ({m['width']}×{m['height']}{prim})"))
                return out
    except Exception:
        pass
    return [(1, "#1 Primary Display")]


# ---- encoding / diff -----------------------------------------------------
def draw_click_marker(img: np.ndarray, xy: tuple[int, int]) -> np.ndarray:
    """Draw a crisp red crosshair on a copy of `img` where the last click missed."""
    out = img.copy()
    x, y = int(xy[0]), int(xy[1])
    h, w = out.shape[:2]
    if 0 <= x < w and 0 <= y < h:
        color = (40, 40, 255, 255) if out.shape[2] == 4 else (40, 40, 255)
        cv2.circle(out, (x, y), 10, color, 2)
        cv2.line(out, (max(0, x - 14), y), (min(w - 1, x + 14), y), color, 2)
        cv2.line(out, (x, max(0, y - 14)), (x, min(h - 1, y + 14)), color, 2)
    return out


def encode_jpeg(img: np.ndarray, quality: int = 65) -> bytes:
    """Fast JPEG encode (accepts both BGR and contiguous BGRA directly)."""
    ok, buf = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, quality])
    if not ok:
        raise RuntimeError("jpeg encode failed")
    return buf.tobytes()


def data_url(jpeg: bytes) -> str:
    return "data:image/jpeg;base64," + base64.b64encode(jpeg).decode()


@dataclass
class Delta:
    kind: str                 # "none" | "region" | "keyframe"
    box: tuple[int, int, int, int] | None = None   # model-space x0,y0,x1,y1
    changed_frac: float = 0.0


def compute_delta(prev_small: np.ndarray, cur_small: np.ndarray, pad: int = 16,
                  keyframe_frac: float = 0.30) -> Delta:
    """Bounding box of what changed between the frame the model last saw and now."""
    a = prev_small[:, :, 1]
    b = cur_small[:, :, 1]
    mask = cv2.absdiff(a, b) > 12
    if not mask.any():
        return Delta("none")
    mask = cv2.dilate(mask.astype(np.uint8), np.ones((9, 9), np.uint8))
    ys, xs = np.nonzero(mask)
    h, w = mask.shape
    x0, x1 = max(0, int(xs.min()) - pad), min(w, int(xs.max()) + 1 + pad)
    y0, y1 = max(0, int(ys.min()) - pad), min(h, int(ys.max()) + 1 + pad)
    frac = (x1 - x0) * (y1 - y0) / (w * h)
    if frac >= keyframe_frac:
        return Delta("keyframe", (0, 0, w, h), frac)
    return Delta("region", (x0, y0, x1, y1), frac)


def crop_full_res(frame: Frame, box: tuple[int, int, int, int], scale: float,
                  max_side: int = 1024) -> np.ndarray:
    """Crop the model-space box out of the full-resolution frame (or small frame if raw omitted)."""
    if frame.raw is not None:
        x0, y0, x1, y1 = (round(v * scale) for v in box)
        crop = frame.raw[y0:y1, x0:x1]
    else:
        x0, y0, x1, y1 = (int(v) for v in box)
        crop = frame.small[y0:y1, x0:x1]
    h, w = crop.shape[:2]
    m = max(h, w)
    if m > max_side:
        f = max_side / m
        crop = cv2.resize(crop, (max(1, round(w * f)), max(1, round(h * f))),
                          interpolation=cv2.INTER_AREA)
    return crop
