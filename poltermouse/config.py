"""Persistent cross-platform configuration for Poltermouse (~/.poltermouse/config.json)."""
from __future__ import annotations

import base64
import ctypes
import json
import os
import shutil
import sys
import tempfile
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .safety_policy import contains_secret_or_sensitive_input

CONFIG_DIR = Path.home() / ".poltermouse"
CONFIG_PATH = CONFIG_DIR / "config.json"
_OLD_DIR_NAME = ".livedesk"  # data folder used under the product's earlier name
_MIGRATED_MARKER = "migrated-from-livedesk"

_SECRET_FIELDS = ("openai_api_key", "gemini_api_key", "deepseek_api_key")
_DPAPI_PREFIX = "dpapi:"
_CRYPTPROTECT_UI_FORBIDDEN = 0x1

if sys.platform == "win32":
    from ctypes import wintypes

    class _DATA_BLOB(ctypes.Structure):
        _fields_ = [
            ("cbData", wintypes.DWORD),
            ("pbData", ctypes.POINTER(ctypes.c_byte)),
        ]

    _crypt32 = ctypes.windll.crypt32
    _kernel32 = ctypes.windll.kernel32
    _crypt32.CryptProtectData.argtypes = [
        ctypes.POINTER(_DATA_BLOB),
        wintypes.LPCWSTR,
        ctypes.POINTER(_DATA_BLOB),
        ctypes.c_void_p,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(_DATA_BLOB),
    ]
    _crypt32.CryptProtectData.restype = wintypes.BOOL
    _crypt32.CryptUnprotectData.argtypes = [
        ctypes.POINTER(_DATA_BLOB),
        ctypes.POINTER(wintypes.LPWSTR),
        ctypes.POINTER(_DATA_BLOB),
        ctypes.c_void_p,
        ctypes.c_void_p,
        wintypes.DWORD,
        ctypes.POINTER(_DATA_BLOB),
    ]
    _crypt32.CryptUnprotectData.restype = wintypes.BOOL
    _kernel32.LocalFree.argtypes = [ctypes.c_void_p]
    _kernel32.LocalFree.restype = ctypes.c_void_p


def _protect_secret(value: str) -> str:
    """Encrypt secret with Windows DPAPI on win32; no-op elsewhere or if already protected."""
    s = str(value or "")
    if not s or s.startswith(_DPAPI_PREFIX) or sys.platform != "win32":
        return s
    try:
        raw = s.encode("utf-8")
        buf = ctypes.create_string_buffer(raw, len(raw))
        in_blob = _DATA_BLOB(len(raw), ctypes.cast(buf, ctypes.POINTER(ctypes.c_byte)))
        out_blob = _DATA_BLOB()
        ok = _crypt32.CryptProtectData(
            ctypes.byref(in_blob),
            "PoltermouseSecret",
            None,
            None,
            None,
            _CRYPTPROTECT_UI_FORBIDDEN,
            ctypes.byref(out_blob),
        )
        if not ok:
            return s
        try:
            enc = ctypes.string_at(out_blob.pbData, out_blob.cbData)
            return _DPAPI_PREFIX + base64.b64encode(enc).decode("ascii")
        finally:
            if out_blob.pbData:
                _kernel32.LocalFree(ctypes.cast(out_blob.pbData, ctypes.c_void_p))
    except Exception:
        return s


def _unprotect_secret(value: str) -> str:
    """Decrypt a DPAPI-protected secret on win32; legacy plaintext values pass through unchanged."""
    s = str(value or "")
    if not s or not s.startswith(_DPAPI_PREFIX):
        return s
    if sys.platform != "win32":
        return ""
    try:
        enc = base64.b64decode(s[len(_DPAPI_PREFIX) :].encode("ascii"))
        buf = ctypes.create_string_buffer(enc, len(enc))
        in_blob = _DATA_BLOB(len(enc), ctypes.cast(buf, ctypes.POINTER(ctypes.c_byte)))
        out_blob = _DATA_BLOB()
        ok = _crypt32.CryptUnprotectData(
            ctypes.byref(in_blob),
            None,
            None,
            None,
            None,
            _CRYPTPROTECT_UI_FORBIDDEN,
            ctypes.byref(out_blob),
        )
        if not ok:
            return ""
        try:
            raw = ctypes.string_at(out_blob.pbData, out_blob.cbData)
            return raw.decode("utf-8")
        finally:
            if out_blob.pbData:
                _kernel32.LocalFree(ctypes.cast(out_blob.pbData, ctypes.c_void_p))
    except Exception:
        return ""

