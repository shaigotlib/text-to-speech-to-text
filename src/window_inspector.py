"""Inspects the currently focused Windows application window (100% local, zero network).

Builds a ``WindowSnapshot`` scoped strictly to the foreground window (``hwnd``):
- application name, window title, and physical bounding rectangle;
- spatial UI Automation regions (menus, toolbars, tabs, navigation/lists/trees with selected
  items, documents/editors, status bar) labeled by relative position (left, top, center, right,
  bottom) so both ``Ctrl+Alt+D`` and ``Ctrl+Alt+L`` share clear, grounded keywords;
- paragraphs / text content extracted from the focused window's Document / Edit / Text controls;
- visible images (``>= 64x64`` px) inside the focused window with their positions and alt text;
- an in-memory BMP screenshot of the focused window for the optional local vision model.
"""

import logging
import re
from dataclasses import dataclass, field
from typing import Callable, List, Optional, Tuple

from src.image_utils import MIN_EDGE
from src.screen_images import (
    OBJECT_REPLACEMENT,
    Rect,
    ScreenImage,
    UIA_BUTTON,
    UIA_DOCUMENT,
    UIA_EDIT,
    UIA_IMAGE,
    UIA_LIST_ITEM,
    UIA_MENU_ITEM,
    UIA_SELECTION_ITEM_PATTERN,
    UIA_STATUS_BAR,
    UIA_TAB_ITEM,
    UIA_TEXT,
    UIA_TEXT_PATTERN,
    UIA_TREE_ITEM,
    UIA_VALUE_PATTERN,
    UiaBackend,
    capture_rect,
    comtypes_available,
    cursor_pos,
    height,
    monitor_rects,
    per_monitor_dpi,
    visible_rect,
    width,
    window_rect,
)

UIA_CHECKBOX = 50002
UIA_COMBO_BOX = 50003
UIA_HYPERLINK = 50005
UIA_LIST = 50008
UIA_MENU = 50009
UIA_MENU_BAR = 50010
UIA_RADIO_BUTTON = 50013
UIA_TAB = 50018
UIA_TOOLBAR = 50021
UIA_TREE = 50023
UIA_DATA_GRID = 50028
UIA_DATA_ITEM = 50029
UIA_SPLIT_BUTTON = 50031
UIA_TABLE = 50036
UIA_INVOKE_PATTERN = 10000
UIA_VALUE_PATTERN = 10002
UIA_SCROLL_PATTERN = 10004
UIA_TOGGLE_PATTERN = 10015
UIA_LEGACY_IACCESSIBLE_PATTERN = 10018
UIA_TEXT_EDIT_PATTERN = 10032
UIA_CONTROL_TYPE_PROP = 30003
UIA_LOCALIZED_CONTROL_TYPE_PROP = 30004
UIA_ARIA_ROLE_PROP = 30101
UIA_LANDMARK_TYPE_PROP = 30157
UIA_MAIN_LANDMARK_TYPE = 80002
UIA_TREE_SCOPE_SUBTREE = 4

# MSAA / LegacyIAccessible state flags used by browsers/apps to mark hidden or read-only elements
STATE_SYSTEM_UNAVAILABLE = 0x00000001
STATE_SYSTEM_READONLY = 0x00000040
STATE_SYSTEM_INVISIBLE = 0x00008000
STATE_SYSTEM_OFFSCREEN = 0x00010000

_VALID_URI_RE = re.compile(r"^(?:https?://\S+|mailto:\S+|tel:\S+|file://\S+|ftp://\S+)$", re.I)
_SKIP_LINK_LABEL_RE = re.compile(
    r"^(?:top\s*bar|side\s*bar|main\s*content|skip\s+to\s+.+|skip\s+navigation|jump\s+to\s+.+)$",
    re.I,
)


def is_valid_link_uri(uri: str) -> bool:
    """True when ``uri`` is a real navigable URI (http/https/mailto/tel/file/ftp),
    rejecting empty strings, bare '#' fragments, and 'javascript:' pseudo-URLs."""
    u = (uri or "").strip()
    if not u or u.startswith("#") or u.lower().startswith("javascript:"):
        return False
    return bool(_VALID_URI_RE.match(u))


def _is_skip_navigation_link(name: str, uri: str, page_url: str = "") -> bool:
    """True for hidden accessibility skip-to-landmark links (e.g. Confluence's 'Top Bar',
    'Sidebar', 'Main Content') that jump within the same page rather than presented content."""
    clean_name = " ".join((name or "").strip().split())
    if not _SKIP_LINK_LABEL_RE.match(clean_name):
        return False
    u = (uri or "").strip()
    if "#" in u:
        return True
    if page_url:
        base_u = u.split("#", 1)[0].rstrip("/").lower()
        base_p = page_url.split("#", 1)[0].rstrip("/").lower()
        if base_u == base_p:
            return True
    return False

MAX_WALK_NODES = 650
MAX_WALK_DEPTH = 14
MAX_REGION_ITEMS = 60
MAX_DOC_CHARS = 40_000
MAX_PARAGRAPHS = 150
MAX_WINDOW_IMAGES = 12
MAX_WINDOW_CONTROLS = 200
_WINDOW_CHROME_BUTTONS = frozenset({"minimize", "maximize", "restore", "restore down"})

FRIENDLY_APPS = {
    "notepad": "Notepad",
    "notepad++": "Notepad++",
    "outlook": "Microsoft Outlook",
    "olk": "Microsoft Outlook",
    "winword": "Microsoft Word",
    "excel": "Microsoft Excel",
    "powerpnt": "Microsoft PowerPoint",
    "chrome": "Google Chrome",
    "msedge": "Microsoft Edge",
    "firefox": "Firefox",
    "brave": "Brave",
    "opera": "Opera",
    "vivaldi": "Vivaldi",
    "arc": "Arc",
    "ms-teams": "Microsoft Teams",
    "teams": "Microsoft Teams",
    "slack": "Slack",
    "code": "VS Code",
    "cursor": "Cursor",
    "explorer": "File Explorer",
    "windowsterminal": "Windows Terminal",
    "cmd": "Command Prompt",
    "powershell": "PowerShell",
    "pwsh": "PowerShell",
    "claude": "Claude",
    "antigravity": "Antigravity",
}

BROWSER_PROCESSES = frozenset({
    "chrome",
    "msedge",
    "firefox",
    "brave",
    "opera",
    "vivaldi",
    "arc",
    "waterfox",
    "floorp",
    "zen",
    "iexplore",
})


def is_browser_process(process_name: str) -> bool:
    """True when ``process_name`` belongs to a desktop web browser."""
    stem = (process_name or "").strip().lower()
    if stem.endswith(".exe"):
        stem = stem[:-4]
    return stem in BROWSER_PROCESSES


def friendly_app_name(process_name: str, title: str = "") -> str:
    stem = (process_name or "").strip().lower()
    if stem.endswith(".exe"):
        stem = stem[:-4]
    if stem in FRIENDLY_APPS:
        return FRIENDLY_APPS[stem]
    if stem:
        return stem.replace("-", " ").replace("_", " ").title()
    return (title or "Application").strip()


def spatial_position(item_rect: Rect, win_rect: Rect) -> str:
    """Human-readable spatial zone of ``item_rect`` inside ``win_rect`` (e.g. 'top', 'left',
    'center', 'right', 'bottom', 'top-left', 'center-right')."""
    ww, wh = width(win_rect), height(win_rect)
    if ww <= 0 or wh <= 0 or width(item_rect) <= 0 or height(item_rect) <= 0:
        return "center"
    cx = ((item_rect[0] + item_rect[2]) / 2.0 - win_rect[0]) / ww
    cy = ((item_rect[1] + item_rect[3]) / 2.0 - win_rect[1]) / wh
    w_frac = width(item_rect) / ww
    h_frac = height(item_rect) / wh

    if w_frac >= 0.55 and cy < 0.22:
        return "top"
    if w_frac >= 0.55 and cy > 0.85:
        return "bottom"
    if h_frac >= 0.45 and cx < 0.22:
        return "left"
    if h_frac >= 0.45 and cx > 0.78:
        return "right"

    horiz = "left" if cx < 0.30 else ("right" if cx > 0.70 else "center")
    vert = "top" if cy < 0.24 else ("bottom" if cy > 0.80 else "middle")
    if vert == "middle":
        return horiz
    if horiz == "center":
        return vert
    return f"{vert}-{horiz}"


def split_paragraphs(text: str, max_paragraphs: int = MAX_PARAGRAPHS) -> List[str]:
    """Split extracted document/editor text into clean, speakable paragraphs."""
    if not text:
        return []
    cleaned = text.replace("\r\n", "\n").replace("\r", "\n").replace(OBJECT_REPLACEMENT, " ")
    raw_blocks = re.split(r"\n\s*\n+", cleaned)
    if len(raw_blocks) == 1 and "\n" in cleaned:
        lines = [" ".join(l.split()) for l in cleaned.splitlines() if l.strip()]
        if len(lines) > 1:
            raw_blocks = lines
    out: List[str] = []
    for blk in raw_blocks:
        p = " ".join(blk.split()).strip()
        if p and any(ch.isalnum() for ch in p):
            out.append(p)
            if len(out) >= max_paragraphs:
                break
    return out


@dataclass
class WindowRegion:
    kind: str  # menu, popup_menu, toolbar, tabs, list, tree, editor, document, status
    position: str  # top, left, center, right, bottom, ...
    name: str = ""
    items: List[str] = field(default_factory=list)
    selected: str = ""
    rect: Rect = (0, 0, 0, 0)
    item_rects: List[Rect] = field(default_factory=list)

    def label(self) -> str:
        if self.name:
            return f"{self.name} ({self.kind})"
        return {
            "menu": "main menu",
            "popup_menu": "open menu",
            "toolbar": "icon toolbar",
            "tabs": "tab bar",
            "list": "list",
            "tree": "navigation tree",
            "editor": "text editor",
            "document": "document area",
            "status": "status bar",
        }.get(self.kind, self.kind)

    def spoken_label(self, app_name: str = "") -> str:
        """Clean, natural spoken area name shared between Ctrl+Alt+D overview and Ctrl+Alt+L drill-down."""
        app = (app_name or "").lower()
        name_low = (self.name or "").lower()
        if self.kind == "popup_menu":
            return "open submenu"
        if self.kind == "menu":
            return "main menu"
        if self.kind == "toolbar":
            return f"{self.name} toolbar" if self.name and "toolbar" not in name_low and "ribbon" not in name_low else (self.name or "icon toolbar")
        if self.kind == "tabs":
            return "browser tabs" if any(b in app for b in ("chrome", "edge", "firefox")) else "tab bar"
        if self.kind == "list":
            if "breadcrumb" in name_low or "address" in name_low:
                return self.name or "breadcrumbs"
            if "email" in name_low or "message" in name_low or (
                ("outlook" in app or "mail" in app) and "folder" not in name_low
            ):
                return "list of emails"
            if "items view" in name_low or "file" in name_low or ("explorer" in app and self.position != "top"):
                return "list of files"
            return f"{self.name} list" if self.name and "list" not in name_low else (self.name or "list")
        if self.kind == "tree":
            if "outlook" in app or "mail" in app or "folder" in name_low:
                return "list of folders"
            if "explorer" in app or "navigation" in name_low:
                return "navigation pane"
            return f"{self.name} tree" if self.name and "tree" not in name_low else (self.name or "navigation tree")
        if self.kind == "document":
            if "outlook" in app or "reading" in name_low:
                return "reading pane"
            return self.name or "document area"
        if self.kind == "editor":
            return self.name or "text editor"
        if self.kind == "status":
            return "status bar"
        return self.label()


@dataclass
class WindowControl:
    """An interactive / clickable / editable UI control inside the focused window."""

    kind: str  # button, link, menu_item, input, editor, checkbox, radio, combobox, tab, list_item, tree_item
    name: str
    position: str = "center"
    rect: Rect = (0, 0, 0, 0)
    value: str = ""
    enabled: bool = True
    checked: Optional[bool] = None
    container: str = ""  # e.g. "Open Menu", "Main Menu", "Navigation Pane", "Form"


@dataclass
class WindowImage:
    index: int  # 1-based within the focused window
    name: str
    position: str
    rect: Rect
    screen_image: ScreenImage


@dataclass
class BrowserLinksResult:
    """Result of inspecting the focused window for clickable browser links (Ctrl+Alt+N)."""

    hwnd: int
    process_name: str
    app_name: str
    is_browser: bool
    links: List[WindowControl] = field(default_factory=list)
    from_selection: bool = False
    from_pointer: bool = False


@dataclass
class BrowserSelectResult:
    """Result of selecting text inside the focused browser window via voice (Ctrl+Alt+L)."""

    ok: bool
    selected_text: str = ""
    reason: str = ""  # "ok", "cleared", "not_browser", "no_document", "not_found"


_ORDINALS_EN = {
    "first": 1, "1st": 1, "one": 1, "1": 1,
    "second": 2, "2nd": 2, "two": 2, "2": 2,
    "third": 3, "3rd": 3, "three": 3, "3": 3,
    "fourth": 4, "4th": 4, "four": 4, "4": 4,
    "fifth": 5, "5th": 5, "five": 5, "5": 5,
    "sixth": 6, "6th": 6, "six": 6, "6": 6,
    "seventh": 7, "7th": 7, "seven": 7, "7": 7,
    "eighth": 8, "8th": 8, "eight": 8, "8": 8,
    "ninth": 9, "9th": 9, "nine": 9, "9": 9,
    "tenth": 10, "10th": 10, "ten": 10, "10": 10,
}
_ORDINALS_HE = {
    "ראשון": 1, "ראשונה": 1, "הראשון": 1, "הראשונה": 1, "אחד": 1, "אחת": 1,
    "שני": 2, "שנייה": 2, "שניה": 2, "השני": 2, "השנייה": 2, "השניה": 2, "שניים": 2, "שתיים": 2, "שני": 2, "שתי": 2,
    "שלישי": 3, "שלישית": 3, "השלישי": 3, "השלישית": 3, "שלושה": 3, "שלוש": 3, "שלושת": 3,
    "רביעי": 4, "רביעית": 4, "הרביעי": 4, "הרביעית": 4, "ארבעה": 4, "ארבע": 4, "ארבעת": 4,
    "חמישי": 5, "חמישית": 5, "החמישי": 5, "החמישית": 5, "חמישה": 5, "חמש": 5, "חמשת": 5,
    "שישי": 6, "שישית": 6, "השישי": 6, "השישית": 6, "שישה": 6, "שש": 6, "ששת": 6,
    "שביעי": 7, "שביעית": 7, "השביעי": 7, "השביעית": 7, "שבעה": 7, "שבע": 7, "שבעת": 7,
    "שמיני": 8, "שמינית": 8, "השמיני": 8, "השמינית": 8, "שמונה": 8, "שמונת": 8,
    "תשיעי": 9, "תשיעית": 9, "התשיעי": 9, "התשיעית": 9, "תשעה": 9, "תשע": 9, "תשעת": 9,
    "עשירי": 10, "עשירית": 10, "העשירי": 10, "העשירית": 10, "עשרה": 10, "עשר": 10, "עשרת": 10,
}


def _parse_num_token(tok: str) -> Optional[int]:
    t = (tok or "").strip().lower()
    if not t:
        return None
    if t.isdigit():
        n = int(t)
        return n if n >= 1 else None
    if t in _ORDINALS_EN:
        return _ORDINALS_EN[t]
    if t in _ORDINALS_HE:
        return _ORDINALS_HE[t]
    if t.startswith("ה") and t[1:] in _ORDINALS_HE:
        return _ORDINALS_HE[t[1:]]
    return None


def _clean_voice_cmd(text: str) -> str:
    s = re.sub(r"[\u0591-\u05c7\u200e\u200f\u202a-\u202e\ufeff]", "", text or "")
    s = re.sub(r"[.,!?;:…]+", " ", s)
    return " ".join(s.split()).strip()


_CLEAR_SEL_RE = re.compile(
    r"^(?:please\s+)?(?:deselect|unselect|(?:clear|cancel|remove)\s+(?:the\s+)?selection)(?:\s+please)?$|"
    r"^(?:בבקשה\s+)?(?:בטל|תבטל|נקה|תנקה|הסר)\s+(?:את\s+)?ה?(?:בחירה|סימון)(?:\s+בבקשה)?$",
    re.I,
)
_SELECT_LEAD_RE = re.compile(
    r"^(?:(?:please|can\s+you(?:\s+please)?|could\s+you(?:\s+please)?)\s+)?"
    r"(?:select|highlight|mark)\s+(.+?)(?:\s+please)?$|"
    r"^(?:(?:בבקשה|אפשר(?:\s+בבקשה)?)\s+)?"
    r"(?:בחר|תבחר|לבחור|סמן|תסמן|לסמן)\s+(?:לי\s+)?(?:את\s+)?(.+?)(?:\s+בבקשה)?$",
    re.I,
)


