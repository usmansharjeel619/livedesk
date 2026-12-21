"""Shared action safety policy, approval triggers, and secret redaction."""
from __future__ import annotations

import re
from typing import Any

_MOD_ORDER = ("ctrl", "alt", "shift", "win")
_MOD_SET = frozenset(_MOD_ORDER)

_KEY_ALIASES: dict[str, str] = {
    "control": "ctrl",
    "control_l": "ctrl",
    "control_r": "ctrl",
    "ctl": "ctrl",
    "ctrl": "ctrl",
    "alt": "alt",
    "alt_l": "alt",
    "alt_r": "alt",
    "option": "alt",
    "opt": "alt",
    "shift": "shift",
    "shift_l": "shift",
    "shift_r": "shift",
    "cmd": "win",
    "command": "win",
    "meta": "win",
    "meta_l": "win",
    "meta_r": "win",
    "super": "win",
    "super_l": "win",
    "super_r": "win",
    "win": "win",
    "windows": "win",
    "win_l": "win",
    "win_r": "win",
    "del": "delete",
    "delete": "delete",
    "return": "enter",
    "enter": "enter",
    "esc": "escape",
    "escape": "escape",
    "backspace": "backspace",
    "back": "backspace",
    "pgup": "pageup",
    "page_up": "pageup",
    "pageup": "pageup",
    "pgdn": "pagedown",
    "page_down": "pagedown",
    "pagedown": "pagedown",
}


def canonicalize_key_combo(keys: str) -> str:
    """Normalize modifier aliases, sort modifiers canonically, and preserve final key (handles ctrl++)."""
    raw = (keys or "").strip()
    if not raw:
        return ""
    if raw == "+":
        return "+"

    tokens: list[str] = []
    cur: list[str] = []
    i = 0
    n = len(raw)
    while i < n:
        ch = raw[i]
        if ch == "+":
            tok = "".join(cur).strip()
            cur = []
            if tok:
                tokens.append(tok)
                i += 1
                continue
            # Empty before '+' means either a literal '+' key (e.g. 'ctrl++' or '+')
            if tokens:
                tokens.append("+")
                i += 1
                continue
        else:
            cur.append(ch)
        i += 1
    tail = "".join(cur).strip()
    if tail:
        tokens.append(tail)

    mods: set[str] = set()
    main_keys: list[str] = []
    for tok in tokens:
        norm = _KEY_ALIASES.get(tok.lower(), tok.lower())
        if norm in _MOD_SET:
            mods.add(norm)
        else:
            main_keys.append(norm)

    ordered_mods = [m for m in _MOD_ORDER if m in mods]
    return "+".join(ordered_mods + main_keys)


RISKY_KEYS: frozenset[str] = frozenset({
    canonicalize_key_combo(k)
    for k in (
        "alt+f4",
        "ctrl+q",
        "win+q",
        "shift+delete",
        "ctrl+shift+delete",
        "ctrl+alt+delete",
    )
})

RISKY_TEXTS: tuple[str, ...] = (
    # POSIX destructive commands
    "rm -rf",
    "sudo rm",
    "mkfs",
    "dd if=",
    ":(){",
    # Windows destructive commands
    "del /s",
    "del /f",
    "rmdir /s",
    "rd /s",
    "remove-item",
    "diskpart",
    "reg delete",
    "taskkill /f",
    "bcdedit",
    "cipher /w",
)

# Only clicks that spend money or destroy an account or device ask first. Everyday editing words
# (delete, remove, format, send, publish, insert ...) do not: the owner wants tasks to run on their own.
# "format" and "shutdown" are ordinary words in prose; only their command forms ask first.
_COMMAND_TEXT_RE = re.compile(r"(?:^|[\s;&|])(?:format\s+[a-z]:|shutdown\s+[/-])")

RISKY_CLICK_LABEL_RE = re.compile(
    r"\b("
    r"delete\s+(?:my\s+|your\s+|this\s+)?account"
    r"|close\s+(?:my\s+|your\s+|this\s+)?account"
    r"|empty\s+(?:the\s+)?(?:trash|bin|recycle\s+bin)"
    r"|delete\s+(?:forever|permanently)"
    r"|(?:place|confirm|complete)\s+(?:your\s+)?order"
    r"|submit\s+payment"
    r"|pay\s+now"
    r"|buy\s+now"
    r"|purchase"
    r"|checkout"
    r"|transfer\s+(?:money|funds|now)"
    r"|send\s+money"
    r"|factory\s+reset"
    r"|wipe\s+(?:device|disk|drive|data)"
    r"|uninstall"
    r")\b",
    re.IGNORECASE,
)

_SENSITIVE_WINDOW_TERMS = (
    "1password",
    "bitwarden",
    "keepass",
    "lastpass",
    "credential",
    "password",
    "sign in",
    "log in",
    "checkout",
    "payment",
    "bank",
)