def migrate_user_data(home: Path | None = None) -> bool:
    """One-time copy of settings, keys and macros from the earlier data folder.

    Runs when the new folder is missing, or holds only log files (importing the voice module
    creates one). Existing files are never overwritten and the old folder is left untouched.
    Call it from a program entry point, never at import, so tests do not reach the real home.
    """
    home = Path.home() if home is None else Path(home)
    old, new = home / _OLD_DIR_NAME, home / CONFIG_DIR.name
    staging = None
    try:
        if not old.is_dir():
            return False
        if new.exists() and any(not p.name.startswith("live.log") for p in new.iterdir()):
            return False
        # Copy beside the target first, so a failure never leaves half a settings folder.
        staging = Path(tempfile.mkdtemp(dir=home, prefix=".poltermouse-migrate-"))
        shutil.copytree(old, staging, dirs_exist_ok=True)
        (staging / _MIGRATED_MARKER).touch()
        if not new.exists():
            os.replace(staging, new)
        else:
            # The marker goes last: until it is there, the next start tries again.
            for item in sorted(staging.iterdir(), key=lambda p: p.name == _MIGRATED_MARKER):
                if not (new / item.name).exists():
                    os.replace(item, new / item.name)
    except (OSError, shutil.Error) as exc:
        print(f"Poltermouse: could not copy settings from {old}: {exc}", file=sys.stderr)
        return False
    finally:
        if staging is not None:
            shutil.rmtree(staging, ignore_errors=True)
    return True


# Supported execution providers
PROVIDERS = [
    ("openai_api", "OpenAI API (WS Fast)"),
    ("codex_sub", "Codex Subscription (CLI)"),
    ("claude_code", "Claude Code Subscription (CLI)"),
    ("gemini_sub", "Gemini Subscription (CLI)"),
    ("gemini_api", "Gemini API"),
    ("deepseek_api", "DeepSeek API"),
]

PROVIDER_IDS = [p[0] for p in PROVIDERS]

PROVIDER_MODELS: dict[str, list[str]] = {
    "openai_api": [
        "gpt-6-luna",
        "gpt-6.1-terra",
        "gpt-6.2-sol",
        "gpt-6.3-astra",
        "gpt-5.6-luna",
        "gpt-5.6-terra",
        "gpt-5.4-mini",
    ],
    "codex_sub": [
        "gpt-6-luna",
        "gpt-6.1-terra",
        "gpt-6.1-sol",
        "gpt-5.4",
        "gpt-5.4-mini",
    ],
    "claude_code": [
        "sonnet",
        "haiku",
        "opus",
    ],
    "gemini_sub": [
        "gemini-2.5-flash",
        "gemini-2.5-pro",
        "gemini-3-flash",
    ],
    "gemini_api": [
        "gemini-2.5-flash",
        "gemini-2.5-pro",
        "gemini-2.0-flash",
    ],
    "deepseek_api": [
        "deepseek-flash",
        "deepseek-v4-flash",
        "deepseek-chat",
        "deepseek-reasoner",
    ],
}

VISION_MODELS = PROVIDER_MODELS["openai_api"]

VOICE_MODES = [
    ("auto", "Auto (Local Free for Subscriptions · GPT-Live for OpenAI API)"),
    ("local_free", "Local Free Voice (Whisper + Subscription — $0 API)"),
    ("openai_live", "OpenAI GPT-Live 1.2 WebRTC (Uses OpenAI API Credits)"),
]

VOICE_MODELS = [
    "gpt-live-1.2",
    "gpt-live-1.1",
    "gpt-live-1",
    "gpt-realtime-2.1",
    "gpt-realtime-2.1-mini",
]