def parse_browser_select_instruction(text: str) -> Optional[dict]:
    """Parse an English or Hebrew spoken browser text-selection command into a structured spec,
    or return ``None`` if ``text`` is not a text-selection instruction."""
    cleaned = _clean_voice_cmd(text)
    if not cleaned:
        return None
    if _CLEAR_SEL_RE.match(cleaned):
        return {"mode": "clear"}
    m = _SELECT_LEAD_RE.match(cleaned)
    if not m:
        return None
    target = (m.group(1) or m.group(2) or "").strip()
    target = target.strip("\"'״׳").strip()
    if not target:
        return None
    low = target.lower()

    # 1) Main window / main content / main text / article
    if re.match(
        r"^(?:all\s+)?(?:the\s+)?(?:text|content)\s+(?:in|of|from)\s+(?:the\s+)?(?:main|center|central)\s+(?:window|area|pane|section|content|body|page)$|"
        r"^(?:the\s+)?(?:main|center|central)\s+(?:window\s+)?(?:text|content|body|article|section|area)$|"
        r"^(?:the\s+)?(?:main\s+window|article(?:\s+text)?)$|"
        r"^(?:כל\s+)?ה?(?:טקסט|תוכן)\s+(?:ש?ב|של\s+ה?)חלון\s+ה?(?:ראשי|מרכזי)$|"
        r"^(?:כל\s+)?ה?(?:טקסט|תוכן)\s+ה?(?:ראשי|מרכזי)$|"
        r"^ה?(?:חלון\s+ה?(?:ראשי|מרכזי)|מאמר)$",
        low,
    ):
        return {"mode": "main"}

    # 2) All text / whole page / everything
    if re.match(
        r"^(?:all(?:\s+(?:the\s+)?(?:text|content|page|document|window))?|everything|(?:the\s+)?(?:whole|entire|full)\s+(?:page|window|document|text|content))$|"
        r"^(?:הכל|הכול|כל\s+ה?(?:טקסט|עמוד|דף|חלון|תוכן|מסמך))$",
        low,
    ):
        return {"mode": "all"}

    # 3) Visible text currently shown on screen
    if re.match(
        r"^(?:all\s+)?(?:the\s+)?(?:currently\s+)?(?:visible|shown|presented|displayed)\s+(?:text|content)$|"
        r"^(?:the\s+)?text\s+(?:that\s+is\s+)?(?:currently\s+)?(?:visible|shown|presented|on\s+(?:the\s+)?screen)$|"
        r"^what(?:'s|\s+is)\s+(?:currently\s+)?(?:visible|shown|on\s+(?:the\s+)?screen)$|"
        r"^ה?טקסט\s+ה?(?:גלוי|מוצג|נראה)(?:\s+על\s+ה?מסך)?$|"
        r"^מה\s+ש(?:רואים|מוצג|נראה)(?:\s+על\s+ה?מסך)?$",
        low,
    ):
        return {"mode": "visible"}

    # 4) Paragraph / sentence ranges, counts, and ordinals (EN & HE)
    for unit, en_noun, he_sing, he_pl in (
        ("paragraph", r"paragraphs?", r"ה?פי?סקה", r"ה?פי?סקאות"),
        ("sentence", r"sentences?", r"ה?משפט", r"ה?משפטים"),
    ):
        # EN: "paragraphs 2 to 4" / "paragraphs 2-4"
        mr = re.match(rf"^(?:the\s+)?{en_noun}\s+(\w+)\s*(?:to|through|-)\s*(\w+)$", low)
        if mr:
            a, b = _parse_num_token(mr.group(1)), _parse_num_token(mr.group(2))
            if a and b:
                return {"mode": unit, "start": min(a, b), "end": max(a, b)}
        # HE: "פסקאות 2 עד 4" / "מפסקה 2 עד פסקה 4"
        mr = re.match(rf"^(?:מ?{he_sing}|{he_pl})\s+(\S+)\s+עד\s+(?:{he_sing}\s+)?(\S+)$", low)
        if mr:
            a, b = _parse_num_token(mr.group(1)), _parse_num_token(mr.group(2))
            if a and b:
                return {"mode": unit, "start": min(a, b), "end": max(a, b)}
        # EN: "first 2 paragraphs" / "last 3 sentences"
        mc = re.match(rf"^(?:the\s+)?(first|last)\s+(\w+)\s+{en_noun}$", low)
        if mc:
            n = _parse_num_token(mc.group(2))
            if n:
                return {"mode": unit, "last_n": n} if mc.group(1) == "last" else {"mode": unit, "start": 1, "end": n}
        # HE: "שתי הפסקאות הראשונות" / "3 המשפטים הראשונים" / "שתי הפסקאות האחרונות"
        mc = re.match(rf"^(\S+)\s+{he_pl}\s+(ה?ראשונות|ה?ראשונים|ה?אחרונות|ה?אחרונים)$", low)
        if mc:
            n = _parse_num_token(mc.group(1))
            if n:
                is_last = "אחרונ" in mc.group(2)
                return {"mode": unit, "last_n": n} if is_last else {"mode": unit, "start": 1, "end": n}
        # EN: "last paragraph" / "first paragraph" / "second paragraph" / "paragraph 2"
        mo = re.match(rf"^(?:the\s+)?(\w+)\s+{en_noun}$", low)
        if mo:
            tok = mo.group(1)
            if tok == "last":
                return {"mode": unit, "last_n": 1}
            n = _parse_num_token(tok)
            if n:
                return {"mode": unit, "start": n, "end": n}
        mo2 = re.match(rf"^(?:the\s+)?{en_noun}\s+(?:number\s+)?(\w+)$", low)
        if mo2:
            tok = mo2.group(1)
            if tok == "last":
                return {"mode": unit, "last_n": 1}
            n = _parse_num_token(tok)
            if n:
                return {"mode": unit, "start": n, "end": n}
        # HE: "הפסקה הראשונה" / "פסקה ראשונה" / "פסקה 2" / "פסקה מספר 2" / "המשפט האחרון"
        mh = re.match(rf"^{he_sing}\s+(?:מספר\s+)?(\S+)$", low)
        if mh:
            tok = mh.group(1)
            if tok in ("אחרון", "אחרונה", "האחרון", "האחרונה"):
                return {"mode": unit, "last_n": 1}
            n = _parse_num_token(tok)
            if n:
                return {"mode": unit, "start": n, "end": n}

    # 5) Heading / title
    mhd = re.match(
        r"^(?:the\s+)?(?:(first|second|third|fourth|fifth|last|main)\s+)?(?:heading|title|header)(?:\s+(\w+))?$|"
        r"^ה?כותרת(?:\s+(ה?ראשית|ה?ראשונה|ה?שנייה|ה?שניה|ה?שלישית|ה?רביעית|ה?חמישית|ה?אחרונה|\d+))?$",
        low,
    )
    if mhd:
        ord_tok = mhd.group(1) or mhd.group(2) or mhd.group(3) or ""
        if ord_tok in ("last", "אחרונה", "האחרונה"):
            return {"mode": "heading", "last": True}
        idx = _parse_num_token(ord_tok) if ord_tok and ord_tok not in ("main", "ראשית", "הראשית") else 1
        return {"mode": "heading", "index": idx or 1}

    # 6) From X to Y
    mft = re.match(
        r"^(?:the\s+text\s+)?from\s+(.+?)\s+to\s+(.+)$|"
        r"^(?:ה?טקסט\s+)?מ[- ]?(.+?)\s+עד\s+(.+)$",
        target,
        re.I,
    )
    if mft:
        start_q = (mft.group(1) or mft.group(3) or "").strip("\"'״׳ ").strip()
        end_q = (mft.group(2) or mft.group(4) or "").strip("\"'״׳ ").strip()
        if start_q and end_q:
            return {"mode": "from_to", "start_query": start_q, "end_query": end_q}

    # 7) Paragraph/section/sentence about or starting with <query>
    mab = re.match(
        r"^(?:the\s+)?(paragraph|section|part|sentence|text)\s+(?:about|regarding|containing|with|starting\s+with|that\s+starts\s+with)\s+(.+)$|"
        r"^ה?(פי?סקה|קטע|חלק|משפט|טקסט)\s+(?:על|אודות|לגבי|שמכילה?|עם|שמתחילה?\s+ב[- ]?|המתחילה?\s+ב[- ]?)\s*(.+)$",
        target,
        re.I,
    )
    if mab:
        kind_raw = (mab.group(1) or mab.group(3) or "").lower()
        query = (mab.group(2) or mab.group(4) or "").strip("\"'״׳ ").strip()
        if query:
            unit = "sentence" if kind_raw in ("sentence", "משפט") else "paragraph"
            return {"mode": "about", "unit": unit, "query": query}

    # 8) Explicit phrase selection (skip obvious UI-control words like button/link/menu)
    if not re.match(r"^(?:the\s+)?(?:button|link|menu|tab|item|option|checkbox|כפתור|קישור|תפריט|לשונית)\b", low):
        return {"mode": "phrase", "query": target}
    return None


def _clean_single_line_anchor(line: str) -> str:
    """Return the longest clean single-line substring (free of U+FFFC / line breaks) suitable for
    UIA TextRange.FindText()."""
    parts = [p.strip() for p in (line or "").replace("\r", "\n").split("\n")]
    best = ""
    for part in parts:
        for seg in part.split(OBJECT_REPLACEMENT):
            seg = seg.strip()
            if len(seg) > len(best):
                best = seg
    return best


def _split_raw_paragraphs(raw_text: str, max_paragraphs: int = MAX_PARAGRAPHS) -> List[Tuple[str, str, str]]:
    """Split raw UIA document text into ``(clean_text, start_anchor, end_anchor)`` tuples where
    start_anchor and end_anchor are exact single-line substrings for ``TextRange.FindText()``."""
    if not raw_text:
        return []
    text = raw_text.replace("\r\n", "\n").replace("\r", "\n")
    raw_blocks = re.split(r"\n\s*\n+", text)
    if len(raw_blocks) == 1 and "\n" in text:
        raw_blocks = [ln for ln in text.split("\n") if ln.strip()]
    out: List[Tuple[str, str, str]] = []
    for blk in raw_blocks:
        lines = [_clean_single_line_anchor(ln) for ln in blk.split("\n")]
        lines = [ln for ln in lines if ln and any(ch.isalnum() for ch in ln)]
        if not lines:
            continue
        clean = " ".join(lines).strip()
        if not clean:
            continue
        out.append((clean, lines[0], lines[-1]))
        if len(out) >= max_paragraphs:
            break
    return out


def _split_raw_sentences(raw_text: str, max_sentences: int = 300) -> List[Tuple[str, str, str]]:
    """Split raw UIA document text into ``(clean_sentence, start_anchor, end_anchor)`` tuples."""
    paras = _split_raw_paragraphs(raw_text)
    out: List[Tuple[str, str, str]] = []
    for clean_p, p_start, p_end in paras:
        segs = [s.strip() for s in re.split(r"(?<=[.!?])\s+", clean_p) if s.strip() and any(c.isalnum() for c in s)]
        if len(segs) <= 1:
            out.append((clean_p, p_start, p_end))
        else:
            for s in segs:
                out.append((s, s, s))
        if len(out) >= max_sentences:
            break
    return out[:max_sentences]


@dataclass
class WindowSection:
    """One numbered high-level section of a focused window (Section 1, Section 2, ...).
    Remembered by WindowAssistant so Ctrl+Alt+L can read, translate, summarize, focus, describe
    images in, or jump to editable fields inside any section by number."""

    index: int
    title: str
    kind: str  # popup_menu, menu, toolbar, tabs, tree, list, document, editor, form, images, status
    position: str = "center"
    rect: Rect = (0, 0, 0, 0)
    text: str = ""
    items: List[str] = field(default_factory=list)
    selected: str = ""
    controls: List[WindowControl] = field(default_factory=list)
    images: List[WindowImage] = field(default_factory=list)

    def readable_text(self) -> str:
        """Exact speakable text of this section (behaves like selected text when read aloud)."""
        if self.text.strip():
            return self.text.strip()
        if self.items:
            return ", ".join(self.items)
        if self.controls:
            parts = []
            for c in self.controls:
                desc = c.name or c.kind
                if c.checked is not None:
                    desc += " (checked)" if c.checked else " (unchecked)"
                elif c.value:
                    desc += f": {c.value}"
                parts.append(desc)
            return ", ".join(parts)
        return self.title

    def high_level_sentence(self, app_name: str = "", title_note: str = "", include_app: bool = False) -> str:
        prefix = f"Section {self.index}: "
        app_lead = f"{app_name}{title_note} " if (include_app and app_name) else ""
        loc = f"on the {self.position}" if self.position in ("left", "right") else (
            "in the center" if self.position == "center" else f"at the {self.position}"
        )
        if self.kind in ("document", "editor"):
            paras = split_paragraphs(self.text) if self.text else []
            n_p = len(paras)
            bits = [f"{app_lead}{self.title} ({loc})"] if app_lead else [f"{self.title} {loc}"]
            if n_p:
                bits.append(f"containing {n_p} paragraph{'s' if n_p != 1 else ''} of text")
            editable_fields = [c for c in self.controls if c.kind in ("input", "checkbox", "radio", "combobox")]
            if editable_fields:
                f_names = ", ".join(c.name or c.kind for c in editable_fields[:8])
                bits.append(f"with {len(editable_fields)} form field{'s' if len(editable_fields) != 1 else ''}: {f_names}")
            btns = [c for c in self.controls if c.kind == "button" and c.enabled]
            if btns:
                bits.append(f". Clickable buttons: {', '.join(b.name for b in btns[:8])}")
            links = [c for c in self.controls if c.kind == "link"]
            if links:
                bits.append(f". Clickable links: {', '.join(l.name for l in links[:6])}")
            if self.images:
                n_i = len(self.images)
                bits.append(f"and {n_i} visible image{'s' if n_i != 1 else ''}")
            return prefix + " ".join(bits).strip() + "."
        if self.kind == "form":
            fields = [c for c in self.controls if c.kind in ("input", "checkbox", "radio", "combobox")]
            btns = [c for c in self.controls if c.kind == "button" and c.enabled]
            links = [c for c in self.controls if c.kind == "link"]
            bits = []
            if fields:
                names = ", ".join(f.name or f.kind for f in fields[:8])
                bits.append(f"{app_lead}form {loc} with {len(fields)} form field{'s' if len(fields) != 1 else ''}: {names}")
            elif btns:
                bits.append(f"{app_lead}controls {loc}")
            if btns:
                bits.append(f"clickable buttons: {', '.join(b.name for b in btns[:8])}")
            if links:
                bits.append(f"clickable links: {', '.join(l.name for l in links[:6])}")
            return prefix + ("; ".join(bits) if bits else f"{app_lead}{self.title} {loc}") + "."
        if self.kind == "images":
            n_i = len(self.images)
            locs = ", ".join(f"image {im.index} at the {im.position}" for im in self.images[:3])
            return prefix + f"{app_lead}{n_i} visible image{'s' if n_i != 1 else ''}" + (f" ({locs})" if locs else "") + "."
        phrase = f"{app_lead}{self.title} {loc}"
        if self.items:
            phrase += f" with {len(self.items)} item{'s' if len(self.items) != 1 else ''}"
        if self.selected:
            phrase += f", and {self.selected} is selected"
        if self.images:
            n_i = len(self.images)
            phrase += f", with {n_i} visible image{'s' if n_i != 1 else ''}"
        return prefix + phrase + "."


@dataclass
class EditFocusContext:
    """Keyboard-focus state for dictation and form navigation (strictly caret/focus based)."""

    hwnd: int
    is_editable: bool
    has_selection: bool = False
    selected_text: str = ""
    control_name: str = ""
    current_value: str = ""
    rect: Rect = (0, 0, 0, 0)
    index: int = 0
    total: int = 0
    prev_char: Optional[str] = None
    process_name: str = ""


def _point_in_rect(pt: Tuple[int, int], r: Rect, pad: int = 12) -> bool:
    if width(r) <= 0 or height(r) <= 0:
        return False
    return (r[0] - pad) <= pt[0] <= (r[2] + pad) and (r[1] - pad) <= pt[1] <= (r[3] + pad)


