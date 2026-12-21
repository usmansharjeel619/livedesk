"""Conservative, side-effect-free planning for short desktop requests."""
from __future__ import annotations

import re
from dataclasses import dataclass
from urllib.parse import quote

from .safety_policy import canonicalize_key_combo, contains_secret_or_sensitive_input

_KEYS = {
    "next tab": "ctrl+tab", "previous tab": "ctrl+shift+tab",
    "new tab": "ctrl+t", "open a new tab": "ctrl+t", "open new tab": "ctrl+t",
    "zoom in": "ctrl+=", "zoom out": "ctrl+-", "reset zoom": "ctrl+0",
    "page up": "pageup", "page down": "pagedown",
    "select all": "ctrl+a", "undo": "ctrl+z", "redo": "ctrl+y",
    "find": "ctrl+f", "focus address bar": "ctrl+l",
    "scroll to the top": "ctrl+home", "scroll to the bottom": "ctrl+end",
    "scroll all the way up": "ctrl+home", "scroll all the way down": "ctrl+end",
    "go to the next tab": "ctrl+tab", "go to the previous tab": "ctrl+shift+tab",
    "switch to the next tab": "ctrl+tab", "switch to the previous tab": "ctrl+shift+tab",
}
_PRESS = frozenset(_KEYS.values()) | {
    "up", "down", "left", "right", "home", "end", "tab", "shift+tab",
    "escape", "ctrl+home", "ctrl+end", "ctrl+shift+z", "alt+tab",
}


@dataclass(frozen=True)
class Command:
    keys: str = ""
    ticks: int = 0
    label: str = ""
    literal: str = ""


_SITES = {
    "google": "https://www.google.com/", "youtube": "https://www.youtube.com/",
    "gmail": "https://mail.google.com/", "google docs": "https://docs.google.com/document/",
    "google sheets": "https://docs.google.com/spreadsheets/",
    "google slides": "https://docs.google.com/presentation/",
    "google drive": "https://drive.google.com/", "google maps": "https://maps.google.com/",
    "google calendar": "https://calendar.google.com/", "github": "https://github.com/",
    "wikipedia": "https://www.wikipedia.org/", "reddit": "https://www.reddit.com/",
    "linkedin": "https://www.linkedin.com/", "instagram": "https://www.instagram.com/",
    "facebook": "https://www.facebook.com/", "chatgpt": "https://chatgpt.com/",
}
_SEARCH = {
    "google": "https://www.google.com/search?q=",
    "youtube": "https://www.youtube.com/results?search_query=",
    "github": "https://github.com/search?q=",
    "wikipedia": "https://en.wikipedia.org/wiki/Special:Search?search=",
    "reddit": "https://www.reddit.com/search/?q=",
}

_DOCS = r"google (?:word(?: document| doc)?|docs?(?: document)?)"
_DOC_OPEN = rf"(?:open|launch|go to) (?:(?:a|the) )?(?:(new|blank) )?{_DOCS}"
_BRANCH = re.compile(r"\b(if|unless|until|before|after|except|without|instead|don't|do not|not|or)\b", re.I)


@dataclass(frozen=True)
class DocumentSearch:
    document_url: str
    search_url: str


def _docs_url(new: bool) -> str:
    return _SITES["google docs"] + ("create" if new else "")


def _request(text: str) -> str:
    return re.sub(r"^(?:(?:can|could|would) you[, ]+)?(?:please[, ]+)?", "",
                  text.strip(), flags=re.I)