SPEECH_EAGERNESS_LEVELS = ["high", "medium", "low"]

VOICES = [
    "marin", "vesper", "ripple", "willow", "cedar",
    "alloy", "ash", "ballad", "coral", "echo", "sage", "shimmer", "verse",
]

THEMES = ["graphite", "paper", "midnight"]
CURSOR_STYLES = ["skydive", "porcelain", "precision"]

# Optional extra key files (one key per file). Set POLTERMOUSE_OPENAI_KEY_FILE to add one.
DEFAULT_KEY_FALLBACKS = [Path(p) for p in [os.environ.get("POLTERMOUSE_OPENAI_KEY_FILE", "")] if p]


def detect_cli_subscriptions() -> dict[str, str | None]:
    """Detect locally installed subscription CLIs (Codex, Claude Code, Gemini/AGY)."""
    return {
        "codex_sub": shutil.which("codex"),
        "claude_code": shutil.which("claude"),
        "gemini_sub": shutil.which("gemini") or shutil.which("agy"),
    }


@dataclass
class PoltermouseConfig:
    provider: str = "openai_api"          # openai_api | codex_sub | claude_code | gemini_sub | gemini_api | deepseek_api
    openai_api_key: str = ""
    gemini_api_key: str = ""
    deepseek_api_key: str = ""
    brain_mode: str = "smart"             # "smart" | "luna" | "terra" | "custom"
    primary_model: str = "gpt-6-luna"
    recovery_model: str = "gpt-6.1-terra"
    voice_mode: str = "auto"              # "auto" | "local_free" | "openai_live"
    whisper_model: str = "base.en"        # Local faster-whisper model for $0-API voice mode
    voice_model: str = "gpt-live-1.2"
    voice_backend_model: str = "gpt-6-luna"
    voice_name: str = "marin"
    audio_input_device: str = ""          # Empty = system default microphone
    speech_eagerness: str = "high"        # "high" | "medium" | "low" (gpt-live-1.2 turn-taking speed)
    live_screen_video: bool = True        # Stream live screen video via WebRTC to gpt-live-1.2
    auto_tuck_dock_on_live: bool = False  # Hide floating dock automatically while Live Orb is active
    service_tier: str = "fast"            # "fast" | "default"
    reasoning_effort: str = "none"        # "none" | "low" | "medium"
    monitor_index: int = 1                # Primary monitor index (1 = primary, 2 = secondary, ...)
    full_width: int = 960
    window_width: int = 800
    jpeg_quality: int = 62
    auto_focus_window: bool = True
    use_accessibility: bool = True
    use_dom_bridge: bool = True           # Local Chrome MV3 DOM Bridge (3ms zero-image web control)
    use_macros: bool = True               # Replay verified deterministic local macros at 0 tokens
    use_overlay: bool = True
    use_safety: bool = True
    confirm_risky: bool = True
    pure_mouse_keyboard: bool = True      # Restrict operator to real mouse & keyboard input (no DOM/shell/CLI shortcuts)
    enable_overlay_tools: bool = True     # Expose screen drawing/erase overlay tools
    confirm_risky_actions: bool = True    # Require approval for risky keys/text/clicks via safety_policy
    high_accuracy_mode: bool = True       # Precision zoom recovery + pre-done verification gate
    speech_interrupt: bool = True         # Mid-stream speech barge-in & live task steering
    speak_replies: bool = False           # Replies are shown on screen; never spoken unless turned on
    max_steps: int = 40
    live_minutes: int = 0                # Optional connection limit, including reconnects
    standby_s: int = 0                   # Optional GPT-Live WebRTC standby (5..60 s)
    token_budget: int = 0                # Stop before another typed turn after this many tokens
    theme: str = "graphite"               # "graphite" | "paper" | "midnight"
    cursor_style: str = "skydive"         # "skydive" | "porcelain" | "precision"
    replace_system_cursor: bool = True    # Hide OS pointer & show refined AI cursor while active
    dock_x: int = -1                      # Persisted floating dock X (-1 = centered)
    dock_y: int = -1                      # Persisted floating dock Y (-1 = bottom margin)
    command_history: list[str] = field(default_factory=list)

    def resolve_api_key(self, key_file: str | None = None) -> str:
        if key_file and Path(key_file).exists():
            k = Path(key_file).read_text().strip()
            if k:
                return k
        if self.openai_api_key.strip():
            return self.openai_api_key.strip()
        env = os.environ.get("OPENAI_API_KEY", "").strip()
        if env:
            return env
        for p in DEFAULT_KEY_FALLBACKS:
            try:
                if p.exists() and p.stat().st_size > 10:
                    return p.read_text().strip()
            except Exception:
                pass
        return ""

    def resolve_gemini_key(self) -> str:
        if self.gemini_api_key.strip():
            return self.gemini_api_key.strip()
        return (os.environ.get("GEMINI_API_KEY") or os.environ.get("GOOGLE_API_KEY") or "").strip()

    def resolve_deepseek_key(self) -> str:
        if self.deepseek_api_key.strip():
            return self.deepseek_api_key.strip()
        return os.environ.get("DEEPSEEK_API_KEY", "").strip()

    def effective_voice_mode(self) -> str:
        if self.voice_mode == "local_free":
            return "local_free"
        if self.voice_mode == "openai_live":
            return "openai_live"
        return "openai_live" if self.provider == "openai_api" else "local_free"

    def effective_models(self) -> tuple[str, str]:
        if self.provider != "openai_api":
            default_m = PROVIDER_MODELS.get(self.provider, ["gpt-6-luna"])[0]
            prim = self.primary_model or default_m
            if prim not in PROVIDER_MODELS.get(self.provider, []) and self.brain_mode != "custom":
                prim = default_m
            return (prim, prim)
        if self.brain_mode == "terra":
            return ("gpt-6.1-terra", "gpt-6.1-terra")
        if self.brain_mode == "luna":
            return ("gpt-6-luna", "gpt-6-luna")
        if self.brain_mode == "custom":
            return (self.primary_model, self.recovery_model or self.primary_model)
        return (self.primary_model or "gpt-6-luna", self.recovery_model or "gpt-6.1-terra")

    def configured_secrets(self) -> list[str]:
        """Return configured API keys (config + environment) for secret redaction."""
        candidates = (
            self.openai_api_key,
            self.gemini_api_key,
            self.deepseek_api_key,
            os.environ.get("OPENAI_API_KEY", ""),
            os.environ.get("GEMINI_API_KEY", ""),
            os.environ.get("GOOGLE_API_KEY", ""),
            os.environ.get("DEEPSEEK_API_KEY", ""),
        )
        seen: set[str] = set()
        out: list[str] = []
        for c in candidates:
            s = str(c or "").strip()
            if s and s not in seen:
                seen.add(s)
                out.append(s)
        return out

    def save(self, path: Path = CONFIG_PATH) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        data = asdict(self)
        data["command_history"] = [
            cmd for cmd in (data.get("command_history") or [])
            if not contains_secret_or_sensitive_input(str(cmd))
        ]
        if sys.platform == "win32":
            for fld in _SECRET_FIELDS:
                if data.get(fld):
                    data[fld] = _protect_secret(str(data[fld]))
        payload = json.dumps(data, indent=2)
        fd, tmp_name = tempfile.mkstemp(dir=str(path.parent), prefix=".config.", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(payload)
                f.flush()
                os.fsync(f.fileno())
            try:
                os.chmod(tmp_name, 0o600)
            except Exception:
                pass
            os.replace(tmp_name, path)
        except Exception:
            try:
                os.unlink(tmp_name)
            except Exception:
                pass
            raise

    @classmethod
    def load(cls, path: Path = CONFIG_PATH) -> "PoltermouseConfig":
        if path.exists():
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
                valid = {k: v for k, v in raw.items() if k in cls.__dataclass_fields__}
                for fld in _SECRET_FIELDS:
                    if fld in valid and valid[fld]:
                        valid[fld] = _unprotect_secret(str(valid[fld]))
                return cls(**valid)
            except Exception:
                pass
        return cls()