@dataclass
class WindowSnapshot:
    """Everything known locally about one focused window."""

    hwnd: int
    process_name: str
    app_name: str
    title: str
    rect: Rect = (0, 0, 0, 0)
    regions: List[WindowRegion] = field(default_factory=list)
    paragraphs: List[str] = field(default_factory=list)
    images: List[WindowImage] = field(default_factory=list)
    screenshot: Optional[bytes] = None
    controls: List[WindowControl] = field(default_factory=list)

    @property
    def full_text(self) -> str:
        return "\n\n".join(self.paragraphs)

    def has_content(self) -> bool:
        return bool(self.title or self.regions or self.paragraphs or self.images or self.controls or self.screenshot)

    def clickable_buttons(self) -> List[WindowControl]:
        return [
            c for c in self.controls
            if c.kind == "button" and c.name and c.name.strip().lower() not in _WINDOW_CHROME_BUTTONS
        ]

    def clickable_links(self) -> List[WindowControl]:
        return [c for c in self.controls if c.kind == "link" and c.name]

    def form_fields(self) -> List[WindowControl]:
        return [c for c in self.controls if c.kind in ("input", "checkbox", "radio", "combobox")]

    def build_sections(self) -> List[WindowSection]:
        """Build deterministic, ordered numbered sections (Section 1, Section 2, ...) covering
        all regions, text, forms/buttons/links, and visible images of this focused window."""
        sections: List[WindowSection] = []
        used_doc_text = False
        assigned_images: set = set()

        def attach_images_for(r: Rect) -> List[WindowImage]:
            out: List[WindowImage] = []
            if width(r) <= 0 or height(r) <= 0:
                return out
            for im in self.images:
                if im.index in assigned_images:
                    continue
                cx = (im.rect[0] + im.rect[2]) // 2
                cy = (im.rect[1] + im.rect[3]) // 2
                if _point_in_rect((cx, cy), r, pad=16):
                    out.append(im)
                    assigned_images.add(im.index)
            return out

        def controls_inside(r: Rect) -> List[WindowControl]:
            if width(r) <= 0 or height(r) <= 0:
                return []
            out: List[WindowControl] = []
            for c in self.controls:
                if c.kind in ("input", "checkbox", "radio", "combobox", "button", "link"):
                    if c.kind == "button" and c.name.strip().lower() in _WINDOW_CHROME_BUTTONS:
                        continue
                    cx = (c.rect[0] + c.rect[2]) // 2
                    cy = (c.rect[1] + c.rect[3]) // 2
                    if _point_in_rect((cx, cy), r, pad=10):
                        out.append(c)
            return out

        # Single simple text editor/document with no menus/lists (e.g. Notepad)
        non_doc_regions = [r for r in self.regions if r.kind not in ("document", "editor")]
        if self.paragraphs and not non_doc_regions:
            doc_reg = next((r for r in self.regions if r.kind in ("document", "editor")), None)
            sec_rect = doc_reg.rect if (doc_reg and width(doc_reg.rect) > 0) else self.rect
            sec_kind = doc_reg.kind if doc_reg else "editor"
            sec_title = doc_reg.spoken_label(self.app_name) if doc_reg else (self.app_name or "document area")
            sec_imgs = list(self.images)
            assigned_images.update(im.index for im in sec_imgs)
            sections.append(
                WindowSection(
                    index=1,
                    title=sec_title,
                    kind=sec_kind,
                    position=doc_reg.position if doc_reg else "center",
                    rect=sec_rect,
                    text=self.full_text,
                    controls=self.form_fields() + self.clickable_buttons() + self.clickable_links(),
                    images=sec_imgs,
                )
            )
            return sections

        # General multi-region window: preserve logical reading order (popup_menu first, then regions)
        for reg in self.regions[:10]:
            label = reg.spoken_label(self.app_name)
            sec_text = ""
            sec_ctrls: List[WindowControl] = []
            if reg.kind in ("document", "editor") and self.paragraphs and not used_doc_text:
                sec_text = self.full_text
                used_doc_text = True
                sec_ctrls = controls_inside(reg.rect)
            elif reg.items:
                sec_text = ", ".join(reg.items)
            sec_imgs = attach_images_for(reg.rect)
            sections.append(
                WindowSection(
                    index=len(sections) + 1,
                    title=label,
                    kind=reg.kind,
                    position=reg.position,
                    rect=reg.rect,
                    text=sec_text,
                    items=list(reg.items),
                    selected=reg.selected,
                    controls=sec_ctrls,
                    images=sec_imgs,
                )
            )

        # If paragraphs exist but no document/editor region captured them, add a main text section
        if self.paragraphs and not used_doc_text:
            sections.append(
                WindowSection(
                    index=len(sections) + 1,
                    title="main text",
                    kind="document",
                    position="center",
                    rect=self.rect,
                    text=self.full_text,
                    images=attach_images_for(self.rect),
                )
            )

        # Unattached form fields / clickable buttons / links -> form/controls section
        attached_ctrl_ids = {id(c) for s in sections for c in s.controls}
        rem_fields = [c for c in self.form_fields() if id(c) not in attached_ctrl_ids]
        rem_btns = [c for c in self.clickable_buttons() if c.enabled and id(c) not in attached_ctrl_ids]
        rem_links = [c for c in self.clickable_links() if id(c) not in attached_ctrl_ids]
        # Avoid creating a redundant controls section for buttons already represented in a toolbar region
        toolbar_items = {it.lower() for s in sections if s.kind in ("toolbar", "menu", "popup_menu") for it in s.items}
        rem_btns = [b for b in rem_btns if b.name.lower() not in toolbar_items]
        if rem_fields or (rem_btns and not any(s.kind == "form" for s in sections)) or (rem_links and not sections):
            all_rem = rem_fields + rem_btns + rem_links
            r0 = all_rem[0].rect if all_rem else self.rect
            pos = all_rem[0].position if all_rem else "center"
            sections.append(
                WindowSection(
                    index=len(sections) + 1,
                    title="form" if rem_fields else "controls",
                    kind="form",
                    position=pos,
                    rect=r0 if width(r0) > 0 else self.rect,
                    controls=all_rem,
                )
            )

        # Any remaining images not inside a section's bounding box -> attach to doc/center or own section
        rem_imgs = [im for im in self.images if im.index not in assigned_images]
        if rem_imgs:
            doc_secs = [s for s in sections if s.kind in ("document", "editor")]
            if doc_secs and all(width(im.rect) == 0 for im in rem_imgs):
                doc_secs[0].images.extend(rem_imgs)
            else:
                sections.append(
                    WindowSection(
                        index=len(sections) + 1,
                        title="visible images",
                        kind="images",
                        position=rem_imgs[0].position,
                        rect=rem_imgs[0].rect,
                        images=rem_imgs,
                    )
                )

        if not sections:
            sections.append(
                WindowSection(
                    index=1,
                    title=self.app_name or self.title or "window",
                    kind="document",
                    position="center",
                    rect=self.rect,
                    text=self.full_text or self.title,
                    images=list(self.images),
                )
            )

        for idx, sec in enumerate(sections, 1):
            sec.index = idx
        return sections

    def summary_context(self, max_chars: int = 6000) -> str:
        """Structured, strictly focused-window facts for LLM prompts (Ctrl+Alt+D and Ctrl+Alt+L)."""
        lines = [
            f"Application: {self.app_name} ({self.process_name or 'unknown'})",
            f"Window title: {self.title or '(untitled)'}",
        ]
        sections = self.build_sections()
        if sections:
            lines.append(f"Numbered sections in this focused window ({len(sections)} total):")
            for sec in sections:
                bits = [f"Section {sec.index} [{sec.position}] {sec.title} ({sec.kind})"]
                if sec.selected:
                    bits.append(f"selected='{sec.selected}'")
                if sec.items:
                    shown = ", ".join(f"{i}. {it}" for i, it in enumerate(sec.items[:20], 1))
                    extra = f" (+{len(sec.items) - 20} more)" if len(sec.items) > 20 else ""
                    bits.append(f"items ({len(sec.items)}): {shown}{extra}")
                elif sec.text:
                    paras = split_paragraphs(sec.text)
                    bits.append(f"paragraphs ({len(paras)}): {sec.text[:180]}")
                if sec.controls:
                    f_names = [c.name or c.kind for c in sec.controls if c.kind in ("input", "checkbox", "radio", "combobox")]
                    b_names = [c.name for c in sec.controls if c.kind == "button" and c.enabled]
                    if f_names:
                        bits.append(f"form fields: {', '.join(f_names[:8])}")
                    if b_names:
                        bits.append(f"buttons: {', '.join(b_names[:8])}")
                if sec.images:
                    bits.append(f"images ({len(sec.images)}): {', '.join(im.name or f'Image {im.index}' for im in sec.images[:4])}")
                lines.append("  - " + "; ".join(bits))
        if self.regions:
            lines.append("Named areas in this focused window:")
            for r in self.regions[:16]:
                spoken = r.spoken_label(self.app_name)
                raw = f" [{r.name}]" if r.name and r.name.lower() not in spoken.lower() else ""
                bits = [f"- [{r.position}] {spoken}{raw}"]
                if r.selected:
                    bits.append(f"selected='{r.selected}'")
                if r.items:
                    shown = ", ".join(f"{i}. {it}" for i, it in enumerate(r.items[:25], 1))
                    extra = f" (+{len(r.items) - 25} more)" if len(r.items) > 25 else ""
                    bits.append(f"items ({len(r.items)}): {shown}{extra}")
                lines.append("  " + "; ".join(bits))
        fields = self.form_fields()
        if fields:
            lines.append(f"Form fields ({len(fields)} total):")
            for idx, f in enumerate(fields[:20], 1):
                state = ""
                if f.checked is not None:
                    state = " [checked]" if f.checked else " [unchecked]"
                elif f.value:
                    val = f.value if len(f.value) <= 60 else f.value[:57] + "..."
                    state = f" = '{val}'"
                lines.append(f"  {idx}. [{f.position}] {f.name or f.kind} ({f.kind}){state}")
        buttons = self.clickable_buttons()
        if buttons:
            shown_btns = ", ".join(
                f"{b.name} [{b.position}]" + (" (disabled)" if not b.enabled else "")
                for b in buttons[:20]
            )
            lines.append(f"Clickable buttons ({len(buttons)} total): {shown_btns}")
        links = self.clickable_links()
        if links:
            shown_links = ", ".join(f"{i}. {l.name}" for i, l in enumerate(links[:20], 1))
            lines.append(f"Clickable links ({len(links)} total): {shown_links}")
        if self.paragraphs:
            lines.append(f"Text paragraphs ({len(self.paragraphs)} total):")
            for idx, p in enumerate(self.paragraphs[:20], 1):
                snippet = p if len(p) <= 240 else p[:237] + "..."
                lines.append(f"  Paragraph {idx}: {snippet}")
            if len(self.paragraphs) > 20:
                lines.append(f"  ... ({len(self.paragraphs) - 20} more paragraphs)")
        if self.images:
            lines.append(f"Visible images ({len(self.images)} total):")
            for im in self.images:
                alt = f" '{im.name}'" if im.name else ""
                lines.append(f"  Image {im.index} [{im.position}]{alt} ({width(im.rect)}x{height(im.rect)} px)")
        text = "\n".join(lines)
        return text[:max_chars]

    def fallback_overview(self, sections: Optional[List[WindowSection]] = None) -> str:
        """High-level numbered spoken description in English built purely from UIA (when Qwen3.5-4B
        is not installed). Always starts with 'Section 1:' so Ctrl+Alt+L can reference any section
        by number ('read section 1', 'translate section 2', 'describe images in section 3', etc.)."""
        secs = sections if sections is not None else self.build_sections()
        title_note = f", titled {self.title}" if self.title and self.app_name.lower() not in self.title.lower() else ""
        parts: List[str] = []
        for idx, sec in enumerate(secs):
            parts.append(sec.high_level_sentence(self.app_name, title_note=title_note, include_app=(idx == 0)))
        return " ".join(parts)