def document_search(text: str) -> DocumentSearch | None:
    """Extract two explicit navigation steps. Never send the report instructions as search terms."""
    raw = _request(text).rstrip(".!?")
    if len(raw) > 500 or _BRANCH.search(raw) or contains_secret_or_sensitive_input(raw):
        return None
    join = r"\s*[,.;]?\s+(?:(?:and then|then|and)\s+)?"
    match = re.fullmatch(
        _DOC_OPEN + join + r"open (?:a |the )?new tab" + join
        + r"(?:search(?: google)?(?: for)?|google) (.+?)" + join
        + r"(?:write|put|draft|add|type) (?:a |the )?(?:report|summary|findings|results)"
          r" (?:in|into|to) (?:the |that |this )?(?:document|doc|google doc|google document)",
        raw, re.I,
    )
    if not match:
        return None
    # A topic can be refined in speech ("news and research on ...").
    query = re.sub(r"\s+and research (?:on|about) ", " ", match[2], count=1, flags=re.I).strip()
    if (not query or len(query) > 160 or re.search(
            r"\b(and|then|also|here|this|that|it|selected|clipboard|screen|password|secret|token|"
            r"my|from|email|send|upload|click|paste|type|open|write|using|private)\b|[,;:@\n]|https?://", query, re.I)):
        return None
    return DocumentSearch(_docs_url(bool(match[1])), _SEARCH["google"] + quote(query, safe=""))


def site_request(text: str) -> tuple[str, bool] | None:
    """Resolve explicit hybrid-mode destinations. A second action needs a fresh view."""
    raw = _request(text).rstrip(".!?")
    if not raw or len(raw) > 300 or "\n" in raw or contains_secret_or_sensitive_input(raw):
        return None
    s = " ".join(raw.casefold().split()).removesuffix(" please")
    if _BRANCH.search(s):
        return None
    docs = re.fullmatch(_DOC_OPEN, s)
    if docs:
        return _docs_url(bool(docs[1])), True
    match = re.fullmatch(r"(?:open|go to|navigate to|visit|launch) (.+?)(?:,? (?:and|then) (.+))?", s)
    if match:
        site = match[1].replace(" dot ", ".")
        url = _SITES.get(site)
        if url and match[2] and re.match(r"(?:then )?(?:click|select|type|write|find|create|open|search|read|show)\b", match[2]):
            return url, False
        if not match[2]:
            if url:
                return url, True
            if re.fullmatch(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,24}", site):
                return f"https://{site}/", True
        return None
    if re.search(r"\b(and|then|or|also|here|this|that|it|selected|clipboard|screen)\b|[,;]", s):
        return None
    search = re.fullmatch(r"search (\w+) for (.+)", raw, re.I)
    if search and search[1].casefold() in _SEARCH:
        return _SEARCH[search[1].casefold()] + quote(search[2], safe=""), True
    return None


def plan_command(text: str) -> Command | None:
    """Only whole requests match. Never treat arbitrary text as a key sequence."""
    raw = _request(text)
    literal = re.fullmatch(r'type "([ -!#-~]{1,48})"[.!]?', raw, re.I)
    if literal and not contains_secret_or_sensitive_input(literal[1]):
        return Command(literal=literal[1])
    s = " ".join(raw.casefold().split()).rstrip(".!?,").removesuffix(" please")
    if s in _KEYS:
        return Command(keys=_KEYS[s])
    if s.startswith("press "):
        spec = s[6:].replace("page up", "pageup").replace("page down", "pagedown")
        if re.fullmatch(r"(?:(?:ctrl|control|alt|shift)[ +])*[a-z0-9=-]+", spec):
            keys = canonicalize_key_combo(spec.replace(" ", "+"))
            if keys in _PRESS:
                return Command(keys=keys)
    match = re.fullmatch(r"scroll (up|down)(?: (a little|a bit|a lot|[1-8])(?: ticks?)?)?", s)
    if match:
        amount = match[2] or "3"
        ticks = int(amount) if amount.isdigit() else (6 if amount == "a lot" else 1)
        return Command(ticks=ticks if match[1] == "down" else -ticks)
    match = re.fullmatch(r'(?:click(?: on)?|tap|choose|select) (?:the )?"?([^",;!?]{1,64})"?', s)
    if (match and not re.search(r"\b(and|then|after|before|unless|if|or|until|without|except|here|there|this|it|that)\b", match[1])
            and not match[1].endswith((" button", " field", " checkbox", " dropdown", " menu", " tab"))):
        return Command(label=match[1])
    return None


def wants_controls(text: str) -> bool:
    """Only query the foreground app for requests about interactive controls."""
    return bool(re.search(r"\b(click|tap|select|choose|check|uncheck|toggle|enable|disable|fill|button|checkbox|dropdown|menu|field|tab)\b", text, re.I))