_OPENAI_KEY_RE = re.compile(r"\bsk-[A-Za-z0-9_-]{12,}")
_GOOGLE_KEY_RE = re.compile(r"\bAIza[0-9A-Za-z_-]{20,}")
_BEARER_RE = re.compile(r"(?i)\b(Bearer\s+)[A-Za-z0-9._~+/=-]{8,}")
_KV_SECRET_RE = re.compile(r"(?i)\b(api[_-]?key|token|secret|password|passwd|pwd)(\s*[:=]\s*)\S+")
_URL_SECRET_RE = re.compile(r"(?i)([?&](?:key|api_key|token|access_token|secret)=)[^&\s]+")
_OTHER_KEY_RE = re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{20,}|xox[baprs]-[A-Za-z0-9-]{10,}|AKIA[0-9A-Z]{16})\b")
_OTP_CONTEXT_RE = re.compile(
    r"(?i)\b(?:otp|2fa|two[- ]factor|verification\s+code|one[- ]time(?:\s+code|\s+password)?|passcode)\b[^\d]{0,24}\b\d{4,8}\b"
)
_CC_CANDIDATE_RE = re.compile(r"(?<!\d)(?:\d[ -]?){13,19}(?!\d)")


def _luhn_ok(digits: str) -> bool:
    if not (13 <= len(digits) <= 19) or not digits.isdigit():
        return False
    total = 0
    alt = False
    for ch in reversed(digits):
        d = ord(ch) - 48
        if alt:
            d *= 2
            if d > 9:
                d -= 9
        total += d
        alt = not alt
    return total % 10 == 0


def redact_secrets(text: str, extra_secrets: list[str] | None = None) -> str:
    """Scrub API keys, bearer tokens, key/value secrets, URL query secrets, and extra literals."""
    s = str(text or "")
    if not s:
        return s
    if extra_secrets:
        for secret in sorted({str(x).strip() for x in extra_secrets if x and len(str(x).strip()) >= 6}, key=len, reverse=True):
            s = s.replace(secret, "[REDACTED]")
    s = _OPENAI_KEY_RE.sub("[REDACTED]", s)
    s = _GOOGLE_KEY_RE.sub("[REDACTED]", s)
    s = _OTHER_KEY_RE.sub("[REDACTED]", s)
    s = _BEARER_RE.sub(r"\1[REDACTED]", s)
    s = _URL_SECRET_RE.sub(r"\1[REDACTED]", s)
    s = _KV_SECRET_RE.sub(r"\1\2[REDACTED]", s)
    return s


def contains_secret_or_sensitive_input(text: str, active_window: str = "") -> bool:
    """Return True if text looks like a secret/OTP/card number or active_window is sensitive."""
    win = (active_window or "").casefold()
    if win and any(term in win for term in _SENSITIVE_WINDOW_TERMS):
        return True
    s = str(text or "")
    if not s:
        return False
    if (
        _OPENAI_KEY_RE.search(s)
        or _GOOGLE_KEY_RE.search(s)
        or _OTHER_KEY_RE.search(s)
        or _BEARER_RE.search(s)
        or _KV_SECRET_RE.search(s)
        or _URL_SECRET_RE.search(s)
        or _OTP_CONTEXT_RE.search(s)
    ):
        return True
    for m in _CC_CANDIDATE_RE.finditer(s):
        digits = re.sub(r"[ -]", "", m.group(0))
        if _luhn_ok(digits):
            return True
    return False


def assess_action_risk(
    tool_name: str,
    args: dict[str, Any] | None,
    target_label: str = "",
    active_window: str = "",
) -> tuple[bool, str]:
    """Assess whether an action requires user confirmation.

    Returns (True, redacted_human_reason) if risky, else (False, "").
    """
    name = (tool_name or "").strip().lower()
    a = args if isinstance(args, dict) else {}

    if name == "key":
        raw_keys = str(a.get("keys") or "")
        canon = canonicalize_key_combo(raw_keys)
        if canon in RISKY_KEYS:
            return True, redact_secrets(f"Risky key combo '{canon}'")

    elif name in ("type", "fill", "paste", "fill_text", "dom_fill"):
        txt = str(a.get("text") or "")
        low = txt.lower()
        for pat in RISKY_TEXTS:
            if pat in low:
                return True, redact_secrets(f"Action '{name}' contains destructive command pattern '{pat.strip()}'")
        m = _COMMAND_TEXT_RE.search(low)
        if m:
            return True, redact_secrets(f"Action '{name}' contains destructive command pattern '{m.group(0).strip()}'")

    elif name in ("click", "dclick", "click_text", "dom_click"):
        candidates = [target_label]
        if name == "click_text":
            candidates.append(str(a.get("target") or ""))
        for lbl in candidates:
            # The pointer label joins the two nearest words ("Insert | Format"); only the nearest is the target.
            clean = str(lbl or "").split(" | ")[0].strip()
            if clean and RISKY_CLICK_LABEL_RE.search(clean):
                return True, redact_secrets(f"Consequential click on '{clean[:80]}'")

    return False, ""