class WindowInspector:
    """Captures a ``WindowSnapshot`` of the currently focused window via Win32 + UI Automation."""

    def __init__(
        self,
        backend: Optional[UiaBackend] = None,
        foreground_info: Optional[Callable[[], Tuple[int, str, str, str]]] = None,
        capture: Callable[[int, Rect], Optional[bytes]] = capture_rect,
        window_rect_of: Callable[[int], Optional[Rect]] = window_rect,
        monitors: Callable[[], List[Rect]] = monitor_rects,
        available: Callable[[], bool] = comtypes_available,
        cursor_pos_fn: Optional[Callable[[], Tuple[int, int]]] = None,
    ):
        self._backend = backend
        self._foreground_info = foreground_info
        self._capture = capture
        self._window_rect = window_rect_of
        self._monitors = monitors
        self._available = available
        self._cursor_pos_fn = cursor_pos_fn
        self._last_edit_index: dict = {}

    @property
    def backend(self) -> UiaBackend:
        if self._backend is None:
            self._backend = UiaBackend()
        return self._backend

    def available(self) -> bool:
        return self._backend is not None or self._available()

    def _get_foreground(self) -> Tuple[int, str, str, str]:
        if self._foreground_info is not None:
            return self._foreground_info()
        from src.text_capturer import TextCapturer

        cap = TextCapturer()
        hwnd, cls, title = cap.get_foreground_window_info()
        proc = cap.get_foreground_process_name(hwnd) if hwnd else ""
        return hwnd or 0, cls or "", title or "", proc or ""

    def inspect_focused(self, include_screenshot: bool = True) -> Optional[WindowSnapshot]:
        """Inspect only the currently focused foreground window. Never raises."""
        try:
            hwnd, _, title, proc = self._get_foreground()
        except Exception as e:
            logging.warning(f"Focused window lookup failed: {e!r}")
            return None
        if not hwnd:
            return None
        return self.inspect_window(hwnd, title=title, process_name=proc, include_screenshot=include_screenshot)

    def inspect_open_popups(self, hwnd: int) -> List[WindowRegion]:
        """Lightweight lookup of currently open popup/context menus for ``hwnd`` (topmost first).
        Used by multi-step voice actions such as right-click -> Open with -> <app>."""
        if not hwnd or not self.available():
            return []
        try:
            with per_monitor_dpi():
                win_r = self._window_rect(hwnd) or (0, 0, 0, 0)
                uia, UIA = self.backend._client()
                top = uia.ElementFromHandle(hwnd)
                walker = uia.RawViewWalker
                if not hasattr(walker, "GetFirstChildElement") or not hasattr(walker, "GetNextSiblingElement"):
                    return []
                return self._collect_open_popup_menus(hwnd, top, win_r, uia, walker, UIA)
        except Exception as e:
            logging.debug(f"Open popup menu inspection failed: {e!r}")
            return []

    def inspect_window(self, hwnd: int, title: str = "", process_name: str = "",
                       include_screenshot: bool = True) -> WindowSnapshot:
        app_name = friendly_app_name(process_name, title)
        win_r: Rect = (0, 0, 0, 0)
        screenshot: Optional[bytes] = None
        regions: List[WindowRegion] = []
        paragraphs: List[str] = []
        images: List[WindowImage] = []
        controls: List[WindowControl] = []

        try:
            with per_monitor_dpi():
                win_r = self._window_rect(hwnd) or (0, 0, 0, 0)
                if self.available():
                    regions, paragraphs, images, controls = self._inspect_uia(hwnd, win_r)
                if include_screenshot and width(win_r) >= MIN_EDGE and height(win_r) >= MIN_EDGE:
                    vis = visible_rect(win_r, None, self._monitors(), min_fraction=0.1) or win_r
                    has_popup = any(r.kind == "popup_menu" for r in regions)
                    try:
                        # PrintWindow(hwnd) omits floating popup windows (#32768, WinUI3
                        # PopupWindowSiteBridge); when a popup menu is open, capture the composited
                        # screen pixels of the focused window rect (hwnd=0) so the menu is visible.
                        if has_popup:
                            screenshot = self._capture(0, vis) or self._capture(hwnd, vis)
                        else:
                            screenshot = self._capture(hwnd, vis)
                    except Exception as e:
                        logging.info(f"Window screenshot capture failed: {e!r}")
        except Exception as e:
            logging.info(f"Window inspection failed: {e!r}")

        return WindowSnapshot(
            hwnd=hwnd,
            process_name=process_name,
            app_name=app_name,
            title=title,
            rect=win_r,
            regions=regions,
            paragraphs=paragraphs,
            images=images,
            screenshot=screenshot,
            controls=controls,
        )

    # ------------------------------------------------------------------ UIA walk
    @staticmethod
    def _clean(s: Optional[str]) -> str:
        return " ".join((s or "").replace(OBJECT_REPLACEMENT, " ").split()).strip()

    @staticmethod
    def _is_selected(el, UIA) -> bool:
        try:
            p = el.GetCurrentPattern(UIA_SELECTION_ITEM_PATTERN)
            if not p:
                return False
            iface = getattr(UIA, "IUIAutomationSelectionItemPattern", None)
            sp = p.QueryInterface(iface) if iface is not None and hasattr(p, "QueryInterface") else p
            return bool(getattr(sp, "CurrentIsSelected", False))
        except Exception:
            return False

    def _extract_text_pattern_only(self, el, UIA, prefer_visible: bool = False) -> str:
        """Read text strictly from UIA TextPattern (preferring visible viewport ranges for
        large terminal buffers like Windows Terminal's TermControl)."""
        try:
            p = el.GetCurrentPattern(UIA_TEXT_PATTERN)
            if not p:
                return ""
            iface = getattr(UIA, "IUIAutomationTextPattern", None)
            tp = p.QueryInterface(iface) if iface is not None and hasattr(p, "QueryInterface") else p
            if prefer_visible:
                try:
                    vis = tp.GetVisibleRanges()
                    n = int(getattr(vis, "Length", 0) or 0)
                    parts = []
                    for i in range(n):
                        t = vis.GetElement(i).GetText(MAX_DOC_CHARS) or ""
                        if t.strip():
                            parts.append(t)
                    joined = "\n".join(parts)
                    if joined.strip():
                        return joined
                except Exception:
                    pass
            rng = getattr(tp, "DocumentRange", None)
            if rng is not None:
                txt = rng.GetText(MAX_DOC_CHARS) or ""
                if txt.strip():
                    return txt
        except Exception:
            pass
        return ""

    def _extract_text_of(self, el, UIA) -> str:
        txt = self._extract_text_pattern_only(el, UIA, prefer_visible=False)
        if txt:
            return txt
        try:
            p = el.GetCurrentPattern(UIA_VALUE_PATTERN)
            if p:
                iface = getattr(UIA, "IUIAutomationValuePattern", None)
                vp = p.QueryInterface(iface) if iface is not None and hasattr(p, "QueryInterface") else p
                txt = getattr(vp, "CurrentValue", "") or ""
                if txt.strip():
                    return txt
        except Exception:
            pass
        return ""

    def _first_child_label(self, node, walker) -> str:
        """Fallback label for a DataItem/ListItem whose own Name is empty (e.g. first cell)."""
        try:
            sub = walker.GetFirstChildElement(node)
        except Exception:
            return ""
        checked = 0
        while sub and checked < 6:
            checked += 1
            try:
                lbl = self._clean(getattr(sub, "CurrentName", ""))
            except Exception:
                lbl = ""
            if lbl:
                return lbl
            try:
                sub = walker.GetNextSiblingElement(sub)
            except Exception:
                break
        return ""

    @staticmethod
    def _is_enabled(el) -> bool:
        try:
            val = getattr(el, "CurrentIsEnabled", True)
            return bool(val) if val is not None else True
        except Exception:
            return True

    @staticmethod
    def _toggle_state(el, UIA) -> Optional[bool]:
        try:
            p = el.GetCurrentPattern(UIA_TOGGLE_PATTERN)
            if not p:
                return None
            iface = getattr(UIA, "IUIAutomationTogglePattern", None)
            tp = p.QueryInterface(iface) if iface is not None and hasattr(p, "QueryInterface") else p
            st = getattr(tp, "CurrentToggleState", None)
            return None if st is None else bool(int(st) == 1)
        except Exception:
            return None

    def _collect_container_items(
        self,
        root,
        walker,
        UIA,
        item_types: Tuple[int, ...],
        recurse_items: bool = False,
        max_depth: Optional[int] = None,
    ) -> Tuple[List[str], str, List[Rect]]:
        if not hasattr(walker, "GetFirstChildElement") or not hasattr(walker, "GetNextSiblingElement"):
            return [], "", []
        items: List[str] = []
        rects: List[Rect] = []
        selected = ""
        visited = 0
        depth_limit = max_depth if max_depth is not None else (10 if recurse_items else 4)
        max_visit = 500 if (recurse_items or depth_limit >= 10) else 250

        def walk(node, depth: int):
            nonlocal selected, visited
            if depth > depth_limit or visited >= max_visit or len(items) >= MAX_REGION_ITEMS:
                return
            try:
                child = walker.GetFirstChildElement(node)
            except Exception:
                return
            while child and visited < max_visit and len(items) < MAX_REGION_ITEMS:
                visited += 1
                try:
                    offscreen = bool(child.CurrentIsOffscreen)
                    ctype = child.CurrentControlType
                    name = self._clean(getattr(child, "CurrentName", ""))
                except Exception:
                    offscreen, ctype, name = False, 0, ""
                if ctype in item_types:
                    if not offscreen:
                        label = name or self._first_child_label(child, walker)
                        if label:
                            try:
                                r = self.backend._rect(child)
                            except Exception:
                                r = (0, 0, 0, 0)
                            items.append(label)
                            rects.append(r)
                            if not selected and self._is_selected(child, UIA):
                                selected = label
                    if recurse_items:
                        # TreeItems (e.g. File Explorer Navigation Pane) nest visible child
                        # TreeItems inside parent TreeItems (even if a parent scrolled off-screen).
                        walk(child, depth + 1)
                elif not offscreen or recurse_items:
                    walk(child, depth + 1)
                try:
                    child = walker.GetNextSiblingElement(child)
                except Exception:
                    break

        walk(root, 1)
        return items, selected, rects

    @staticmethod
    def _clean_menu_label(raw: str) -> str:
        """Strip Win32 '&' hotkey markers and make tab-separated shortcut labels speakable."""
        if not raw:
            return ""
        # Preserve literal '&&' while removing single '&' mnemonic markers
        s = raw.replace("&&", "\x00").replace("&", "").replace("\x00", "&")
        if "\t" in s:
            left, right = s.split("\t", 1)
            s = left.strip() if not right.strip() else f"{left.strip()} ({right.strip()})"
        return " ".join(s.split()).strip()

    def _read_win32_popup_menu_items(self, popup_hwnd: int) -> List[str]:
        """Fallback Win32 HMENU reader for classic '#32768' popup menus (e.g. Notepad++)."""
        try:
            import ctypes
            import ctypes.wintypes as wt

            user32 = ctypes.windll.user32
            send_timeout = user32.SendMessageTimeoutW
            send_timeout.argtypes = [
                wt.HWND, wt.UINT, ctypes.c_size_t, ctypes.c_void_p,
                wt.UINT, wt.UINT, ctypes.POINTER(ctypes.c_size_t),
            ]
            send_timeout.restype = wt.LPARAM
            MN_GETHMENU = 0x01E1
            SMTO_ABORTIFHUNG = 0x0002
            result = ctypes.c_size_t(0)
            ok = send_timeout(
                wt.HWND(popup_hwnd),
                wt.UINT(MN_GETHMENU),
                0,
                None,
                wt.UINT(SMTO_ABORTIFHUNG),
                wt.UINT(200),
                ctypes.byref(result),
            )
            hmenu = result.value
            if not ok or not hmenu:
                return []
            count = int(user32.GetMenuItemCount(wt.HMENU(hmenu)))
            if count <= 0:
                return []
            MF_BYPOSITION = 0x00000400
            items: List[str] = []
            buf = ctypes.create_unicode_buffer(256)
            for i in range(min(count, MAX_REGION_ITEMS)):
                n = user32.GetMenuStringW(wt.HMENU(hmenu), i, buf, len(buf), MF_BYPOSITION)
                if n > 0:
                    lbl = self._clean_menu_label(buf.value)
                    if lbl:
                        items.append(lbl)
            return items
        except Exception:
            return []

    def _collect_menu_items_deep(self, root, uia, walker, UIA) -> Tuple[List[str], str, List[Rect]]:
        """Collect all visible menu items (with bounding rects) inside a popup menu or WinUI3
        PopupWindowSiteBridge regardless of nesting depth (FindAll subtree first, deep walker fallback)."""
        items: List[str] = []
        rects: List[Rect] = []
        selected = ""
        if hasattr(uia, "CreatePropertyCondition") and hasattr(root, "FindAll"):
            try:
                cond = uia.CreatePropertyCondition(UIA_CONTROL_TYPE_PROP, UIA_MENU_ITEM)
                found = root.FindAll(UIA_TREE_SCOPE_SUBTREE, cond)
                count = int(getattr(found, "Length", 0) or 0)
                for i in range(min(count, MAX_REGION_ITEMS * 2)):
                    el = found.GetElement(i)
                    try:
                        if bool(el.CurrentIsOffscreen):
                            continue
                        raw_name = getattr(el, "CurrentName", "") or ""
                        lbl = self._clean_menu_label(raw_name) or self._clean_menu_label(
                            self._first_child_label(el, walker)
                        )
                        r = self.backend._rect(el)
                    except Exception:
                        lbl, r = "", (0, 0, 0, 0)
                    if lbl:
                        items.append(lbl)
                        rects.append(r)
                        if not selected and self._is_selected(el, UIA):
                            selected = lbl
                        if len(items) >= MAX_REGION_ITEMS:
                            break
            except Exception:
                items, rects = [], []
        if not items:
            raw_items, raw_sel, raw_rects = self._collect_container_items(
                root,
                walker,
                UIA,
                (UIA_MENU_ITEM, UIA_BUTTON, UIA_LIST_ITEM),
                max_depth=12,
            )
            for it, rc in zip(raw_items, raw_rects):
                cl = self._clean_menu_label(it)
                if cl:
                    items.append(cl)
                    rects.append(rc)
            selected = self._clean_menu_label(raw_sel) if raw_sel else ""
        return items, selected, rects

    def _collect_open_popup_menus(self, hwnd: int, top, win_r: Rect, uia, walker, UIA) -> List[WindowRegion]:
        """Detect currently open popup / dropdown / submenu overlays belonging to the focused
        window's process across Win32 ('#32768'), WinUI 3 ('PopupWindowSiteBridge' / MenuFlyout),
        XAML/WPF, and Chromium/Electron apps."""
        if self._foreground_info is not None:
            # Unit tests inject fake foreground_info / FakeUia and should never touch real Win32 windows
            return []

        popups: List[WindowRegion] = []
        seen_keys = set()

        def add_popup(items: List[str], item_rects: List[Rect], name: str, sel: str, rect: Rect, source: str) -> None:
            clean: List[str] = []
            clean_rects: List[Rect] = []
            for idx_it, it in enumerate(items):
                cl = self._clean_menu_label(it)
                if cl:
                    clean.append(cl)
                    clean_rects.append(item_rects[idx_it] if idx_it < len(item_rects) else (0, 0, 0, 0))
            if not clean:
                return
            key = tuple(clean)
            if key in seen_keys:
                return
            seen_keys.add(key)
            pos = spatial_position(rect, win_r) if width(rect) > 0 and height(rect) > 0 else "top"
            popups.append(
                WindowRegion(
                    kind="popup_menu",
                    position=pos,
                    name=name or "Open Menu",
                    items=clean,
                    selected=self._clean_menu_label(sel) if sel else "",
                    rect=rect,
                    item_rects=clean_rects,
                )
            )
            logging.info(f"Detected open popup menu ({len(clean)} items via {source}): {clean[:6]}")

        target_pid = 0
        try:
            import ctypes
            import win32con
            import win32gui
            import win32process

            _, target_pid = win32process.GetWindowThreadProcessId(hwnd)
            candidates: List[Tuple[int, str]] = []
            if target_pid:
                def cb(h, _):
                    if h == hwnd or not win32gui.IsWindowVisible(h):
                        return True
                    try:
                        _, pid = win32process.GetWindowThreadProcessId(h)
                    except Exception:
                        return True
                    if pid != target_pid:
                        return True
                    try:
                        cls = win32gui.GetClassName(h) or ""
                    except Exception:
                        cls = ""
                    cls_low = cls.lower()
                    owner = win32gui.GetWindow(h, win32con.GW_OWNER)
                    owner_root = ctypes.windll.user32.GetAncestor(owner, 2) if owner else 0
                    is_win32_menu = cls == "#32768"
                    is_popup_class = any(
                        k in cls_low for k in ("popup", "menu", "dropdown", "flyout", "net ui tool window")
                    )
                    is_owned_by_focused = owner == hwnd or owner_root == hwnd
                    if is_win32_menu or is_popup_class or is_owned_by_focused:
                        candidates.append((h, cls))
                    return True

                win32gui.EnumWindows(cb, None)

            # 1) Visible floating popup windows of the focused process (Z-order: topmost first)
            for ph, cls in candidates[:6]:
                items: List[str] = []
                item_rects: List[Rect] = []
                sel = ""
                name = ""
                r: Rect = (0, 0, 0, 0)
                try:
                    pel = uia.ElementFromHandle(ph)
                    if pel:
                        name = self._clean(getattr(pel, "CurrentName", ""))
                        r = self.backend._rect(pel)
                        items, sel, item_rects = self._collect_menu_items_deep(pel, uia, walker, UIA)
                except Exception:
                    pass
                if not items and cls == "#32768":
                    items = self._read_win32_popup_menu_items(ph)
                    item_rects = [(0, 0, 0, 0)] * len(items)
                if items:
                    if width(r) == 0 or height(r) == 0:
                        try:
                            r = self._window_rect(ph) or (0, 0, 0, 0)
                        except Exception:
                            pass
                    add_popup(items, item_rects, name if name and name != "Pop-upHost" else "Open Menu", sel, r, f"window:{cls}")
        except Exception:
            pass

        # 2) Any visible UIA_MENU (50009) anywhere inside the focused window subtree (catches
        #    MenuFlyout / dropdown menus nested inside MenuBarItem or XAML/Electron containers)
        if top is not None and hasattr(uia, "CreatePropertyCondition") and hasattr(top, "FindAll"):
            try:
                menu_cond = uia.CreatePropertyCondition(UIA_CONTROL_TYPE_PROP, UIA_MENU)
                menus = top.FindAll(UIA_TREE_SCOPE_SUBTREE, menu_cond)
                mcount = int(getattr(menus, "Length", 0) or 0)
                for i in range(min(mcount, 4)):
                    mel = menus.GetElement(i)
                    try:
                        if bool(mel.CurrentIsOffscreen):
                            continue
                        mname = self._clean(getattr(mel, "CurrentName", ""))
                        mr = self.backend._rect(mel)
                    except Exception:
                        mname, mr = "", (0, 0, 0, 0)
                    mitems, msel, mrects = self._collect_menu_items_deep(mel, uia, walker, UIA)
                    if mitems:
                        add_popup(mitems, mrects, mname or "Open Menu", msel, mr, "subtree:UIA_MENU")
            except Exception:
                pass

        # 3) Currently focused UIA element inside a UIA_MENU (or MenuItem inside a non-MenuBar popup)
        if hasattr(uia, "GetFocusedElement") and hasattr(walker, "GetParentElement"):
            try:
                cur = uia.GetFocusedElement()
                started_on_menu_item = False
                try:
                    started_on_menu_item = cur is not None and cur.CurrentControlType == UIA_MENU_ITEM
                except Exception:
                    started_on_menu_item = False
                menu_item_parent = None
                for hop in range(7):
                    if not cur:
                        break
                    try:
                        ctype = cur.CurrentControlType
                        cpid = int(getattr(cur, "CurrentProcessId", 0) or 0)
                        off = bool(cur.CurrentIsOffscreen)
                    except Exception:
                        break
                    if ctype == UIA_MENU_BAR:
                        break  # focused on top menu bar, not an open dropdown submenu
                    if ctype == UIA_MENU and not off and (not target_pid or cpid == target_pid):
                        mname = self._clean(getattr(cur, "CurrentName", ""))
                        mr = self.backend._rect(cur)
                        mitems, msel, mrects = self._collect_menu_items_deep(cur, uia, walker, UIA)
                        if mitems:
                            add_popup(mitems, mrects, mname or "Open Menu", msel, mr, "focused:UIA_MENU")
                        menu_item_parent = None
                        break
                    if started_on_menu_item and hop == 1 and not off and (not target_pid or cpid == target_pid):
                        menu_item_parent = cur
                    cur = walker.GetParentElement(cur)
                if menu_item_parent is not None and not popups:
                    mitems, msel, mrects = self._collect_menu_items_deep(menu_item_parent, uia, walker, UIA)
                    if len(mitems) >= 2:
                        mname = self._clean(getattr(menu_item_parent, "CurrentName", ""))
                        mr = self.backend._rect(menu_item_parent)
                        add_popup(mitems, mrects, mname or "Open Menu", msel, mr, "focused:menu_parent")
            except Exception:
                pass

        return popups

    def _extract_win32_editor_text(self, hwnd: int) -> Tuple[str, Rect]:
        """Fallback for Win32 custom editors (e.g. Notepad++ Scintilla) that do not expose
        UIA TextPattern/ValuePattern, using cross-process SendMessageTimeoutW(WM_GETTEXT)."""
        if self._foreground_info is not None:
            return "", (0, 0, 0, 0)
        try:
            import ctypes
            import ctypes.wintypes as wt
            import win32con
            import win32gui

            editors: List[int] = []

            def cb(h, _):
                try:
                    if win32gui.IsWindowVisible(h):
                        cls = win32gui.GetClassName(h) or ""
                        if cls in ("Scintilla", "Edit", "RICHEDIT50W", "RichEdit20W"):
                            editors.append(h)
                except Exception:
                    pass
                return True

            win32gui.EnumChildWindows(hwnd, cb, None)
            user32 = ctypes.windll.user32
            send_timeout = user32.SendMessageTimeoutW
            send_timeout.argtypes = [
                wt.HWND, wt.UINT, ctypes.c_size_t, ctypes.c_void_p,
                wt.UINT, wt.UINT, ctypes.POINTER(ctypes.c_size_t),
            ]
            send_timeout.restype = wt.LPARAM
            SMTO_ABORTIFHUNG = 0x0002
            best = ""
            best_rect: Rect = (0, 0, 0, 0)
            for eh in editors[:6]:
                try:
                    er = tuple(win32gui.GetWindowRect(eh))
                except Exception:
                    er = (0, 0, 0, 0)
                if width(best_rect) == 0 and width(er) > 0:
                    best_rect = er
                length = ctypes.c_size_t(0)
                ok = send_timeout(
                    wt.HWND(eh),
                    wt.UINT(win32con.WM_GETTEXTLENGTH),
                    0,
                    None,
                    wt.UINT(SMTO_ABORTIFHUNG),
                    wt.UINT(200),
                    ctypes.byref(length),
                )
                n = int(length.value)
                if not ok or n <= 0:
                    continue
                cap = min(n + 2, MAX_DOC_CHARS + 2)
                buf = ctypes.create_unicode_buffer(cap)
                got = ctypes.c_size_t(0)
                ok2 = send_timeout(
                    wt.HWND(eh),
                    wt.UINT(win32con.WM_GETTEXT),
                    cap,
                    ctypes.cast(buf, ctypes.c_void_p),
                    wt.UINT(SMTO_ABORTIFHUNG),
                    wt.UINT(250),
                    ctypes.byref(got),
                )
                if ok2 and len(buf.value.strip()) > len(best):
                    best = buf.value
                    if width(er) > 0:
                        best_rect = er
            return best, best_rect
        except Exception:
            return "", (0, 0, 0, 0)

    def _inspect_uia(
        self, hwnd: int, win_r: Rect
    ) -> Tuple[List[WindowRegion], List[str], List[WindowImage], List[WindowControl]]:
        uia, UIA = self.backend._client()
        top = uia.ElementFromHandle(hwnd)
        if not top:
            return [], [], [], []
        if width(win_r) == 0 or height(win_r) == 0:
            try:
                win_r = self.backend._rect(top)
            except Exception:
                pass
        walker = uia.RawViewWalker
        if not hasattr(walker, "GetFirstChildElement") or not hasattr(walker, "GetNextSiblingElement"):
            return [], [], [], []

        regions: List[WindowRegion] = self._collect_open_popup_menus(hwnd, top, win_r, uia, walker, UIA)
        seen_popup_keys = {tuple(r.items) for r in regions if r.kind == "popup_menu" and r.items}
        doc_texts: List[str] = []
        loose_texts: List[str] = []
        images: List[WindowImage] = []
        controls: List[WindowControl] = []
        visited = 0

        def add_control(ctrl: WindowControl) -> None:
            if len(controls) < MAX_WINDOW_CONTROLS:
                controls.append(ctrl)

        def add_region_controls(reg: WindowRegion) -> None:
            item_kind = {
                "popup_menu": "menu_item",
                "menu": "menu_item",
                "toolbar": "button",
                "tabs": "tab",
                "list": "list_item",
                "tree": "tree_item",
            }.get(reg.kind)
            if not item_kind:
                return
            container = "Open Menu" if reg.kind == "popup_menu" else (reg.name or reg.label())
            for idx_it, label in enumerate(reg.items):
                ir = reg.item_rects[idx_it] if idx_it < len(reg.item_rects) else reg.rect
                pos_it = spatial_position(ir, win_r) if width(ir) > 0 and height(ir) > 0 else reg.position
                add_control(WindowControl(kind=item_kind, name=label, position=pos_it, rect=ir, container=container))

        for pr in regions:
            add_region_controls(pr)

        CONTAINER_KINDS = {
            UIA_MENU_BAR: ("menu", (UIA_MENU_ITEM, UIA_BUTTON), False),
            UIA_MENU: ("popup_menu", (UIA_MENU_ITEM,), False),
            UIA_TOOLBAR: ("toolbar", (UIA_BUTTON, UIA_MENU_ITEM), False),
            UIA_TAB: ("tabs", (UIA_TAB_ITEM,), False),
            UIA_LIST: ("list", (UIA_LIST_ITEM, UIA_DATA_ITEM), False),
            UIA_DATA_GRID: ("list", (UIA_DATA_ITEM, UIA_LIST_ITEM), False),
            UIA_TABLE: ("list", (UIA_DATA_ITEM, UIA_LIST_ITEM), False),
            UIA_TREE: ("tree", (UIA_TREE_ITEM,), True),
            UIA_STATUS_BAR: ("status", (UIA_TEXT, UIA_BUTTON), False),
        }

        def walk(node, depth: int):
            nonlocal visited
            if depth > MAX_WALK_DEPTH or visited >= MAX_WALK_NODES:
                return
            try:
                child = walker.GetFirstChildElement(node)
            except Exception:
                return
            while child and visited < MAX_WALK_NODES:
                visited += 1
                try:
                    offscreen = bool(child.CurrentIsOffscreen)
                    ctype = child.CurrentControlType
                    r = self.backend._rect(child)
                    name = self._clean(getattr(child, "CurrentName", ""))
                except Exception:
                    offscreen, ctype, r, name = False, 0, (0, 0, 0, 0), ""

                if not offscreen:
                    pos = spatial_position(r, win_r)
                    if ctype in CONTAINER_KINDS:
                        kind, item_types, recurse_items = CONTAINER_KINDS[ctype]
                        items, sel, item_rects = self._collect_container_items(
                            child, walker, UIA, item_types, recurse_items=recurse_items
                        )
                        if kind == "menu" and name.lower() == "system" and items == ["System"]:
                            pass  # ignore the trivial Win32 top-left window icon menu
                        elif items or name:
                            if kind == "popup_menu":
                                clean_items: List[str] = []
                                clean_rects: List[Rect] = []
                                for it, rc in zip(items, item_rects):
                                    cl = self._clean_menu_label(it)
                                    if cl:
                                        clean_items.append(cl)
                                        clean_rects.append(rc)
                                sel = self._clean_menu_label(sel) if sel else ""
                                if clean_items and tuple(clean_items) not in seen_popup_keys:
                                    seen_popup_keys.add(tuple(clean_items))
                                    reg = WindowRegion(
                                        kind=kind, position=pos, name=name or "Open Menu",
                                        items=clean_items, selected=sel, rect=r, item_rects=clean_rects,
                                    )
                                    regions.insert(0, reg)
                                    add_region_controls(reg)
                            else:
                                reg = WindowRegion(
                                    kind=kind, position=pos, name=name, items=items,
                                    selected=sel, rect=r, item_rects=item_rects,
                                )
                                regions.append(reg)
                                add_region_controls(reg)
                    elif ctype in (UIA_DOCUMENT, UIA_EDIT):
                        txt = self._extract_text_of(child, UIA)
                        if txt:
                            doc_texts.append(txt)
                        regions.append(WindowRegion(
                            kind="editor" if ctype == UIA_EDIT else "document",
                            position=pos, name=name, rect=r,
                        ))
                        # Classify small/single-line Edit controls as form inputs and large editors as editors
                        is_multiline_editor = ctype == UIA_DOCUMENT or (height(r) >= 140 and width(r) >= 260)
                        add_control(
                            WindowControl(
                                kind="editor" if is_multiline_editor else "input",
                                name=name or ("Editor" if is_multiline_editor else "Text box"),
                                position=pos,
                                rect=r,
                                value=(txt[:120] if (txt and not is_multiline_editor) else ""),
                                enabled=self._is_enabled(child),
                            )
                        )
                        if ctype == UIA_DOCUMENT:
                            walk(child, depth + 1)  # inspect images, buttons, links, and form fields inside web/doc views
                    elif ctype in (UIA_BUTTON, UIA_SPLIT_BUTTON):
                        lbl = name or self._first_child_label(child, walker)
                        if lbl:
                            add_control(
                                WindowControl(
                                    kind="button", name=lbl, position=pos, rect=r, enabled=self._is_enabled(child)
                                )
                            )
                    elif ctype == UIA_HYPERLINK:
                        lbl = name or self._first_child_label(child, walker)
                        if lbl:
                            add_control(
                                WindowControl(
                                    kind="link", name=lbl, position=pos, rect=r, enabled=self._is_enabled(child)
                                )
                            )
                    elif ctype == UIA_CHECKBOX:
                        lbl = name or self._first_child_label(child, walker)
                        add_control(
                            WindowControl(
                                kind="checkbox",
                                name=lbl or "Checkbox",
                                position=pos,
                                rect=r,
                                enabled=self._is_enabled(child),
                                checked=self._toggle_state(child, UIA),
                            )
                        )
                    elif ctype == UIA_RADIO_BUTTON:
                        lbl = name or self._first_child_label(child, walker)
                        add_control(
                            WindowControl(
                                kind="radio",
                                name=lbl or "Option",
                                position=pos,
                                rect=r,
                                enabled=self._is_enabled(child),
                                checked=self._is_selected(child, UIA),
                            )
                        )
                    elif ctype == UIA_COMBO_BOX:
                        lbl = name or self._first_child_label(child, walker)
                        val = self._clean(self._extract_text_of(child, UIA))
                        add_control(
                            WindowControl(
                                kind="combobox",
                                name=lbl or "Dropdown",
                                position=pos,
                                rect=r,
                                value=val[:120],
                                enabled=self._is_enabled(child),
                            )
                        )
                    elif ctype == UIA_IMAGE and len(images) < MAX_WINDOW_IMAGES:
                        if width(r) >= MIN_EDGE and height(r) >= MIN_EDGE:
                            simg = ScreenImage(name=name, rect=r, offscreen=False, hwnd=hwnd,
                                               position=len(images), from_pointer=True)
                            images.append(WindowImage(index=len(images) + 1, name=name, position=pos, rect=r, screen_image=simg))
                    elif ctype == UIA_TEXT:
                        # Terminal viewports (Windows Terminal TermControl, conhost Text Area) are
                        # UIA_TEXT controls whose Name is only the tab title ('Windows PowerShell')
                        # while their actual content lives in TextPattern.
                        tp_txt = (
                            self._extract_text_pattern_only(child, UIA, prefer_visible=True)
                            if (width(r) >= 200 and height(r) >= 100)
                            else ""
                        )
                        if tp_txt:
                            doc_texts.append(tp_txt)
                            regions.append(WindowRegion(kind="document", position=pos, name=name or "Terminal", rect=r))
                        elif name:
                            loose_texts.append(name)
                    else:
                        tp_txt = (
                            self._extract_text_pattern_only(child, UIA, prefer_visible=True)
                            if (width(r) >= 200 and height(r) >= 100)
                            else ""
                        )
                        if tp_txt:
                            doc_texts.append(tp_txt)
                            regions.append(WindowRegion(kind="document", position=pos, name=name, rect=r))
                        walk(child, depth + 1)

                try:
                    child = walker.GetNextSiblingElement(child)
                except Exception:
                    break

        walk(top, 1)
        self._supplement_controls_via_findall(top, win_r, uia, walker, UIA, controls)

        if not doc_texts:
            win32_txt, win32_rect = self._extract_win32_editor_text(hwnd)
            if win32_txt:
                doc_texts.append(win32_txt)
            if width(win32_rect) > 0 and not any(c.kind == "editor" for c in controls):
                add_control(
                    WindowControl(
                        kind="editor",
                        name="Editor",
                        position=spatial_position(win32_rect, win_r),
                        rect=win32_rect,
                    )
                )

        paragraphs: List[str] = []
        if doc_texts:
            # Prefer the richest document/editor text (deduplicated)
            for dt in sorted(doc_texts, key=len, reverse=True):
                for p in split_paragraphs(dt):
                    if p not in paragraphs:
                        paragraphs.append(p)
                        if len(paragraphs) >= MAX_PARAGRAPHS:
                            break
        elif loose_texts:
            seen = set()
            for t in loose_texts:
                if t not in seen and any(ch.isalnum() for ch in t):
                    seen.add(t)
                    paragraphs.append(t)
                    if len(paragraphs) >= MAX_PARAGRAPHS:
                        break

        return regions, paragraphs, images, controls

    def _find_main_landmark_range(self, doc, tp, uia):
        """Return the UIA TextRange of the page's <main> landmark (UIA_MainLandmarkTypeId=80002)
        when present and containing real text, else None."""
        try:
            if not hasattr(uia, "CreatePropertyCondition") or not hasattr(doc, "FindAll"):
                return None
            cond = uia.CreatePropertyCondition(UIA_LANDMARK_TYPE_PROP, UIA_MAIN_LANDMARK_TYPE)
            mains = doc.FindAll(UIA_TREE_SCOPE_SUBTREE, cond)
            count = int(getattr(mains, "Length", 0) or 0)
            best_rng = None
            best_len = 0
            for i in range(min(count, 5)):
                try:
                    el = mains.GetElement(i)
                    if bool(el.CurrentIsOffscreen):
                        continue
                    rng = tp.RangeFromChild(el)
                    if rng is None:
                        continue
                    txt = (rng.GetText(400) or "").strip()
                    if len(txt) > best_len:
                        best_len = len(txt)
                        best_rng = rng
                except Exception:
                    continue
            if best_rng is not None and best_len >= 15:
                return best_rng
        except Exception:
            pass
        return None

    @staticmethod
    def _find_anchor_range(scope_range, anchor: str, backward: bool = False):
        """Find ``anchor`` inside ``scope_range`` using progressively shorter single-line probes
        so minor trailing punctuation or whitespace never causes FindText to miss."""
        cand = _clean_single_line_anchor(anchor)
        if not cand:
            return None
        probes = [cand]
        if len(cand) > 60:
            probes.append(cand[-60:].strip() if backward else cand[:60].strip())
        if len(cand) > 32:
            probes.append(cand[-32:].strip() if backward else cand[:32].strip())
        words = cand.split()
        if len(words) >= 4:
            short = " ".join(words[-4:] if backward else words[:4])
            if short not in probes:
                probes.append(short)
        for probe in probes:
            if not probe:
                continue
            try:
                found = scope_range.FindText(probe, 1 if backward else 0, 1)
                if found is not None:
                    return found
            except Exception:
                continue
        return None

    def _select_span_in_range(self, scope_range, start_anchor: str, end_anchor: str) -> Optional[str]:
        """Locate ``start_anchor .. end_anchor`` within ``scope_range``, call ``.Select()``, and
        return the selected text (or None if not found)."""
        r_start = self._find_anchor_range(scope_range, start_anchor, backward=False)
        if r_start is None:
            return None
        if end_anchor == start_anchor and len(start_anchor) <= 80:
            sel = r_start
        else:
            tail_scope = scope_range.Clone()
            try:
                tail_scope.MoveEndpointByRange(0, r_start, 0)  # Start := r_start.Start
            except Exception:
                pass
            r_end = self._find_anchor_range(tail_scope, end_anchor, backward=False)
            if r_end is None:
                r_end = self._find_anchor_range(scope_range, end_anchor, backward=True)
            if r_end is None:
                sel = r_start
            else:
                sel = r_start.Clone()
                try:
                    sel.MoveEndpointByRange(1, r_end, 1)  # End := r_end.End
                except Exception:
                    pass
        try:
            sel.ScrollIntoView(True)
        except Exception:
            pass
        sel.Select()
        try:
            return (sel.GetText(500) or "").strip() or start_anchor
        except Exception:
            return start_anchor

    def select_browser_text(self, hwnd: int, instruction: str) -> BrowserSelectResult:
        """Select text visually inside browser window ``hwnd`` according to a spoken English or
        Hebrew instruction (e.g. 'select the text in the main window', 'select the first paragraph',
        'בחר את הפסקה הראשונה'). Uses UIA TextPattern.Select()."""
        spec = parse_browser_select_instruction(instruction)
        if spec is None:
            return BrowserSelectResult(ok=False, reason="not_found")
        if not hwnd or not self.available():
            return BrowserSelectResult(ok=False, reason="no_document")

        with per_monitor_dpi():
            try:
                uia, UIA = self.backend._client()
                top = uia.ElementFromHandle(hwnd)
                if not top:
                    return BrowserSelectResult(ok=False, reason="no_document")
                doc, _url = self._find_browser_document(top, uia, UIA)
                tp = self.backend._text_pattern(doc, UIA)
                if tp is None:
                    return BrowserSelectResult(ok=False, reason="no_document")
                doc_range = getattr(tp, "DocumentRange", None)
                if doc_range is None:
                    return BrowserSelectResult(ok=False, reason="no_document")

                mode = spec["mode"]
                if mode == "clear":
                    caret = doc_range.Clone()
                    caret.MoveEndpointByRange(1, caret, 0)
                    caret.Select()
                    return BrowserSelectResult(ok=True, selected_text="", reason="cleared")

                main_range = self._find_main_landmark_range(doc, tp, uia)

                if mode == "main":
                    target_rng = main_range if main_range is not None else doc_range
                    target_rng.Select()
                    return BrowserSelectResult(
                        ok=True,
                        selected_text=(target_rng.GetText(500) or "").strip(),
                        reason="ok",
                    )

                if mode == "all":
                    doc_range.Select()
                    return BrowserSelectResult(
                        ok=True,
                        selected_text=(doc_range.GetText(500) or "").strip(),
                        reason="ok",
                    )

                if mode == "visible":
                    vis = tp.GetVisibleRanges()
                    n = int(getattr(vis, "Length", 0) or 0)
                    if n <= 0:
                        return BrowserSelectResult(ok=False, reason="not_found")
                    rng = vis.GetElement(0).Clone()
                    if n > 1:
                        rng.MoveEndpointByRange(1, vis.GetElement(n - 1), 1)
                    rng.Select()
                    return BrowserSelectResult(
                        ok=True,
                        selected_text=(rng.GetText(500) or "").strip(),
                        reason="ok",
                    )

                if mode == "heading":
                    headings = []
                    if hasattr(uia, "CreatePropertyCondition") and hasattr(doc, "FindAll"):
                        try:
                            cond = uia.CreatePropertyCondition(UIA_LOCALIZED_CONTROL_TYPE_PROP, "heading")
                            found_h = doc.FindAll(UIA_TREE_SCOPE_SUBTREE, cond)
                            for i in range(min(int(getattr(found_h, "Length", 0) or 0), 30)):
                                el = found_h.GetElement(i)
                                if not bool(getattr(el, "CurrentIsOffscreen", False)):
                                    headings.append(el)
                        except Exception:
                            headings = []
                    if headings:
                        h_el = headings[-1] if spec.get("last") else headings[min(max(0, spec.get("index", 1) - 1), len(headings) - 1)]
                        hr = tp.RangeFromChild(h_el)
                        if hr is not None:
                            try:
                                hr.ScrollIntoView(True)
                            except Exception:
                                pass
                            hr.Select()
                            return BrowserSelectResult(ok=True, selected_text=(hr.GetText(300) or "").strip(), reason="ok")
                    # Fallback to first paragraph of main content / document
                    scope = main_range if main_range is not None else doc_range
                    paras = _split_raw_paragraphs(scope.GetText(MAX_DOC_CHARS) or "")
                    if paras:
                        p = paras[-1] if spec.get("last") else paras[min(max(0, spec.get("index", 1) - 1), len(paras) - 1)]
                        txt = self._select_span_in_range(scope, p[1], p[2])
                        if txt:
                            return BrowserSelectResult(ok=True, selected_text=txt, reason="ok")
                    return BrowserSelectResult(ok=False, reason="not_found")

                if mode in ("paragraph", "sentence"):
                    scopes = [s for s in (main_range, doc_range) if s is not None]
                    splitter = _split_raw_paragraphs if mode == "paragraph" else _split_raw_sentences
                    for scope in scopes:
                        items = splitter(scope.GetText(MAX_DOC_CHARS) or "")
                        if not items:
                            continue
                        if "last_n" in spec:
                            cnt = max(1, int(spec["last_n"]))
                            s_idx = max(0, len(items) - cnt)
                            e_idx = len(items) - 1
                        else:
                            s_idx = max(0, int(spec["start"]) - 1)
                            e_idx = max(s_idx, int(spec["end"]) - 1)
                            if s_idx >= len(items):
                                continue
                            e_idx = min(e_idx, len(items) - 1)
                        txt = self._select_span_in_range(scope, items[s_idx][1], items[e_idx][2])
                        if txt:
                            return BrowserSelectResult(ok=True, selected_text=txt, reason="ok")
                    return BrowserSelectResult(ok=False, reason="not_found")

                if mode == "from_to":
                    scopes = [s for s in (main_range, doc_range) if s is not None]
                    for scope in scopes:
                        txt = self._select_span_in_range(scope, spec["start_query"], spec["end_query"])
                        if txt:
                            return BrowserSelectResult(ok=True, selected_text=txt, reason="ok")
                    return BrowserSelectResult(ok=False, reason="not_found")

                if mode == "about":
                    query_low = spec["query"].lower()
                    q_words = [w for w in re.findall(r"[\w\u0590-\u05ff]+", query_low) if len(w) >= 2]
                    splitter = _split_raw_sentences if spec.get("unit") == "sentence" else _split_raw_paragraphs
                    scopes = [s for s in (main_range, doc_range) if s is not None]
                    for scope in scopes:
                        items = splitter(scope.GetText(MAX_DOC_CHARS) or "")
                        best_item = None
                        best_score = 0
                        for item in items:
                            low_item = item[0].lower()
                            if query_low in low_item:
                                best_item = item
                                best_score = 1000
                                break
                            if q_words:
                                hits = sum(1 for w in q_words if w in low_item)
                                if hits > best_score:
                                    best_score = hits
                                    best_item = item
                        if best_item is not None and best_score > 0:
                            txt = self._select_span_in_range(scope, best_item[1], best_item[2])
                            if txt:
                                return BrowserSelectResult(ok=True, selected_text=txt, reason="ok")
                    return BrowserSelectResult(ok=False, reason="not_found")

                if mode == "phrase":
                    query = spec["query"]
                    scopes = [s for s in (main_range, doc_range) if s is not None]
                    for scope in scopes:
                        txt = self._select_span_in_range(scope, query, query)
                        if txt:
                            return BrowserSelectResult(ok=True, selected_text=txt, reason="ok")
                    return BrowserSelectResult(ok=False, reason="not_found")
            except Exception as e:
                logging.debug(f"select_browser_text failed: {e!r}")
        return BrowserSelectResult(ok=False, reason="not_found")

    # ------------------------------------------------------------------ Editable focus, section focus & scroll context
    def _is_readonly_element(self, el, UIA) -> Optional[bool]:
        """Return True if explicitly read-only, False if explicitly writable, None if unknown."""
        try:
            vp = el.GetCurrentPattern(UIA_VALUE_PATTERN)
            if vp:
                iface = getattr(UIA, "IUIAutomationValuePattern", None)
                if iface is not None and hasattr(vp, "QueryInterface"):
                    vp = vp.QueryInterface(iface)
                ro = getattr(vp, "CurrentIsReadOnly", None)
                if ro is not None:
                    return bool(ro)
        except Exception:
            pass
        try:
            lp = el.GetCurrentPattern(UIA_LEGACY_IACCESSIBLE_PATTERN)
            if lp:
                iface = getattr(UIA, "IUIAutomationLegacyIAccessiblePattern", None)
                if iface is not None and hasattr(lp, "QueryInterface"):
                    lp = lp.QueryInterface(iface)
                st = int(getattr(lp, "CurrentState", 0) or 0)
                if st & STATE_SYSTEM_READONLY:
                    return True
        except Exception:
            pass
        return None

    def _is_element_editable(self, el, UIA, proc_name: str = "") -> bool:
        """True when UIA element ``el`` is an enabled, non-read-only editable input/editor
        (covering Win32/WinUI Notepad, Word, Outlook, Chromium/Electron contenteditable prompt
        boxes like Claude/ChatGPT/Teams/Slack, and terminal prompts like Claude Code)."""
        if not el:
            return False
        try:
            if not self._is_enabled(el):
                return False
            if bool(getattr(el, "CurrentIsOffscreen", False)):
                return False
            ctype = getattr(el, "CurrentControlType", 0)
            cls = (getattr(el, "CurrentClassName", "") or "").lower()
        except Exception:
            return False
        ro = self._is_readonly_element(el, UIA)
        if ro is True:
            return False
        if ctype == UIA_EDIT:
            return True
        if ctype == UIA_COMBO_BOX:
            return ro is False
        if cls in ("edit", "scintilla", "richedit50w", "richedit20w", "_wwg", "richeditd2dpt", "termcontrol"):
            return True
        # Rich web / Electron contenteditable prompt boxes (Claude, ChatGPT, Antigravity, Gmail,
        # Slack, Teams) expose ARIA role='textbox'/'searchbox' or localized control type 'edit'/
        # 'text box' or UIA TextEditPattern even without ValuePattern.
        aria_role = ""
        try:
            aria_role = (getattr(el, "CurrentAriaRole", "") or "").strip().lower()
        except Exception:
            aria_role = ""
        if not aria_role and hasattr(el, "GetCurrentPropertyValue"):
            try:
                raw_role = el.GetCurrentPropertyValue(UIA_ARIA_ROLE_PROP)
                if isinstance(raw_role, str):
                    aria_role = raw_role.strip().lower()
            except Exception:
                pass
        if aria_role in ("textbox", "searchbox"):
            return True
        loc_type = ""
        try:
            loc_type = (getattr(el, "CurrentLocalizedControlType", "") or "").strip().lower()
        except Exception:
            loc_type = ""
        if loc_type in ("edit", "text box", "textbox", "rich edit", "תיבת טקסט", "עריכה"):
            return True
        # TextEditPattern is exposed by Windows UIA specifically for editable rich-text controls.
        try:
            if hasattr(el, "GetCurrentPattern") and el.GetCurrentPattern(UIA_TEXT_EDIT_PATTERN):
                return True
        except Exception:
            pass
        proc_low = (proc_name or "").lower()
        if ctype == UIA_DOCUMENT:
            # In web browsers, normal web pages are UIA_DOCUMENT (read-only); editable rich-text
            # compose boxes either matched aria_role/TextEditPattern above or expose ro is False.
            if is_browser_process(proc_name):
                return ro is False
            if any(p in proc_low for p in ("winword", "notepad", "wordpad", "outlook", "olk", "windowsterminal", "powershell", "pwsh", "conhost", "cmd")):
                return ro is not True
            return ro is False
        return False

    def _describe_editable_purpose(self, el, walker, UIA) -> Tuple[str, str]:
        """Return ``(purpose_label, current_value)`` describing what an editable field is for
        (checking CurrentLabeledBy, CurrentName, CurrentHelpText, and adjacent static text)."""
        name = ""
        help_txt = ""
        try:
            lbl_by = getattr(el, "CurrentLabeledBy", None)
            if lbl_by is not None:
                name = self._clean(getattr(lbl_by, "CurrentName", ""))
        except Exception:
            pass
        try:
            own_name = self._clean(getattr(el, "CurrentName", ""))
            if own_name:
                if not name or own_name.lower() not in name.lower():
                    name = f"{name} ({own_name})" if name and name.lower() not in own_name.lower() else own_name
        except Exception:
            pass
        try:
            help_txt = self._clean(getattr(el, "CurrentHelpText", ""))
        except Exception:
            pass
        if not name and help_txt:
            name = help_txt
        elif help_txt and help_txt.lower() not in name.lower():
            name = f"{name}, {help_txt}"

        # Fallback: look at previous sibling static Text label (common in desktop dialogs & web forms)
        if not name and hasattr(walker, "GetPreviousSiblingElement"):
            try:
                prev = walker.GetPreviousSiblingElement(el)
                for _ in range(2):
                    if not prev:
                        break
                    if getattr(prev, "CurrentControlType", 0) == UIA_TEXT:
                        lbl = self._clean(getattr(prev, "CurrentName", ""))
                        if lbl:
                            name = lbl.rstrip(":")
                            break
                    prev = walker.GetPreviousSiblingElement(prev)
            except Exception:
                pass

        val = ""
        try:
            vp = el.GetCurrentPattern(UIA_VALUE_PATTERN)
            if vp:
                iface = getattr(UIA, "IUIAutomationValuePattern", None)
                if iface is not None and hasattr(vp, "QueryInterface"):
                    vp = vp.QueryInterface(iface)
                val = self._clean(getattr(vp, "CurrentValue", "") or "")
        except Exception:
            val = ""
        if not val:
            txt = self._clean(self._extract_text_pattern_only(el, UIA, prefer_visible=True))
            if txt and len(txt) <= 160:
                val = txt
        return (name or "Text box"), val[:160]

    def focused_edit_context(self) -> EditFocusContext:
        """Inspect ONLY the current keyboard focus (caret) to determine whether the user is inside
        an editable field/editor and whether text is selected inside it (pure keyboard/caret check;
        never uses mouse hover)."""
        try:
            hwnd, _cls, _title, proc = self._get_foreground()
        except Exception:
            return EditFocusContext(hwnd=0, is_editable=False)
        if not hwnd or not self.available():
            return EditFocusContext(hwnd=hwnd or 0, is_editable=False)
        with per_monitor_dpi():
            try:
                uia, UIA = self.backend._client()
                if not hasattr(uia, "GetFocusedElement"):
                    return EditFocusContext(hwnd=hwnd, is_editable=False)
                cur = uia.GetFocusedElement()
                walker = uia.RawViewWalker
                editable_el = None
                first_cur = cur
                # Climb up to 6 ancestors so inner <p>/<span>/<div> nodes inside contenteditable
                # rich editors (e.g. Claude prompt box) reach their role='textbox' container.
                for _ in range(6):
                    if not cur:
                        break
                    if self._is_element_editable(cur, UIA, proc_name=proc):
                        editable_el = cur
                        break
                    cur = walker.GetParentElement(cur) if hasattr(walker, "GetParentElement") else None
                if editable_el is None:
                    # Terminal emulators (Windows Terminal / PowerShell running Claude Code CLI)
                    # accept pasted text directly at the prompt even when UIA exposes TermControl
                    # as a custom/pane element.
                    proc_low = (proc or "").lower()
                    if any(p in proc_low for p in ("windowsterminal", "powershell", "pwsh", "conhost", "cmd")):
                        try:
                            w_rect = self._window_rect_of(hwnd) or (0, 0, 0, 0)
                        except Exception:
                            w_rect = (0, 0, 0, 0)
                        return EditFocusContext(
                            hwnd=hwnd,
                            is_editable=True,
                            has_selection=False,
                            selected_text="",
                            control_name="Terminal prompt",
                            current_value="",
                            rect=w_rect,
                            prev_char=None,
                            process_name=proc or "",
                        )
                    try:
                        fc_type = getattr(first_cur, "CurrentControlType", 0) if first_cur else 0
                        fc_cls = getattr(first_cur, "CurrentClassName", "") if first_cur else ""
                        logging.debug(
                            f"focused_edit_context: not editable (proc={proc!r}, ctype={fc_type}, cls={fc_cls!r})."
                        )
                    except Exception:
                        pass
                    return EditFocusContext(hwnd=hwnd, is_editable=False)
                sel_text = ""
                prev_char: Optional[str] = None
                try:
                    tp = self.backend._text_pattern(editable_el, UIA)
                    if tp is not None:
                        sels = tp.GetSelection()
                        if sels and int(getattr(sels, "Length", 0) or 0) > 0:
                            sel_rng = sels.GetElement(0)
                            sel_text = (sel_rng.GetText(4000) or "").strip()
                            if not sel_text and hasattr(sel_rng, "Clone") and hasattr(sel_rng, "MoveEndpointByUnit"):
                                try:
                                    probe = sel_rng.Clone()
                                    # TextPatternRangeEndpoint_Start=0, TextUnit_Character=0
                                    moved = probe.MoveEndpointByUnit(0, 0, -1)
                                    if moved == 0:
                                        prev_char = ""
                                    else:
                                        ch = probe.GetText(2) or ""
                                        if ch.endswith("\r\n"):
                                            prev_char = "\n"
                                        elif ch:
                                            prev_char = ch[-1]
                                        else:
                                            prev_char = ""
                                except Exception:
                                    prev_char = None
                except Exception:
                    sel_text = ""
                purpose, cur_val = self._describe_editable_purpose(editable_el, walker, UIA)
                try:
                    r = self.backend._rect(editable_el)
                except Exception:
                    r = (0, 0, 0, 0)
                return EditFocusContext(
                    hwnd=hwnd,
                    is_editable=True,
                    has_selection=bool(sel_text),
                    selected_text=sel_text,
                    control_name=purpose,
                    current_value=cur_val,
                    rect=r,
                    prev_char=prev_char,
                    process_name=proc or "",
                )
            except Exception as e:
                logging.debug(f"focused_edit_context failed: {e!r}")
                return EditFocusContext(hwnd=hwnd, is_editable=False)

    @staticmethod
    def _click_focus_point(hwnd: int, rect: Rect) -> None:
        """Left-click a safe focus point inside ``rect`` (physical coordinates, per-monitor DPI)."""
        if width(rect) <= 0 or height(rect) <= 0:
            return
        try:
            import ctypes

            cx = (rect[0] + rect[2]) // 2
            cy = (rect[1] + rect[3]) // 2
            u32 = ctypes.windll.user32
            if hwnd:
                try:
                    if u32.GetForegroundWindow() != hwnd:
                        u32.SetForegroundWindow(hwnd)
                        time.sleep(0.04)
                except Exception:
                    pass
            u32.SetCursorPos(int(cx), int(cy))
            time.sleep(0.02)
            u32.mouse_event(0x0002, 0, 0, 0, 0)
            time.sleep(0.02)
            u32.mouse_event(0x0004, 0, 0, 0, 0)
        except Exception:
            pass

    def focus_section(self, hwnd: int, section: WindowSection) -> bool:
        """Move UIA/keyboard focus into numbered ``section`` (e.g. 'focus section 2')."""
        if not hwnd or section is None:
            return False
        if not self.available():
            return True
        with per_monitor_dpi():
            try:
                uia, UIA = self.backend._client()
                top = uia.ElementFromHandle(hwnd)
                if not top:
                    return False
                kind_to_types = {
                    "document": (UIA_DOCUMENT,),
                    "editor": (UIA_EDIT, UIA_DOCUMENT),
                    "list": (UIA_LIST, UIA_DATA_GRID, UIA_TABLE),
                    "tree": (UIA_TREE,),
                    "menu": (UIA_MENU_BAR,),
                    "popup_menu": (UIA_MENU,),
                    "toolbar": (UIA_TOOLBAR,),
                    "tabs": (UIA_TAB,),
                    "form": (UIA_EDIT, UIA_COMBO_BOX, UIA_BUTTON),
                }
                target_types = kind_to_types.get(section.kind, (UIA_DOCUMENT, UIA_EDIT, UIA_LIST, UIA_TREE))
                best_el = None
                best_dist = 10**9
                sr = section.rect
                scx = (sr[0] + sr[2]) // 2 if width(sr) > 0 else 0
                scy = (sr[1] + sr[3]) // 2 if height(sr) > 0 else 0
                if hasattr(uia, "CreatePropertyCondition") and hasattr(top, "FindAll"):
                    for ctype in target_types:
                        try:
                            cond = uia.CreatePropertyCondition(UIA_CONTROL_TYPE_PROP, ctype)
                            found = top.FindAll(UIA_TREE_SCOPE_SUBTREE, cond)
                            for i in range(min(int(getattr(found, "Length", 0) or 0), 40)):
                                el = found.GetElement(i)
                                if bool(getattr(el, "CurrentIsOffscreen", False)):
                                    continue
                                r = self.backend._rect(el)
                                if width(r) <= 0 or height(r) <= 0:
                                    continue
                                cx, cy = (r[0] + r[2]) // 2, (r[1] + r[3]) // 2
                                dist = abs(cx - scx) + abs(cy - scy) if width(sr) > 0 else i
                                if dist < best_dist:
                                    best_dist = dist
                                    best_el = el
                        except Exception:
                            continue
                if best_el is not None and hasattr(best_el, "SetFocus"):
                    try:
                        best_el.SetFocus()
                        logging.info(f"Focused section {section.index} ({section.title}) via UIA SetFocus.")
                        return True
                    except Exception:
                        pass
                # Safe fallback: click near top-left interior of section rect if real window
                if self._foreground_info is None and width(sr) > 20 and height(sr) > 20:
                    safe_r = (sr[0] + 12, sr[1] + 12, sr[0] + 24, sr[1] + 24)
                    self._click_focus_point(hwnd, safe_r)
                return True
            except Exception as e:
                logging.debug(f"focus_section failed: {e!r}")
                return False

    def _collect_editable_elements(
        self, top, uia, UIA, proc_name: str, section: Optional[WindowSection] = None
    ) -> List[Tuple[object, Rect]]:
        """Collect all visible, enabled, writable editable elements in ``top`` (optionally scoped
        to ``section.rect``), preferring page form fields over browser address bar."""
        scope_root = top
        if is_browser_process(proc_name):
            doc, _url = self._find_browser_document(top, uia, UIA)
            if doc is not None and doc is not top:
                scope_root = doc

        candidates: List[Tuple[object, Rect]] = []
        seen_rects: set = set()

        def collect_from(root) -> None:
            if hasattr(uia, "CreatePropertyCondition") and hasattr(root, "FindAll"):
                for ctype in (UIA_EDIT, UIA_COMBO_BOX, UIA_DOCUMENT):
                    try:
                        cond = uia.CreatePropertyCondition(UIA_CONTROL_TYPE_PROP, ctype)
                        found = root.FindAll(UIA_TREE_SCOPE_SUBTREE, cond)
                        for i in range(min(int(getattr(found, "Length", 0) or 0), 80)):
                            el = found.GetElement(i)
                            if not self._is_element_editable(el, UIA, proc_name=proc_name):
                                continue
                            r = self.backend._rect(el)
                            if width(r) <= 2 or height(r) <= 2:
                                continue
                            if section is not None and width(section.rect) > 0 and height(section.rect) > 0:
                                cx, cy = (r[0] + r[2]) // 2, (r[1] + r[3]) // 2
                                if not _point_in_rect((cx, cy), section.rect, pad=16):
                                    continue
                            if r in seen_rects:
                                continue
                            seen_rects.add(r)
                            candidates.append((el, r))
                    except Exception:
                        continue

        collect_from(scope_root)
        # If browser document had no editable fields and no section filter, allow browser chrome inputs
        if not candidates and scope_root is not top and section is None:
            collect_from(top)
        # Order top-to-bottom, left-to-right for predictable form traversal
        candidates.sort(key=lambda item: (item[1][1] // 16, item[1][0]))
        return candidates

    def focus_next_editable(
        self,
        hwnd: int,
        reverse: bool = False,
        section: Optional[WindowSection] = None,
        index: Optional[int] = None,
    ) -> Optional[EditFocusContext]:
        """Move keyboard focus/caret to the next (or previous, or 1-based ``index``) editable
        field in ``hwnd`` (optionally scoped to ``section``) and return its ``EditFocusContext``
        with the edit box's human-readable purpose."""
        if not hwnd or not self.available():
            return None
        try:
            _h, _cls, _title, proc = self._get_foreground()
        except Exception:
            proc = ""
        with per_monitor_dpi():
            try:
                uia, UIA = self.backend._client()
                top = uia.ElementFromHandle(hwnd)
                if not top:
                    return None
                walker = uia.RawViewWalker
                editables = self._collect_editable_elements(top, uia, UIA, proc, section=section)
                if not editables:
                    return None

                total = len(editables)
                if index is not None:
                    target_idx = (total - 1) if index == -1 else max(0, min(total - 1, index - 1))
                else:
                    cur_idx: Optional[int] = None
                    try:
                        focused = uia.GetFocusedElement() if hasattr(uia, "GetFocusedElement") else None
                        if focused is not None:
                            fr = self.backend._rect(focused)
                            for i, (el, r) in enumerate(editables):
                                if r == fr or el is focused:
                                    cur_idx = i
                                    break
                    except Exception:
                        cur_idx = None
                    if cur_idx is None:
                        key = (hwnd, section.index if section else 0)
                        prev_idx = self._last_edit_index.get(key)
                        if prev_idx is None:
                            target_idx = (total - 1) if reverse else 0
                        else:
                            target_idx = (prev_idx - 1) % total if reverse else (prev_idx + 1) % total
                    else:
                        target_idx = (cur_idx - 1) % total if reverse else (cur_idx + 1) % total

                target_el, target_rect = editables[target_idx]
                self._last_edit_index[(hwnd, section.index if section else 0)] = target_idx

                focused_ok = False
                if hasattr(target_el, "SetFocus"):
                    try:
                        target_el.SetFocus()
                        focused_ok = True
                    except Exception:
                        focused_ok = False
                if not focused_ok and self._foreground_info is None:
                    self._click_focus_point(hwnd, target_rect)

                purpose, cur_val = self._describe_editable_purpose(target_el, walker, UIA)
                return EditFocusContext(
                    hwnd=hwnd,
                    is_editable=True,
                    control_name=purpose,
                    current_value=cur_val,
                    rect=target_rect,
                    index=target_idx + 1,
                    total=total,
                )
            except Exception as e:
                logging.debug(f"focus_next_editable failed: {e!r}")
                return None

    def scrollable_context_rect(
        self, hwnd: int, active_section: Optional[WindowSection] = None
    ) -> Tuple[Rect, bool]:
        """Return ``(rect, is_inner_scrollable)`` for context-aware scrolling in ANY focused window:
        1. If the currently focused UIA element (or an ancestor inside ``hwnd``) implements
           ``ScrollPattern`` and is scrollable (e.g. an inner iframe, Outlook email list vs reading
           pane, File Explorer tree vs file list, modal dialog), return that inner container's rect.
        2. Otherwise return ``active_section.rect`` when a section was focused.
        3. Otherwise fall back to the window's primary document/window rect."""
        fallback_r = (
            active_section.rect
            if (active_section is not None and width(active_section.rect) >= 80 and height(active_section.rect) >= 80)
            else (self._window_rect(hwnd) or (0, 0, 0, 0) if hwnd else (0, 0, 0, 0))
        )
        if not hwnd or not self.available():
            return fallback_r, False
        with per_monitor_dpi():
            try:
                uia, UIA = self.backend._client()
                walker = uia.RawViewWalker
                if hasattr(uia, "GetFocusedElement"):
                    cur = uia.GetFocusedElement()
                    for _ in range(16):
                        if not cur:
                            break
                        try:
                            sp = cur.GetCurrentPattern(UIA_SCROLL_PATTERN)
                            if sp:
                                iface = getattr(UIA, "IUIAutomationScrollPattern", None)
                                if iface is not None and hasattr(sp, "QueryInterface"):
                                    sp = sp.QueryInterface(iface)
                                v_ok = bool(getattr(sp, "CurrentVerticallyScrollable", False))
                                h_ok = bool(getattr(sp, "CurrentHorizontallyScrollable", False))
                                if v_ok or h_ok:
                                    r = self.backend._rect(cur)
                                    if width(r) >= 80 and height(r) >= 80:
                                        return r, True
                        except Exception:
                            pass
                        cur = walker.GetParentElement(cur) if hasattr(walker, "GetParentElement") else None
            except Exception as e:
                logging.debug(f"scrollable_context_rect failed: {e!r}")
        return fallback_r, False

    def browser_navigation_context(self) -> Tuple[int, bool, bool]:
        """Return ``(hwnd, is_browser, has_selection)`` for the currently focused window so
        Ctrl+Alt+Left/Right can trigger browser Back/Forward only when a browser is focused
        and nothing is selected."""
        try:
            hwnd, _cls, _title, proc = self._get_foreground()
        except Exception:
            return 0, False, False
        if not hwnd or not is_browser_process(proc):
            return hwnd or 0, False, False
        if not self.available():
            return hwnd, True, False
        with per_monitor_dpi():
            try:
                uia, UIA = self.backend._client()
                top = uia.ElementFromHandle(hwnd)
                if not top:
                    return hwnd, True, False
                _doc, _tp, sel = self._selected_document_range(top, uia, UIA, hwnd)
                return hwnd, True, (sel is not None)
            except Exception:
                return hwnd, True, False

    def inspect_browser_links(self, retry_seconds: float = 1.2) -> Optional[BrowserLinksResult]:
        """Inspect the currently focused window for all visible clickable links (Ctrl+Alt+N).
        Returns a ``BrowserLinksResult`` (with ``is_browser=False`` if the foreground window is
        not a web browser), or ``None`` if no foreground window exists."""
        hwnd, _cls, title, proc = self._get_foreground()
        if not hwnd:
            return None
        app_name = friendly_app_name(proc, title)
        if not is_browser_process(proc):
            return BrowserLinksResult(hwnd=hwnd, process_name=proc, app_name=app_name, is_browser=False, links=[])
        if not self.available():
            return BrowserLinksResult(hwnd=hwnd, process_name=proc, app_name=app_name, is_browser=True, links=[])

        with per_monitor_dpi():
            win_r = self._window_rect(hwnd) or (0, 0, 0, 0)
            links, from_selection, from_pointer = self._collect_browser_links_uia(hwnd, win_r)
            # Chrome/Edge build their accessibility tree lazily on first UIA query; retry briefly if empty.
            if not links and not from_selection and self._foreground_info is None and retry_seconds > 0:
                deadline = time.monotonic() + retry_seconds
                while not links and not from_selection and time.monotonic() < deadline:
                    time.sleep(0.2)
                    links, from_selection, from_pointer = self._collect_browser_links_uia(hwnd, win_r)
        return BrowserLinksResult(
            hwnd=hwnd,
            process_name=proc,
            app_name=app_name,
            is_browser=True,
            links=links,
            from_selection=from_selection,
            from_pointer=from_pointer,
        )

    def invoke_browser_link(self, hwnd: int, ctrl: WindowControl) -> bool:
        """Activate a browser link directly via UIA InvokePattern (DPI-independent and exact on
        wrapped/wide links). Returns True if Invoke succeeded, False to fall back to mouse click."""
        if not hwnd or not self.available():
            return False

        target_name = (ctrl.name or "").strip().lower()
        target_uri = (ctrl.value or "").strip().lower()
        target_rect = ctrl.rect
        with per_monitor_dpi():
            try:
                uia, UIA = self.backend._client()
                top = uia.ElementFromHandle(hwnd)
                if not top or not hasattr(uia, "CreatePropertyCondition") or not hasattr(top, "FindAll"):
                    return False
                scope_root, _ = self._find_browser_document(top, uia, UIA)
                walker = uia.RawViewWalker
                cond = uia.CreatePropertyCondition(UIA_CONTROL_TYPE_PROP, UIA_HYPERLINK)
                found = scope_root.FindAll(UIA_TREE_SCOPE_SUBTREE, cond)
                count = int(getattr(found, "Length", 0) or 0)
                best_el = None
                best_score = -1
                for i in range(min(count, 2000)):
                    try:
                        el = found.GetElement(i)
                        if bool(el.CurrentIsOffscreen) or self._is_legacy_hidden(el, UIA):
                            continue
                        name = (
                            self._clean(getattr(el, "CurrentName", "")) or self._first_child_label(el, walker)
                        ).strip().lower()
                        if name != target_name:
                            continue
                        uri = self._extract_link_uri(el, UIA).strip().lower()
                        if target_uri and uri and uri != target_uri:
                            continue
                        r = self.backend._rect(el)
                        score = 1 + (2 if (target_uri and uri == target_uri) else 0) + (2 if r == target_rect else 0)
                        if score > best_score:
                            best_score = score
                            best_el = el
                            if score >= 5:
                                break
                    except Exception:
                        continue
                if best_el is None:
                    return False
                try:
                    pat = best_el.GetCurrentPattern(UIA_INVOKE_PATTERN)
                    if pat:
                        inv = pat.QueryInterface(UIA.IUIAutomationInvokePattern)
                        inv.Invoke()
                        logging.info(f"Ctrl+Alt+N: invoked link {ctrl.name!r} directly via UIA InvokePattern.")
                        return True
                except Exception as e:
                    logging.debug(f"UIA InvokePattern failed for {ctrl.name!r}: {e!r}")
                # Try UIA GetClickablePoint for a guaranteed physical hit-point if Invoke wasn't supported
                try:
                    pt_res = best_el.GetClickablePoint()
                    if isinstance(pt_res, tuple) and len(pt_res) == 2 and pt_res[1]:
                        pt = pt_res[0]
                        px, py = int(getattr(pt, "x", 0)), int(getattr(pt, "y", 0))
                        if px > 0 or py > 0:
                            ctrl.rect = (px - 2, py - 2, px + 2, py + 2)
                except Exception:
                    pass
                return False
            except Exception as e:
                logging.debug(f"invoke_browser_link lookup failed: {e!r}")
                return False

    def _extract_link_uri(self, el, UIA) -> str:
        """Read a browser hyperlink's target URI from UIA ValuePattern or LegacyIAccessiblePattern."""
        try:
            pat = el.GetCurrentPattern(UIA_VALUE_PATTERN)
            if pat:
                if hasattr(pat, "CurrentValue"):
                    val = pat.CurrentValue
                else:
                    val = pat.QueryInterface(UIA.IUIAutomationValuePattern).CurrentValue
                if val and str(val).strip():
                    return str(val).strip()
        except Exception:
            pass
        try:
            pat = el.GetCurrentPattern(UIA_LEGACY_IACCESSIBLE_PATTERN)
            if pat:
                if hasattr(pat, "CurrentValue"):
                    val = pat.CurrentValue
                else:
                    val = pat.QueryInterface(UIA.IUIAutomationLegacyIAccessiblePattern).CurrentValue
                if val and str(val).strip():
                    return str(val).strip()
        except Exception:
            pass
        return ""

    def _is_legacy_hidden(self, el, UIA) -> bool:
        """True if MSAA/LegacyIAccessible marks the element invisible, offscreen, or unavailable."""
        try:
            pat = el.GetCurrentPattern(UIA_LEGACY_IACCESSIBLE_PATTERN)
            if pat:
                if hasattr(pat, "CurrentState"):
                    state = int(pat.CurrentState or 0)
                else:
                    state = int(pat.QueryInterface(UIA.IUIAutomationLegacyIAccessiblePattern).CurrentState or 0)
                if state & (STATE_SYSTEM_INVISIBLE | STATE_SYSTEM_OFFSCREEN | STATE_SYSTEM_UNAVAILABLE):
                    return True
        except Exception:
            pass
        return False

    def _find_browser_document(self, top, uia, UIA) -> Tuple[object, str]:
        """Locate the active web page UIA_DOCUMENT element (and its URL) inside a browser window
        so link scanning stays strictly within presented page content, excluding browser chrome."""
        try:
            if hasattr(uia, "CreatePropertyCondition") and hasattr(top, "FindAll"):
                cond = uia.CreatePropertyCondition(UIA_CONTROL_TYPE_PROP, UIA_DOCUMENT)
                found = top.FindAll(UIA_TREE_SCOPE_SUBTREE, cond)
                count = int(getattr(found, "Length", 0) or 0)
                best_doc = None
                best_area = -1
                for i in range(min(count, 10)):
                    try:
                        d = found.GetElement(i)
                        if bool(d.CurrentIsOffscreen):
                            continue
                        r = self.backend._rect(d)
                        area = width(r) * height(r)
                        if area > best_area:
                            best_area = area
                            best_doc = d
                    except Exception:
                        continue
                if best_doc is not None:
                    return best_doc, self._extract_link_uri(best_doc, UIA)
        except Exception:
            pass
        return top, ""

    def _selected_document_range(self, top, uia, UIA, hwnd: int):
        """Return ``(doc, text_pattern, selection_range)`` when non-empty web-page text is currently
        selected inside browser window ``hwnd`` (ignoring single-line address-bar Edit selections),
        else ``(None, None, None)``."""
        try:
            doc, tp = self.backend._document_with_selection(uia, UIA, hwnd)
            if doc is not None and tp is not None:
                ctype = getattr(doc, "CurrentControlType", 0)
                if ctype != UIA_EDIT:
                    sels = tp.GetSelection()
                    if sels and getattr(sels, "Length", 0) > 0:
                        sel = sels.GetElement(0)
                        if (sel.GetText(64) or "").strip():
                            return doc, tp, sel
        except Exception as e:
            logging.debug(f"Browser selection lookup failed: {e!r}")
        return None, None, None

    @staticmethod
    def _selection_rects(sel) -> List[Rect]:
        try:
            vals = list(sel.GetBoundingRectangles() or [])
        except Exception:
            return []
        rects: List[Rect] = []
        for i in range(0, len(vals) - 3, 4):
            left, top, w, h = (int(round(v)) for v in vals[i : i + 4])
            if w > 0 and h > 0:
                rects.append((left, top, left + w, top + h))
        return rects

    @staticmethod
    def _rects_overlap(a: Rect, b: Rect) -> bool:
        return a[0] < b[2] and a[2] > b[0] and a[1] < b[3] and a[3] > b[1]

    def _current_cursor_pos(self) -> Optional[Tuple[int, int]]:
        if self._cursor_pos_fn is not None:
            try:
                return self._cursor_pos_fn()
            except Exception:
                return None
        if self._foreground_info is not None:
            return None  # mocked unit tests without an explicit cursor never read the real mouse
        try:
            return cursor_pos()
        except Exception:
            return None

    def _collect_browser_links_uia(self, hwnd: int, win_r: Rect) -> Tuple[List[WindowControl], bool, bool]:
        try:
            uia, UIA = self.backend._client()
            top = uia.ElementFromHandle(hwnd)
            if not top:
                return [], False, False
            if width(win_r) == 0 or height(win_r) == 0:
                try:
                    win_r = self.backend._rect(top)
                except Exception:
                    pass
            walker = uia.RawViewWalker
        except Exception as e:
            logging.debug(f"Browser link UIA init failed: {e!r}")
            return [], False, False

        sel_doc, sel_tp, sel_range = self._selected_document_range(top, uia, UIA, hwnd)
        if sel_doc is not None:
            scope_root = sel_doc
            page_url = self._extract_link_uri(sel_doc, UIA)
        else:
            scope_root, page_url = self._find_browser_document(top, uia, UIA)
        doc_r = win_r
        if scope_root is not top:
            try:
                dr = self.backend._rect(scope_root)
                if width(dr) > 50 and height(dr) > 50:
                    doc_r = dr
            except Exception:
                pass

        links: List[WindowControl] = []
        seen = set()

        def accept_element(el) -> None:
            try:
                if bool(el.CurrentIsOffscreen):
                    return
                if not self._is_enabled(el):
                    return
                if self._is_legacy_hidden(el, UIA):
                    return
                r = self.backend._rect(el)
                if width(r) <= 2 or height(r) <= 2:
                    return
                # Keep only links whose center lies within the visible web document viewport
                if width(doc_r) > 0 and height(doc_r) > 0:
                    cx = (r[0] + r[2]) // 2
                    cy = (r[1] + r[3]) // 2
                    if not (doc_r[0] <= cx <= doc_r[2] and doc_r[1] <= cy <= doc_r[3]):
                        return
                uri = self._extract_link_uri(el, UIA)
                if not is_valid_link_uri(uri):
                    return
                name = self._clean(getattr(el, "CurrentName", "")) or self._first_child_label(el, walker)
                if not name or not any(ch.isalnum() for ch in name):
                    return
                if _is_skip_navigation_link(name, uri, page_url):
                    return
                # Skip exact self-links that only reload the current page URL without navigating
                if page_url and "#" not in uri and uri.rstrip("/").lower() == page_url.rstrip("/").lower():
                    return
                key = (name.lower(), uri.lower(), r)
                if key in seen:
                    return
                seen.add(key)
                links.append(
                    WindowControl(
                        kind="link",
                        name=name,
                        position=spatial_position(r, win_r),
                        rect=r,
                        value=uri,
                        enabled=True,
                    )
                )
            except Exception:
                return

        # When text is selected in the browser, return ONLY links overlapping the selected text.
        if sel_range is not None and sel_tp is not None:
            # 1) Check if the selection lies inside a single hyperlink element (enclosing element / ancestor)
            try:
                enc = sel_range.GetEnclosingElement()
                cur = enc
                for _ in range(4):
                    if not cur:
                        break
                    if getattr(cur, "CurrentControlType", 0) == UIA_HYPERLINK:
                        accept_element(cur)
                        break
                    cur = walker.GetParentElement(cur) if hasattr(walker, "GetParentElement") else None
            except Exception:
                pass

            # 2) Direct children of the selected text range
            try:
                kids = sel_range.GetChildren()
                for i in range(int(getattr(kids, "Length", 0) or 0)):
                    ke = kids.GetElement(i)
                    if getattr(ke, "CurrentControlType", 0) == UIA_HYPERLINK:
                        accept_element(ke)
            except Exception:
                pass

            # 3) All document hyperlinks whose text range overlaps the selection (handles nested
            #    links inside paragraphs/lists and partial selections across a link's text)
            sel_rects = self._selection_rects(sel_range)
            if hasattr(uia, "CreatePropertyCondition") and hasattr(scope_root, "FindAll"):
                try:
                    cond = uia.CreatePropertyCondition(UIA_CONTROL_TYPE_PROP, UIA_HYPERLINK)
                    found = scope_root.FindAll(UIA_TREE_SCOPE_SUBTREE, cond)
                    count = int(getattr(found, "Length", 0) or 0)
                    for i in range(min(count, 2000)):
                        el = found.GetElement(i)
                        matched = False
                        try:
                            el_rng = sel_tp.RangeFromChild(el)
                            if el_rng is not None:
                                # Ranges overlap iff sel.Start < el.End and sel.End > el.Start
                                if sel_range.CompareEndpoints(0, el_rng, 1) < 0 and sel_range.CompareEndpoints(1, el_rng, 0) > 0:
                                    matched = True
                        except Exception:
                            if sel_rects:
                                try:
                                    er = self.backend._rect(el)
                                    matched = any(self._rects_overlap(er, sr) for sr in sel_rects)
                                except Exception:
                                    matched = False
                        if matched:
                            accept_element(el)
                except Exception as e:
                    logging.debug(f"Selected-text link FindAll failed: {e!r}")

            return links, True, False

        # Priority 2: nothing selected, but mouse pointer is directly over a clickable URI link
        # in the focused browser document -> suggest ONLY that pointed link!
        pt = self._current_cursor_pos()
        if pt is not None:
            px, py = pt
            in_doc = (
                width(doc_r) <= 0
                or height(doc_r) <= 0
                or (doc_r[0] <= px <= doc_r[2] and doc_r[1] <= py <= doc_r[3])
            )
            if in_doc and hasattr(uia, "ElementFromPoint"):
                try:
                    hit = uia.ElementFromPoint(UIA.tagPOINT(px, py))
                    cur = hit
                    for _ in range(6):
                        if not cur:
                            break
                        if getattr(cur, "CurrentControlType", 0) == UIA_HYPERLINK:
                            accept_element(cur)
                            if links:
                                return links[:1], False, True
                            break
                        cur = walker.GetParentElement(cur) if hasattr(walker, "GetParentElement") else None
                except Exception as e:
                    logging.debug(f"Pointer link lookup failed: {e!r}")

        used_findall = False
        if hasattr(uia, "CreatePropertyCondition") and hasattr(scope_root, "FindAll"):
            try:
                cond = uia.CreatePropertyCondition(UIA_CONTROL_TYPE_PROP, UIA_HYPERLINK)
                found = scope_root.FindAll(UIA_TREE_SCOPE_SUBTREE, cond)
                count = int(getattr(found, "Length", 0) or 0)
                used_findall = True
                for i in range(min(count, 2000)):
                    accept_element(found.GetElement(i))
            except Exception as e:
                logging.debug(f"Browser link FindAll failed; falling back to tree walk: {e!r}")

        if not used_findall and hasattr(walker, "GetFirstChildElement") and hasattr(walker, "GetNextSiblingElement"):
            visited = 0

            def walk(node, depth: int) -> None:
                nonlocal visited
                if depth > MAX_WALK_DEPTH or visited >= MAX_WALK_NODES * 2:
                    return
                try:
                    child = walker.GetFirstChildElement(node)
                except Exception:
                    return
                while child and visited < MAX_WALK_NODES * 2:
                    visited += 1
                    try:
                        offscreen = bool(child.CurrentIsOffscreen)
                        ctype = child.CurrentControlType
                    except Exception:
                        offscreen, ctype = False, 0
                    if not offscreen:
                        if ctype == UIA_HYPERLINK:
                            accept_element(child)
                        else:
                            walk(child, depth + 1)
                    try:
                        child = walker.GetNextSiblingElement(child)
                    except Exception:
                        break

            walk(scope_root, 1)

        # Fallback pointer hit check (e.g. CSS overlay over a link where ElementFromPoint hit a wrapper):
        # if the pointer lies directly inside a visible URI link's bounding box, target ONLY that link.
        if pt is not None and links:
            px, py = pt
            hits = [
                lk for lk in links
                if lk.rect[0] <= px <= lk.rect[2] and lk.rect[1] <= py <= lk.rect[3]
            ]
            if hits:
                smallest = min(hits, key=lambda lk: width(lk.rect) * height(lk.rect))
                return [smallest], False, True

        return links, False, False

    def _supplement_controls_via_findall(
        self, top, win_r: Rect, uia, walker, UIA, controls: List[WindowControl]
    ) -> None:
        """Supplement depth-limited tree walk with direct UIA FindAll subtree queries so deeply
        nested browser/Electron controls (e.g. Chrome's Address and search bar, web form inputs,
        links, checkboxes, and page buttons) are never missed."""
        if self._foreground_info is not None:
            return
        if not hasattr(uia, "CreatePropertyCondition") or not hasattr(top, "FindAll"):
            return
        seen = {(c.kind, c.name.strip().lower(), c.rect) for c in controls}
        queries = (
            (UIA_EDIT, "input", 20),
            (UIA_COMBO_BOX, "combobox", 15),
            (UIA_HYPERLINK, "link", 40),
            (UIA_CHECKBOX, "checkbox", 20),
            (UIA_RADIO_BUTTON, "radio", 15),
            (UIA_TAB_ITEM, "tab", 25),
            (UIA_BUTTON, "button", 40),
        )
        for ctype, kind, limit in queries:
            if len(controls) >= MAX_WINDOW_CONTROLS:
                break
            try:
                cond = uia.CreatePropertyCondition(UIA_CONTROL_TYPE_PROP, ctype)
                found = top.FindAll(UIA_TREE_SCOPE_SUBTREE, cond)
                count = int(getattr(found, "Length", 0) or 0)
            except Exception:
                continue
            added = 0
            for i in range(min(count, limit * 2)):
                if len(controls) >= MAX_WINDOW_CONTROLS or added >= limit:
                    break
                try:
                    el = found.GetElement(i)
                    if bool(el.CurrentIsOffscreen):
                        continue
                    r = self.backend._rect(el)
                    if width(r) <= 0 or height(r) <= 0:
                        continue
                    name = self._clean(getattr(el, "CurrentName", "")) or self._first_child_label(el, walker)
                    if not name:
                        continue
                    actual_kind = kind
                    val = ""
                    checked = None
                    if ctype == UIA_EDIT:
                        if height(r) >= 140 and width(r) >= 260:
                            actual_kind = "editor"
                        else:
                            val = self._clean(self._extract_text_of(el, UIA))[:120]
                    elif ctype == UIA_COMBO_BOX:
                        val = self._clean(self._extract_text_of(el, UIA))[:120]
                    elif ctype == UIA_CHECKBOX:
                        checked = self._toggle_state(el, UIA)
                    elif ctype == UIA_RADIO_BUTTON:
                        checked = self._is_selected(el, UIA)
                    key = (actual_kind, name.lower(), r)
                    if key in seen:
                        continue
                    seen.add(key)
                    controls.append(
                        WindowControl(
                            kind=actual_kind,
                            name=name,
                            position=spatial_position(r, win_r),
                            rect=r,
                            value=val,
                            enabled=self._is_enabled(el),
                            checked=checked,
                        )
                    )
                    added += 1
                except Exception:
                    continue
