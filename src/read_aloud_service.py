import concurrent.futures
import inspect
import logging
import re
import threading
import time
import winsound
from typing import Callable, List, Optional
from src.clipboard_images import ImagePart, TextPart
from src.image_language import LANG_EN, LANG_HE, image_languages, norm_lang, words
from src.speech_engine import SpeechEngine
from src.translation import (
    TranslationCancelled,
    TranslationNotInstalled,
    TranslationService,
    keyboard_language,
    plan_translation,
)
from src.text_capturer import CAPTURE_ISSUE_NOTHING_COPIED, TextCapturer, format_dictated_text
from src.text_model import TextDocument
from src.navigation_debouncer import NavigationDebouncer
from src.hotkey_manager import (
    HotkeyManager,
    MOD_CONTROL,
    MOD_ALT,
    MOD_SHIFT,
    VK_RETURN,
    VK_SPACE,
    VK_UP,
    VK_DOWN,
    VK_LEFT,
    VK_RIGHT,
    VK_OEM_5,
    VK_OEM_102,
)
from src.shortcut_config import (
    DEFAULT_SHORTCUTS,
    format_shortcut_display,
    load_shortcuts_config,
    parse_shortcut,
)

HOTKEY_ID_READ = 1001
HOTKEY_ID_PAUSE = 1002
HOTKEY_ID_SPEED_UP = 1003
HOTKEY_ID_SPEED_DOWN = 1004
HOTKEY_ID_SKIP_FORWARD = 1005
HOTKEY_ID_SKIP_BACKWARD = 1006
HOTKEY_ID_TOGGLE_PASSTHROUGH_1 = 1007
HOTKEY_ID_TOGGLE_PASSTHROUGH_2 = 1008
HOTKEY_ID_TOGGLE_PASSTHROUGH = 1007  # Backward compatibility alias
HOTKEY_ID_TRANSLATE = 1009
HOTKEY_ID_DESCRIBE_WINDOW = 1011
HOTKEY_ID_VOICE_LISTEN = 1012
HOTKEY_ID_NAVIGATE_LINKS = 1013
HOTKEY_ID_LINK_YES_LOWER = 1014
HOTKEY_ID_LINK_YES_UPPER = 1015
HOTKEY_ID_LINK_YES_HE = 1016

# Waiting at an image whose description is not ready yet (describing takes ~8-20 s on a CPU):
# - while earlier text is still being read, wait silently (descriptions start at capture time);
# - when reading reaches the image, say NOTICE_DESCRIBING and play the distinct "waiting" cue;
# - every STILL_WORKING_EVERY_SECONDS say NOTICE_STILL_WORKING;
# - after IMAGE_WAIT_SECONDS at the image, say NOTICE_IMAGE_SKIPPED and continue.
IMAGE_WAIT_SECONDS = 45.0
# Text images (flyers, screenshots) are transcribed in a second, longer pass (CPU: 24-39 s
# measured for the whole description): once the engine reports that stage, allow this long.
TEXT_IMAGE_WAIT_SECONDS = 75.0
# ... or longer when the engine's own estimate (from its measured first pass) says so, up to this.
TEXT_IMAGE_MAX_WAIT_SECONDS = 150.0
STILL_WORKING_EVERY_SECONDS = 10.0
# A description finishing within this time after reading reaches the image is read without the
# "Describing image..." announcement (cached results and OCR labels take milliseconds).
ANNOUNCE_GRACE_SECONDS = 0.4

NOTICE_TRANSLATION_NOT_INSTALLED = "Translation is not installed."
NOTICE_TRANSLATION_FAILED = "Translation failed."
NOTICE_NO_HEBREW_VOICE = "No Hebrew voice is installed."
NOTICE_CANT_READ_SELECTION = "Couldn't read the selection in this window."
# Said while the image's type is not known yet, so they are neutral; the description itself then
# starts with the type ("Diagram." / "Image with text." / "Image.").
NOTICE_DESCRIBING = "Describing image..."
NOTICE_STILL_WORKING = "Still working on the image."
NOTICE_IMAGE_SKIPPED = "Image skipped."
NOTICE_IMAGE_UNAVAILABLE = "Image description failed."
NOTICE_IMAGES_OFF = "Diagram reading is off. Reading labels only."
NOTICE_IMAGE_LABELS_NOT_INSTALLED = "Image label reading is not installed."
NOTICE_OFFSCREEN = "Image off screen, skipped."
NOTICE_SEVERAL_OFFSCREEN = "Some images are off screen and are skipped."
# A Chrome/Edge page builds its accessibility tree on the first request: wait this long for it.
SCREEN_LOOKUP_RETRY_SECONDS = 1.5
LINK_CONFIRM_LISTEN_SECONDS = 1.0
TRANSLATE_REPLACE_CONFIRM_SECONDS = 2.0

PROMPT_CLICK_LINK = {
    LANG_EN: "Do you want me to click it?",
    LANG_HE: "אתה רוצה שאקליק על הקישור?",
}
NOTICE_NOT_A_BROWSER = {
    LANG_EN: "The focused window is not a browser.",
    LANG_HE: "החלון הפעיל אינו דפדפן.",
}
NOTICE_NO_BROWSER_LINKS = {
    LANG_EN: "There are no clickable links in this browser window.",
    LANG_HE: "אין קישורים לחיצים בחלון הדפדפן הזה.",
}
NOTICE_NO_SELECTION_LINKS = {
    LANG_EN: "There are no clickable links in the selected text.",
    LANG_HE: "אין קישורים לחיצים בטקסט המסומן.",
}
NOTICE_NO_MORE_LINKS = {
    LANG_EN: "No more clickable links.",
    LANG_HE: "אין עוד קישורים לחיצים.",
}
NOTICE_BROWSER_BACK = {
    LANG_EN: "Going back.",
    LANG_HE: "חוזר אחורה.",
}
NOTICE_BROWSER_FORWARD = {
    LANG_EN: "Going forward.",
    LANG_HE: "מתקדם קדימה.",
}
NOTICE_BROWSER_SCROLL = {
    "down": {LANG_EN: "Scrolled down.", LANG_HE: "נגלל למטה."},
    "up": {LANG_EN: "Scrolled up.", LANG_HE: "נגלל למעלה."},
    "left": {LANG_EN: "Scrolled left.", LANG_HE: "נגלל שמאלה."},
    "right": {LANG_EN: "Scrolled right.", LANG_HE: "נגלל ימינה."},
    "top": {LANG_EN: "Scrolled to top.", LANG_HE: "נגלל לראש העמוד."},
    "bottom": {LANG_EN: "Scrolled to bottom.", LANG_HE: "נגלל לתחתית העמוד."},
}
NOTICE_BROWSER_SELECTED = {
    LANG_EN: "Text selected.",
    LANG_HE: "הטקסט נבחר.",
}
NOTICE_BROWSER_SELECTION_CLEARED = {
    LANG_EN: "Selection cleared.",
    LANG_HE: "הבחירה בוטלה.",
}
NOTICE_BROWSER_SELECT_NOT_FOUND = {
    LANG_EN: "Couldn't find that text to select.",
    LANG_HE: "לא נמצא הטקסט לבחירה.",
}
NOTICE_WRITING_STARTED = {
    LANG_EN: "Writing.",
    LANG_HE: "כותב.",
}
NOTICE_WRITING_HEBREW = {
    LANG_EN: "Writing in Hebrew.",
    LANG_HE: "כותב בעברית.",
}
NOTICE_WRITING_ENGLISH = {
    LANG_EN: "Writing in English.",
    LANG_HE: "כותב באנגלית.",
}
NOTICE_STOPPED_WRITING = {
    LANG_EN: "Stopped writing. Still listening.",
    LANG_HE: "הפסקתי לכתוב. ממשיך להקשיב.",
}
NOTICE_NOT_IN_EDITABLE = {
    LANG_EN: "No editable field is focused. Say 'next to edit' to move into one.",
    LANG_HE: "אין שדה עריכה בפוקוס. אמור 'הבא לערוך' כדי לעבור לשדה עריכה.",
}
NOTICE_NO_EDITABLE_FIELDS = {
    LANG_EN: "There are no editable fields in this window.",
    LANG_HE: "אין שדות לעריכה בחלון הזה.",
}
NOTICE_NO_SELECTED_TEXT = {
    LANG_EN: "Please select text inside an editable field first.",
    LANG_HE: "יש לסמן טקסט בתוך שדה עריכה תחילה.",
}
PROMPT_REPLACE_TRANSLATION = {
    LANG_EN: "Replace the text with the translated text?",
    LANG_HE: "להחליף את הטקסט בתרגום?",
}
PROMPT_REPLACE_SPELLING = {
    LANG_EN: "Replace the selected text with the corrected text?",
    LANG_HE: "להחליף את הטקסט המסומן בטקסט המתוקן?",
}
PROMPT_REPLACE_IMPROVED = {
    LANG_EN: "Replace the selected text with the improved text?",
    LANG_HE: "להחליף את הטקסט המסומן בנוסח המשופר?",
}
PROMPT_SELECTED_UNCLEAR = {
    LANG_EN: "Text is selected. I wasn't sure what you want to do. Say read, translate, correct spelling, improve wording, or write.",
    LANG_HE: "יש טקסט מסומן. לא הייתי בטוח מה לבצע. אמור קרא, תרגם, תיקון שגיאות כתיב, שפר ניסוח, או כתוב.",
}
NOTICE_REPLACED = {
    LANG_EN: "Replaced.",
    LANG_HE: "הוחלף.",
}
NOTICE_KEPT_ORIGINAL = {
    LANG_EN: "Kept original text.",
    LANG_HE: "הטקסט המקורי נשמר.",
}
NOTICE_CANCELLED = {
    LANG_EN: "Cancelled.",
    LANG_HE: "בוטל.",
}
NOTICE_LLM_NOT_INSTALLED = {
    LANG_EN: "Local language model is not installed. Please install the diagram-reading component.",
    LANG_HE: "מודל השפה המקומי אינו מותקן.",
}
PROMPT_CMD_OR_WRITE = {
    LANG_EN: "Should I run that as a command, or write it as text? Say command, write, or cancel.",
    LANG_HE: "האם לבצע את זה כפקודה או לכתוב את זה כטקסט? אמור פקודה, כתוב, או בטל.",
}
NOTICE_BARGE_IN_UNCLEAR = {
    LANG_EN: "I didn't understand. Please repeat, or say continue to resume reading.",
    LANG_HE: "לא הבנתי. אנא חזור על הפקודה, או אמור המשך כדי להמשיך בהקראה.",
}
NOTICE_SPEED_FASTER = {
    LANG_EN: "Faster.",
    LANG_HE: "מהר יותר.",
}
NOTICE_SPEED_SLOWER = {
    LANG_EN: "Slower.",
    LANG_HE: "לאט יותר.",
}


def _clean_spoken_cmd(text: str) -> str:
    s = re.sub(r"[\u0591-\u05c7\u200e\u200f\u202a-\u202e\ufeff]", "", text or "")
    s = re.sub(r"[.,!?;:\"'״׳…\-]+", " ", s)
    return " ".join(s.split()).strip()


def match_spoken_describe_window(text: str) -> bool:
    """True for 'describe the focused window' / 'תאר את החלון שבפוקוס' (incl. 'שבפוסט')."""
    cleaned = _clean_spoken_cmd(text)
    if not cleaned:
        return False
    return bool(
        re.match(
            r"^(?:(?:please|can\s+you)\s+)?(?:describe|overview(?:\s+of)?)\s+(?:this|the)(?:\s+focused|\s+active|\s+current)?\s+windows?(?:\s+please)?$|"
            r"^(?:בבקשה\s+)?(?:תאר|תתאר)\s+(?:לי\s+)?(?:את\s+)?ה?חלון(?:\s+(?:שבפוקוס|שבפוסט|הפעיל|הנוכחי|הזה))?(?:\s+בבקשה)?$",
            cleaned,
            re.I,
        )
    )


def match_spoken_playback_nav(text: str) -> Optional[tuple]:
    """Match spoken playback commands (English & Hebrew):
    - ('forward', N) for 'forward', 'forward forward forward', 'forward 3', 'קדימה קדימה', ...
    - ('backward', N) for 'backward', 'backword', 'back', 'back back back', 'אחורה אחורה', ...
    - ('faster', N) for 'faster', 'fast', 'fast fast fast', 'faster faster', 'מהר יותר', 'מהר מהר'
    - ('slower', N) for 'slower', 'slover', 'slow', 'slow slow', 'לאט יותר', 'לאט לאט'
    - ('continue', 1) for 'continue', 'resume', 'keep reading', 'המשך', 'תמשיך'
    Returns None if not a playback command."""
    cleaned = _clean_spoken_cmd(text)
    if not cleaned:
        return None
    low = cleaned.lower()

    if re.match(
        r"^(?:please\s+)?(?:continue|resume|keep\s+reading|go\s+on)(?:\s+reading)?(?:\s+please)?$|"
        r"^(?:בבקשה\s+)?(?:המשך|תמשיך|להמשיך)(?:\s+(?:להקריא|לקרוא|בקריאה))?(?:\s+בבקשה)?$",
        low,
    ):
        return ("continue", 1)

    if re.match(
        r"^(?:please\s+)?(?:(?:read|speak|talk|go)\s+)?(?:faster|speed\s+up)(?:\s+please)?$|"
        r"^(?:בבקשה\s+)?(?:(?:קרא|תקרא|דבר|תדבר)\s+)?(?:מהר\s+יותר|יותר\s+מהר|הגבר\s+מהירות)(?:\s+בבקשה)?$",
        low,
    ):
        return ("faster", 1)
    if re.match(
        r"^(?:please\s+)?(?:(?:read|speak|talk|go)\s+)?(?:slower|slover|slow\s+down)(?:\s+please)?$|"
        r"^(?:בבקשה\s+)?(?:(?:קרא|תקרא|דבר|תדבר)\s+)?(?:לאט\s+יותר|יותר\s+לאט|האט\s+מהירות)(?:\s+בבקשה)?$",
        low,
    ):
        return ("slower", 1)

    tokens = [
        t for t in low.split()
        if t not in ("please", "בבקשה", "word", "words", "מילה", "מילים", "move", "skip", "jump", "go", "read", "speak", "יותר")
    ]
    if not tokens:
        return None

    fast_toks = {"fast", "faster", "quicker", "מהר"}
    slow_toks = {"slow", "slower", "slover", "לאט"}
    if all(t in fast_toks for t in tokens):
        return ("faster", min(4, len(tokens)))
    if all(t in slow_toks for t in tokens):
        return ("slower", min(4, len(tokens)))

    # Repeated or counted forward/backward jumps: "forward forward forward", "back back back", "קדימה קדימה", "back 3"
    fwd_toks = {"forward", "forwards", "next", "קדימה"}
    bwd_toks = {"backward", "backwards", "backword", "backwords", "back", "previous", "אחורה"}
    if all(t in fwd_toks for t in tokens):
        return ("forward", min(20, len(tokens)))
    if all(t in bwd_toks for t in tokens):
        return ("backward", min(20, len(tokens)))
    if len(tokens) == 2 and tokens[0] in fwd_toks and tokens[1].isdigit():
        n = int(tokens[1])
        if 1 <= n <= 20:
            return ("forward", n)
    if len(tokens) == 2 and tokens[0] in bwd_toks and tokens[1].isdigit():
        n = int(tokens[1])
        if 1 <= n <= 20:
            return ("backward", n)
    return None


def match_spoken_write_mode(text: str, in_editable: bool = False) -> Optional[tuple]:
    """Match explicit dictation mode commands (English & Hebrew):
    - ('stop_writing', None, '') for 'stop write' / 'stop writing' / 'הפסק לכתוב'
    - ('write_lang', 'he', '') for 'write in hebrew' / 'תכתוב בעברית'
    - ('write_lang', 'en', '') for 'write in english' / 'תכתוב באנגלית'
    - ('start_writing', None, inline_text) for 'write' / 'start writing' / 'start to write [text]' /
      'כתוב' / 'תכתוב' (and homophone 'right' when ``in_editable=True``)."""
    cleaned = _clean_spoken_cmd(text)
    if not cleaned:
        return None
    low = cleaned.lower()
    if re.match(
        r"^(?:please\s+)?(?:stop|end|quit|finish)\s+(?:to\s+)?(?:write|writing|right|dictate|dictating|type|typing)(?:\s+please)?$|"
        r"^(?:בבקשה\s+)?(?:(?:הפסק|תפסיק|עצור|תעצור)\s+(?:לכתוב|כתיבה|הכתבה)|סטופ\s+(?:רייט|רייטינג))(?:\s+בבקשה)?$",
        low,
    ):
        return ("stop_writing", None, "")
    if re.match(
        r"^(?:please\s+)?(?:(?:start|begin|stop|switch)\s+)?(?:to\s+)?(?:write|writing|writes|right|rights|type|typing|dictate|dictating|switch(?:\s+writing)?)?\s*(?:in\s+|to\s+)?hebrew(?:\s+please)?$|"
        r"^(?:בבקשה\s+)?(?:(?:(?:התחל|תתחיל)\s+)?(?:תכתוב|כתוב|לכתוב|עבור\s+לכתיבה)\s+בעברית|(?:סטארט\s+)?(?:רייט|ראית)\s+(?:אין|עם)\s+(?:היברו|היבו))(?:\s+בבקשה)?$",
        low,
    ):
        if not re.match(r"^(?:please\s+)?(?:(?:in|to)\s+)?hebrew(?:\s+please)?$", low):
            return ("write_lang", LANG_HE, "")
    if re.match(
        r"^(?:please\s+)?(?:(?:start|begin|stop|switch)\s+)?(?:to\s+)?(?:write|writing|writes|right|rights|type|typing|dictate|dictating|switch(?:\s+writing)?)?\s*(?:in\s+|to\s+)?english(?:\s+please)?$|"
        r"^(?:בבקשה\s+)?(?:(?:(?:התחל|תתחיל)\s+)?(?:תכתוב|כתוב|לכתוב|עבור\s+לכתיבה)\s+באנגלית|(?:סטארט\s+)?(?:רייט|ראית)\s+(?:אין|עם)\s+אינגליש)(?:\s+בבקשה)?$",
        low,
    ):
        if not re.match(r"^(?:please\s+)?(?:(?:in|to)\s+)?english(?:\s+please)?$", low):
            return ("write_lang", LANG_EN, "")
    if re.match(
        r"^(?:please\s+)?(?:(?:start|begin)(?:\s+to)?\s+)?(?:write|writing|dictate|dictating)(?:\s+please)?$|"
        r"^(?:please\s+)?(?:start|begin)(?:\s+to)?\s+(?:right|rights)(?:\s+please)?$|"
        r"^(?:בבקשה\s+)?(?:(?:התחל|תתחיל)\s+לכתוב|כתוב|תכתוב)(?:\s+בבקשה)?$",
        low,
    ):
        return ("start_writing", None, "")
    # Whisper frequently transcribes standalone English "write" as its homophone "right" / "Right?".
    # When keyboard focus is inside an editable box (and not already dictating), treat bare "right" as "write"!
    if in_editable and re.match(
        r"^(?:please\s+)?right(?:\s+please)?$",
        low,
    ):
        return ("start_writing", None, "")
    # Inline start-writing phrase followed immediately by text to dictate, e.g.
    # "start to write hello world" / "start writing hello world" / "התחל לכתוב שלום עולם"
    m_inline = re.match(
        r"^(?:please\s+)?(?:(?:start|begin)\s+(?:to\s+write|writing)|(?:התחל|תתחיל)\s+לכתוב)\s+(.+)$",
        cleaned,
        re.I,
    )
    if m_inline:
        inline_txt = m_inline.group(1).strip()
        if inline_txt:
            return ("start_writing", None, inline_txt)
    return None


def match_spoken_literal_write(text: str) -> Optional[str]:
    """When ALREADY in writing mode, saying 'write <command>' / 'כתוב <פקודה>' / 'תכתוב <פקודה>'
    writes <command> literally instead of executing it (e.g. 'write new line' -> 'new line',
    'write delete' -> 'delete'). Language switches ('write in Hebrew/English' / 'תכתוב בעברית/באנגלית')
    keep switching language unless doubled ('write write in Hebrew')."""
    raw = (text or "").strip()
    if not raw:
        return None
    wcmd = match_spoken_write_mode(raw, in_editable=False)
    if wcmd is not None and wcmd[0] == "write_lang":
        return None
    m = re.match(r"^(?:write|כתוב|תכתוב)[\s:,\-]+(.+)$", raw, re.I)
    if not m:
        return None
    lit = m.group(1).strip()
    # Strip trailing period Whisper often adds to short 2-word commands like "Write delete." -> "delete"
    if lit.endswith(".") and not lit.endswith(".."):
        lit = lit[:-1].strip()
    return lit or None


def match_spoken_new_line(text: str) -> bool:
    """True for 'new line' / 'next line' / 'שורה חדשה' / 'שורה הבאה' / 'לשורה הבאה' / 'רד שורה'."""
    cleaned = _clean_spoken_cmd(text)
    if not cleaned:
        return False
    low = cleaned.lower()
    return bool(
        re.match(
            r"^(?:(?:please|go\s+to|move\s+to)\s+)?(?:a\s+|the\s+)?(?:new\s*(?:line|row)|next\s+(?:line|row))(?:\s+please)?$|"
            r"^(?:בבקשה\s+)?(?:(?:עבור\s+ל|עבור\s+)?(?:שורה\s+חדשה|ל?שורה\s+ה?באה)|(?:רד|תרד)\s+שורה)(?:\s+בבקשה)?$",
            low,
        )
    )


def match_spoken_delete(text: str) -> bool:
    """True for 'delete' / 'delete last word' / 'erase' / 'מחק' / 'תמחק' / 'מחיקה'."""
    cleaned = _clean_spoken_cmd(text)
    if not cleaned:
        return False
    low = cleaned.lower()
    return bool(
        re.match(
            r"^(?:please\s+)?(?:delete|erase)(?:\s+(?:that|it|last\s+word|the\s+last\s+word|word|last))?(?:\s+please)?$|"
            r"^(?:בבקשה\s+)?(?:מחק|תמחק|למחוק|מחיקה)(?:\s+(?:את\s+)?(?:זה|מילה|המילה\s+האחרונה|מילה\s+אחרונה|אחרון))?(?:\s+בבקשה)?$",
            low,
        )
    )


def match_spoken_help(text: str) -> Optional[tuple]:
    """Match voice help requests (English & Hebrew):
    - ('full', '') for 'help please' / 'עזרה בבקשה' / 'voice help' / 'list voice commands'
    - ('topic', '<topic>') for 'help with <topic>' / 'עזרה עם <נושא>' / 'עזרה ב<נושא>'."""
    cleaned = _clean_spoken_cmd(text)
    if not cleaned:
        return None
    low = cleaned.lower()
    m_topic_en = re.match(
        r"^(?:please\s+)?help(?:\s+me)?\s+(?:with|about|on|for)\s+(.+?)(?:\s+please)?$",
        low,
    )
    if m_topic_en:
        topic = m_topic_en.group(1).strip()
        if topic:
            return ("topic", topic)
    m_topic_he = re.match(
        r"^(?:בבקשה\s+)?עזרה\s+(?:עם|לגבי|על|בנושא)\s+(.+?)(?:\s+בבקשה)?$",
        cleaned,
    )
    if m_topic_he:
        topic = m_topic_he.group(1).strip()
        if topic:
            return ("topic", topic)
    m_topic_he_b = re.match(
        r"^(?:בבקשה\s+)?עזרה\s+ב(.+?)(?:\s+בבקשה)?$",
        cleaned,
    )
    if m_topic_he_b:
        topic = m_topic_he_b.group(1).strip()
        if topic and topic != "בקשה":
            return ("topic", topic)
    if re.match(
        r"^(?:please\s+)?(?:help\s+please|please\s+help|voice\s+help|help\s+commands|list\s+(?:all\s+)?(?:voice\s+)?commands)(?:\s+please)?$|"
        r"^(?:בבקשה\s+)?(?:עזרה\s+בבקשה|בבקשה\s+עזרה|עזרה\s+קולית|רשימת\s+(?:כל\s+)?ה?פקודות)(?:\s+בבקשה)?$",
        low,
    ):
        return ("full", "")
    return None


def match_spoken_edit_nav(text: str) -> Optional[str]:
    """Match 'next to edit' / 'הבא לערוך' -> 'next', and 'previous to edit' / 'הקודם לערוך' -> 'prev'."""
    cleaned = _clean_spoken_cmd(text)
    if not cleaned:
        return None
    low = cleaned.lower()
    if re.match(
        r"^(?:(?:please|go\s+to|move\s+to)\s+)?(?:the\s+)?next\s+(?:to\s+edit|edit(?:able)?(?:\s+(?:area|box|field))?|field|input|text\s*box)(?:\s+please)?$|"
        r"^(?:בבקשה\s+)?(?:(?:עבור\s+ל|גש\s+ל)?(?:הבא\s+(?:לערוך|לעריכה)|ה?שדה\s+(?:ה?עריכה\s+)?ה?בא|אזור\s+עריכה\s+ה?בא))(?:\s+בבקשה)?$",
        low,
    ):
        return "next"
    if re.match(
        r"^(?:(?:please|go\s+to|move\s+to)\s+)?(?:the\s+)?prev(?:ious)?\s+(?:to\s+edit|edit(?:able)?(?:\s+(?:area|box|field))?|field|input|text\s*box)(?:\s+please)?$|"
        r"^(?:בבקשה\s+)?(?:(?:עבור\s+ל|גש\s+ל)?(?:הקודם\s+(?:לערוך|לעריכה)|ה?שדה\s+(?:ה?עריכה\s+)?ה?קודם|אזור\s+עריכה\s+ה?קודם))(?:\s+בבקשה)?$",
        low,
    ):
        return "prev"
    return None


def match_spoken_text_edit_cmd(text: str) -> Optional[dict]:
    """Match selected-text commands (English & Hebrew):
    - read selected text / קרא את הטקסט המסומן
    - spelling correction / correct spelling errors / תיקון שגיאות כתיב
    - improve wording / improve text / שפר ניסוח / שפר את הטקסט
    - translate [to hebrew|english] (without a section reference)"""
    cleaned = _clean_spoken_cmd(text)
    if not cleaned:
        return None
    low = cleaned.lower()
    if re.match(
        r"^(?:(?:please|can\s+you)\s+)?read(?:\s+(?:it|this|that|aloud|out\s+loud|(?:the\s+)?(?:selected\s+)?text))?(?:\s+aloud)?(?:\s+please)?$|"
        r"^(?:בבקשה\s+)?(?:קרא|תקרא|תקריא|לקרוא|להקריא)(?:\s+(?:לי\s+)?(?:את\s+)?(?:זה|ה?טקסט(?:\s+ה?מסומן)?|ה?מסומן))?(?:\s+בבקשה)?$",
        low,
    ):
        return {"cmd": "read_selection"}
    if re.match(
        r"^(?:(?:please|can\s+you)\s+)?(?:spelling\s+correction|correct\s+(?:the\s+)?spelling(?:\s+(?:errors|mistakes))?|fix\s+(?:the\s+)?(?:spelling(?:\s+(?:errors|mistakes))?|typos)|spell\s*check|check\s+(?:the\s+)?spelling)(?:\s+please)?$|"
        r"^(?:בבקשה\s+)?(?:תיקון\s+שגיאות(?:\s+ה?כתיב)?|(?:תקן|תתקן|לתקן)\s+(?:את\s+)?(?:שגיאות(?:\s+ה?כתיב)?|ה?כתיב|ה?איות)|בדיקת\s+איות)(?:\s+בבקשה)?$",
        low,
    ):
        return {"cmd": "spelling"}
    if re.match(
        r"^(?:(?:please|can\s+you)\s+)?(?:improve\s+(?:the\s+|this\s+)?(?:wording|wirding|phrasing|text|writing)|improve\s+(?:this|it)|better\s+wording|rephrase(?:\s+(?:this|it|(?:the\s+)?(?:selected\s+)?text))?|rewrite(?:\s+(?:this|it|(?:the\s+)?(?:selected\s+)?text))?)(?:\s+please)?$|"
        r"^(?:בבקשה\s+)?(?:(?:שפר|תשפר|לשפר)\s+(?:את\s+)?(?:ה?ניסוח|ה?טקסט(?:\s+ה?מסומן)?|זה)|(?:נסח|תנסח|לנסח)\s+(?:את\s+זה\s+)?מחדש)(?:\s+בבקשה)?$",
        low,
    ):
        return {"cmd": "improve"}
    if re.match(
        r"^(?:(?:please|can\s+you)\s+)?translate(?:\s+(?:it|this|that|(?:the\s+)?(?:selected\s+)?text))?(?:\s+(?:to|into|in)\s+(hebrew|english))?(?:\s+please)?$|"
        r"^(?:בבקשה\s+)?(?:תרגם|תתרגם|לתרגם|תרגום)(?:\s+(?:לי\s+)?(?:את\s+)?(?:זה|ה?טקסט(?:\s+ה?מסומן)?|ה?מסומן))?(?:\s+(לעברית|לאנגלית))?(?:\s+בבקשה)?$",
        low,
    ):
        t_lang = None
        if re.search(r"\bhebrew\b|לעברית", low):
            t_lang = LANG_HE
        elif re.search(r"\benglish\b|לאנגלית", low):
            t_lang = LANG_EN
        return {"cmd": "translate_selection", "target_lang": t_lang}
    return None


def guess_selected_text_cmd(text: str, language: str = LANG_EN) -> Optional[tuple]:
    """When text is selected and the spoken utterance is ambiguous or phrased loosely, guess the
    closest selected-text command and return ``(cmd_dict, confirmation_prompt)`` so the tool ALWAYS
    asks for confirmation before acting."""
    cleaned = _clean_spoken_cmd(text)
    if not cleaned:
        return None
    low = cleaned.lower()
    he = norm_lang(language) == LANG_HE
    # Loose translation hints (e.g. "in hebrew", "to english", "change to hebrew", "בעברית", "לאנגלית")
    if re.search(r"\b(?:to|in|into)\s+hebrew\b|לעברית|בעברית", low):
        prompt = (
            "האם התכוונת לתרגם את הטקסט המסומן לעברית? אמור כן או לא."
            if he else
            "Did you mean to translate the selected text to Hebrew? Say yes or no."
        )
        return ({"cmd": "translate_selection", "target_lang": LANG_HE}, prompt)
    if re.search(r"\b(?:to|in|into)\s+english\b|לאנגלית|באנגלית", low):
        prompt = (
            "האם התכוונת לתרגם את הטקסט המסומן לאנגלית? אמור כן או לא."
            if he else
            "Did you mean to translate the selected text to English? Say yes or no."
        )
        return ({"cmd": "translate_selection", "target_lang": LANG_EN}, prompt)
    if re.search(r"\b(?:translate|translation)\b|תרגם|תרגום", low):
        prompt = (
            "האם התכוונת לתרגם את הטקסט המסומן? אמור כן או לא."
            if he else
            "Did you mean to translate the selected text? Say yes or no."
        )
        return ({"cmd": "translate_selection", "target_lang": None}, prompt)
    # Loose spelling hints (e.g. "fix mistakes", "check errors", "תקן טעויות", "בדוק שגיאות")
    if re.search(r"\b(?:spell\w*|typo\w*|error\w*|mistake\w*|fix\s+(?:this|it))\b|שגיא|טעות|טעויות|איות|כתיב", low):
        prompt = (
            "האם התכוונת לתקן שגיאות כתיב בטקסט המסומן? אמור כן או לא."
            if he else
            "Did you mean to correct spelling errors in the selected text? Say yes or no."
        )
        return ({"cmd": "spelling"}, prompt)
    # Loose improve-wording hints (e.g. "make it better", "polish", "סדר את הניסוח", "שפר")
    if re.search(r"\b(?:improve|better|polish|rephrase|rewrite|wording|phrasing)\b|ניסוח|שפר|לשפר|מחדש|סדר\s+את", low):
        prompt = (
            "האם התכוונת לשפר את הניסוח של הטקסט המסומן? אמור כן או לא."
            if he else
            "Did you mean to improve the wording of the selected text? Say yes or no."
        )
        return ({"cmd": "improve"}, prompt)
    # Loose read hints (e.g. "say it", "speak this", "הקרא", "קריאה")
    if re.search(r"\b(?:read|speak|say\s+(?:it|this))\b|קרא|קריאה|הקרא", low):
        prompt = (
            "האם התכוונת שאקריא את הטקסט המסומן? אמור כן או לא."
            if he else
            "Did you mean for me to read the selected text? Say yes or no."
        )
        return ({"cmd": "read_selection"}, prompt)
    return None


def match_spoken_confirm(text: str) -> Optional[str]:
    """Parse short confirmation replies: 'yes', 'no', 'command', 'write', '1', '2', '3'."""
    cleaned = _clean_spoken_cmd(text).lower()
    if not cleaned:
        return None
    toks = cleaned.split()
    if any(t in ("cancel", "no", "nope", "dont", "keep", "לא", "בטל", "ביטול") for t in toks):
        return "no"
    if any(t in ("command", "run", "execute", "פקודה", "בצע", "תבצע") for t in toks):
        return "command"
    if any(t in ("write", "type", "text", "כתוב", "תכתוב", "טקסט") for t in toks):
        return "write"
    if any(t in ("1", "one", "first", "אחת", "אחד", "ראשון", "ראשונה") for t in toks):
        return "1"
    if any(t in ("2", "two", "second", "שתיים", "שניים", "שני", "שנייה", "שניה") for t in toks):
        return "2"
    if any(t in ("3", "three", "third", "שלוש", "שלושה", "שלישי", "שלישית") for t in toks):
        return "3"
    if any(t in ("yes", "yeah", "yep", "yup", "ya", "yah", "ken", "sure", "ok", "okay", "confirm", "replace", "כן", "בטח", "ברור", "נכון", "אוקיי", "אוקי", "אישור", "החלף", "תחליף", "יס", "יאס") for t in toks):
        return "yes"
    return None

_SPOKEN_BROWSER_BACK_RE = re.compile(
    r"^(?:please\s+)?(?:(?:click|go(?:\s+to)?)\s+)?(?:back(?:\s+page)?|previous\s+page|go\s+back|achora|akhora|ahora)(?:\s+please)?$|"
    r"^(?:בבקשה\s+)?(?:(?:לחץ|תלחץ)\s+)?(?:(?:חזור|תחזור|לחזור)(?:\s+אחורה)?|(?:לך|תלך|עבור|תעבור)\s+אחורה|ל?אחורה|אחורנית|ל?ה?(?:עמוד|דף)\s+ה?קודם)(?:\s+בבקשה)?$",
    re.I,
)
_SPOKEN_BROWSER_FORWARD_RE = re.compile(
    r"^(?:please\s+)?(?:(?:click|go(?:\s+to)?)\s+)?(?:forward(?:\s+page)?|next\s+page|go\s+forward|kadima|qadima)(?:\s+please)?$|"
    r"^(?:בבקשה\s+)?(?:(?:לחץ|תלחץ)\s+)?(?:(?:המשך|תמשיך|להמשיך|התקדם|תתקדם|להתקדם|לך|תלך|עבור|תעבור)\s+קדימה|התקדם|תתקדם|ל?קדימה|ל?ה?(?:עמוד|דף)\s+ה?בא)(?:\s+בבקשה)?$",
    re.I,
)


def match_spoken_browser_nav(text: str) -> Optional[str]:
    """Return ``'back'`` or ``'forward'`` if ``text`` is a spoken browser navigation command
    in English or Hebrew (e.g. 'back', 'forward', 'אחורה', 'קדימה'), else ``None``."""
    if not text:
        return None
    # Strip Hebrew nikkud, directional marks, and punctuation before matching.
    cleaned = re.sub(r"[\u0591-\u05c7\u200e\u200f\u202a-\u202e\ufeff]", "", text)
    cleaned = re.sub(r"[.,!?;:\"'״׳…\-]+", " ", cleaned)
    cleaned = " ".join(cleaned.split()).strip()
    if not cleaned:
        return None
    if _SPOKEN_BROWSER_BACK_RE.match(cleaned):
        return "back"
    if _SPOKEN_BROWSER_FORWARD_RE.match(cleaned):
        return "forward"
    return None


_SCROLL_SMALL_RE = re.compile(r"\b(?:a\s+little|a\s+bit|slightly|little|bit)\b|(?:קצת|מעט)", re.I)
_SCROLL_LARGE_RE = re.compile(
    r"\b(?:a\s+lot|more|much|far|page|full\s+page|screen)\b|(?:הרבה|עוד|מאוד|עמוד|דף)",
    re.I,
)
_SPOKEN_BROWSER_SCROLL_PATTERNS = (
    (
        "top",
        re.compile(
            r"^(?:(?:please|can\s+you)\s+)?(?:(?:scroll|go|jump|move)\s+(?:all\s+the\s+way\s+)?to\s+(?:the\s+)?top(?:\s+of\s+(?:the\s+)?page)?|top\s+of\s+(?:the\s+)?page)(?:\s+please)?$|"
            r"^(?:בבקשה\s+)?(?:(?:גלול|תגלול|לגלול|גלילה|עלה|תעלה|חזור|תחזור)\s+)?(?:לראש\s+ה?(?:עמוד|דף)|לתחילת\s+ה?(?:עמוד|דף)|להתחלת\s+ה?(?:עמוד|דף)|להתחלה)(?:\s+בבקשה)?$",
            re.I,
        ),
    ),
    (
        "bottom",
        re.compile(
            r"^(?:(?:please|can\s+you)\s+)?(?:(?:scroll|go|jump|move)\s+(?:all\s+the\s+way\s+)?to\s+(?:the\s+)?bottom(?:\s+of\s+(?:the\s+)?page)?|bottom\s+of\s+(?:the\s+)?page)(?:\s+please)?$|"
            r"^(?:בבקשה\s+)?(?:(?:גלול|תגלול|לגלול|גלילה|רד|תרד|לך|תלך)\s+)?(?:לתחתית\s+ה?(?:עמוד|דף)|לסוף\s+ה?(?:עמוד|דף)|לסוף)(?:\s+בבקשה)?$",
            re.I,
        ),
    ),
    (
        "down",
        re.compile(
            r"^(?:(?:please|can\s+you)\s+)?(?:(?:scroll|move|go)\s+(?:the\s+page\s+)?down|page\s+down|down)(?:\s+(?:a\s+little|a\s+bit|slightly|more|a\s+lot|one\s+page|a\s+page))?(?:\s+please)?$|"
            r"^(?:בבקשה\s+)?(?:(?:גלול|תגלול|לגלול|גלילה|רד|תרד|המשך)\s+(?:קצת\s+|מעט\s+|עוד\s+|הרבה\s+)?למטה|(?:רד|תרד)|(?:עמוד|דף)\s+למטה|למטה)(?:\s+(?:קצת|מעט|עוד|הרבה))?(?:\s+בבקשה)?$",
            re.I,
        ),
    ),
    (
        "up",
        re.compile(
            r"^(?:(?:please|can\s+you)\s+)?(?:(?:scroll|move|go)\s+(?:the\s+page\s+)?up|page\s+up|up)(?:\s+(?:a\s+little|a\s+bit|slightly|more|a\s+lot|one\s+page|a\s+page))?(?:\s+please)?$|"
            r"^(?:בבקשה\s+)?(?:(?:גלול|תגלול|לגלול|גלילה|עלה|תעלה)\s+(?:קצת\s+|מעט\s+|עוד\s+|הרבה\s+)?למעלה|(?:עלה|תעלה)|(?:עמוד|דף)\s+למעלה|למעלה)(?:\s+(?:קצת|מעט|עוד|הרבה))?(?:\s+בבקשה)?$",
            re.I,
        ),
    ),
    (
        "left",
        re.compile(
            r"^(?:(?:please|can\s+you)\s+)?(?:scroll|move|go)\s+(?:the\s+page\s+)?(?:to\s+the\s+)?left(?:\s+(?:a\s+little|a\s+bit|slightly|more|a\s+lot))?(?:\s+please)?$|"
            r"^(?:בבקשה\s+)?(?:(?:גלול|תגלול|לגלול|גלילה|זוז|תזוז|לך|תלך)\s+(?:קצת\s+|מעט\s+|עוד\s+|הרבה\s+)?(?:שמאלה|לשמאל)|שמאלה|לשמאל)(?:\s+(?:קצת|מעט|עוד|הרבה))?(?:\s+בבקשה)?$",
            re.I,
        ),
    ),
    (
        "right",
        re.compile(
            r"^(?:(?:please|can\s+you)\s+)?(?:scroll|move|go)\s+(?:the\s+page\s+)?(?:to\s+the\s+)?right(?:\s+(?:a\s+little|a\s+bit|slightly|more|a\s+lot))?(?:\s+please)?$|"
            r"^(?:בבקשה\s+)?(?:(?:גלול|תגלול|לגלול|גלילה|זוז|תזוז|לך|תלך)\s+(?:קצת\s+|מעט\s+|עוד\s+|הרבה\s+)?(?:ימינה|לימין)|ימינה|לימין)(?:\s+(?:קצת|מעט|עוד|הרבה))?(?:\s+בבקשה)?$",
            re.I,
        ),
    ),
)


def match_spoken_browser_scroll(text: str) -> Optional[tuple]:
    """Return ``(direction, amount)`` where ``direction`` is in
    ``('down', 'up', 'left', 'right', 'top', 'bottom')`` and ``amount`` is in
    ``('small', 'normal', 'large')`` for English or Hebrew scroll instructions, else ``None``."""
    if not text:
        return None
    cleaned = re.sub(r"[\u0591-\u05c7\u200e\u200f\u202a-\u202e\ufeff]", "", text)
    cleaned = re.sub(r"[.,!?;:\"'״׳…\-]+", " ", cleaned)
    cleaned = " ".join(cleaned.split()).strip()
    if not cleaned:
        return None
    for direction, pattern in _SPOKEN_BROWSER_SCROLL_PATTERNS:
        if pattern.match(cleaned):
            if direction in ("top", "bottom"):
                amount = "normal"
            elif _SCROLL_SMALL_RE.search(cleaned):
                amount = "small"
            elif _SCROLL_LARGE_RE.search(cleaned):
                amount = "large"
            else:
                amount = "normal"
            return direction, amount
    return None


def _default_browser_scroll(
    hwnd: int,
    direction: str,
    amount: str = "normal",
    doc_rect: Optional[tuple] = None,
) -> bool:
    """Scroll browser window ``hwnd`` vertically or horizontally (down/up/left/right/top/bottom)
    using per-monitor-v2 DPI-aware mouse wheel events at the center of the web document viewport,
    preserving the user's cursor position."""
    import ctypes
    import ctypes.wintypes as wt
    from src.screen_images import per_monitor_dpi, window_rect

    MOUSEEVENTF_WHEEL = 0x0800
    MOUSEEVENTF_HWHEEL = 0x1000
    WHEEL_DELTA = 120
    notches_map = {"small": 2, "normal": 5, "large": 10}
    notches = notches_map.get(amount, 5)

    try:
        with per_monitor_dpi():
            user32 = ctypes.windll.user32
            rect = doc_rect
            if not rect or len(rect) != 4 or (rect[2] - rect[0]) < 80 or (rect[3] - rect[1]) < 80:
                rect = window_rect(hwnd) if hwnd else None
            if not rect or len(rect) != 4 or (rect[2] - rect[0]) <= 0 or (rect[3] - rect[1]) <= 0:
                return False
            cx = (rect[0] + rect[2]) // 2
            cy = (rect[1] + rect[3]) // 2
            if hwnd:
                try:
                    if user32.GetForegroundWindow() != hwnd:
                        user32.SetForegroundWindow(hwnd)
                        time.sleep(0.04)
                except Exception:
                    pass
            old_pt = wt.POINT()
            have_old = bool(user32.GetCursorPos(ctypes.byref(old_pt)))
            try:
                user32.SetCursorPos(int(cx), int(cy))
                time.sleep(0.02)
                if direction in ("top", "bottom"):
                    sign = 1 if direction == "top" else -1
                    step = ctypes.c_uint32(sign * WHEEL_DELTA * 8).value
                    for _ in range(5):
                        user32.mouse_event(MOUSEEVENTF_WHEEL, 0, 0, step, 0)
                        time.sleep(0.015)
                elif direction in ("up", "down"):
                    sign = 1 if direction == "up" else -1
                    delta = ctypes.c_uint32(sign * WHEEL_DELTA * notches).value
                    user32.mouse_event(MOUSEEVENTF_WHEEL, 0, 0, delta, 0)
                elif direction in ("left", "right"):
                    # Win32 MOUSEEVENTF_HWHEEL: positive scrolls right, negative scrolls left.
                    sign = 1 if direction == "right" else -1
                    delta = ctypes.c_uint32(sign * WHEEL_DELTA * notches).value
                    user32.mouse_event(MOUSEEVENTF_HWHEEL, 0, 0, delta, 0)
                else:
                    return False
            finally:
                if have_old:
                    try:
                        user32.SetCursorPos(int(old_pt.x), int(old_pt.y))
                    except Exception:
                        pass
        logging.info(f"Browser scroll ({direction}, amount={amount}) executed at ({cx}, {cy}) on hwnd={hwnd}.")
        return True
    except Exception as e:
        logging.error(f"Browser scroll ({direction}) failed: {e!r}")
        return False


def _default_browser_navigate(hwnd: int, direction: str) -> bool:
    """Trigger Go Back / Go Forward in browser window ``hwnd`` using Win32 WM_APPCOMMAND
    (works across Chrome, Edge, Firefox, Brave, Opera, Vivaldi regardless of UI language or held
    Ctrl/Alt modifiers), with VK_BROWSER_BACK / VK_BROWSER_FORWARD fallback."""
    import ctypes
    import ctypes.wintypes as wt

    WM_APPCOMMAND = 0x0319
    APPCOMMAND_BROWSER_BACKWARD = 1
    APPCOMMAND_BROWSER_FORWARD = 2
    SMTO_ABORTIFHUNG = 0x0002
    VK_BROWSER_BACK = 0xA6
    VK_BROWSER_FORWARD = 0xA7
    KEYEVENTF_KEYUP = 0x0002

    is_back = direction == "back"
    cmd = APPCOMMAND_BROWSER_BACKWARD if is_back else APPCOMMAND_BROWSER_FORWARD
    vk = VK_BROWSER_BACK if is_back else VK_BROWSER_FORWARD
    try:
        user32 = ctypes.windll.user32
        if hwnd:
            result = ctypes.c_size_t(0)
            ok = user32.SendMessageTimeoutW(
                wt.HWND(hwnd),
                wt.UINT(WM_APPCOMMAND),
                wt.WPARAM(hwnd),
                wt.LPARAM(cmd << 16),
                wt.UINT(SMTO_ABORTIFHUNG),
                wt.UINT(300),
                ctypes.byref(result),
            )
            if ok and result.value:
                logging.info(f"Browser navigation ({direction}) executed via WM_APPCOMMAND on hwnd={hwnd}.")
                return True
        # Fallback: hardware browser Back / Forward virtual key (does not depend on Ctrl/Alt state)
        user32.keybd_event(vk, 0, 0, 0)
        time.sleep(0.02)
        user32.keybd_event(vk, 0, KEYEVENTF_KEYUP, 0)
        logging.info(f"Browser navigation ({direction}) executed via VK_BROWSER_{'BACK' if is_back else 'FORWARD'}.")
        return True
    except Exception as e:
        logging.error(f"Browser navigation ({direction}) failed: {e!r}")
        return False

_YES_WORDS_EN = frozenset({"yes", "yeah", "yep", "yup", "ya", "yah", "sure", "click"})
_YES_WORDS_HE = frozenset({"כן", "בטח", "קליק", "לחץ", "תלחץ"})
_NO_WORDS_ALL = frozenset({"no", "not", "dont", "skip", "next", "cancel", "stop", "לא", "הבא", "דלג", "בטל", "עצור"})


def is_click_yes(text: str, language: str) -> bool:
    """True when ``text`` is an affirmative 'yes' (English) or 'כן' (Hebrew) for ``language``
    — including repeated confirmations like 'Yes, yes.' or 'כן, כן.'."""
    cleaned = re.sub(r"[^\w\s\u0590-\u05ff]", " ", (text or "").strip().lower())
    tokens = [t for t in cleaned.split() if t]
    if not tokens:
        return False
    if any(t in _NO_WORDS_ALL for t in tokens):
        return False
    if norm_lang(language) == LANG_HE:
        return any(t in _YES_WORDS_HE for t in tokens)
    return any(t in _YES_WORDS_EN for t in tokens)


def _default_click_window_control(hwnd: int, ctrl) -> bool:
    """Left-click the center of ``ctrl.rect`` inside browser window ``hwnd`` using per-monitor-v2
    DPI-aware physical coordinates (matching UIA ``CurrentBoundingRectangle`` on scaled displays)."""
    import ctypes
    from src.screen_images import per_monitor_dpi

    rect = getattr(ctrl, "rect", None)
    if not rect or len(rect) != 4:
        return False
    left, top, right, bottom = rect
    if right <= left or bottom <= top:
        return False
    cx = (left + right) // 2
    cy = (top + bottom) // 2
    try:
        with per_monitor_dpi():
            user32 = ctypes.windll.user32
            if hwnd:
                try:
                    if user32.GetForegroundWindow() != hwnd:
                        user32.SetForegroundWindow(hwnd)
                        time.sleep(0.05)
                except Exception:
                    pass
            user32.SetCursorPos(int(cx), int(cy))
            time.sleep(0.03)
            user32.mouse_event(0x0002, 0, 0, 0, 0)  # MOUSEEVENTF_LEFTDOWN
            time.sleep(0.03)
            user32.mouse_event(0x0004, 0, 0, 0, 0)  # MOUSEEVENTF_LEFTUP
            logging.info(f"Ctrl+Alt+N: physical mouse click sent at ({cx}, {cy}).")
        return True
    except Exception as e:
        logging.error(f"Ctrl+Alt+N: failed to click link at ({cx}, {cy}): {e!r}")
        return False

_SPOKEN_STOP_LISTENING_RE = re.compile(
    r"^(?:please\s+)?(?:stop|quit|exit|end)\s+listening[\s.!?]*$|"
    r"^(?:בבקשה\s+)?(?:תפסיק|הפסק|עצור|מפסיק)\s+להקשיב[\s.!?]*$",
    re.I,
)
_SPOKEN_STOP_SPEECH_RE = re.compile(
    r"^(?:please\s+)?(?:stop(?:\s+(?:reading|talking|speaking))?|be\s+quiet|quiet|silence|shut\s+up)[\s.!?]*$|"
    r"^(?:בבקשה\s+)?(?:עצור|תעצור|תפסיק(?:\s+להקריא)?|הפסק(?:\s+להקריא)?|שקט)[\s.!?]*$",
    re.I,
)



class ReadAloudService:
    r"""Coordinates hotkey triggering, text capture, and speech synthesis.
    Shortcuts:
    - Ctrl + Alt + R     : Read highlighted text aloud / Stop speech
    - Ctrl + Alt + T     : Translate highlighted text into the keyboard language and read it
                           (text already in the keyboard language is read as-is)
    - Ctrl + Alt + Enter : Pause / Resume ongoing speech
    - Ctrl + Alt + Up    : Increase speech speed (+1, max 10)
    - Ctrl + Alt + Down  : Decrease speech speed (-1, min -10)
    - Ctrl + Alt + Right : Skip one word forward (accumulates on sequence of clicks)
    - Ctrl + Alt + Left  : Move back one word and re-read it (accumulates on sequence of clicks)
    - Ctrl + Alt + D     : Describe the currently focused window at a high level (keyboard language)
    - Ctrl + Alt + L     : Toggle listening for verbal requests about the focused window (30 s silence timeout)
    - Ctrl + Alt + \     : Toggle shortcut passthrough mode (release all hotkeys to focused app)

    Images inside a selection are described in place, on this computer (src/image_language.py
    has the language rule). With nothing selected, Ctrl+Alt+R / Ctrl+Alt+T describe the image
    under the mouse pointer, read an unselectable UI element under the pointer (buttons, dropdowns,
    tabs, labels, user-select:none areas) as if it were selected text, or describe a picture
    copied to the clipboard in the last minute.
    """

    def __init__(
        self,
        engine: Optional[SpeechEngine] = None,
        capturer: Optional[TextCapturer] = None,
        hotkey_mgr: Optional[HotkeyManager] = None,
        feedback_beeps: bool = True,
        debounce_delay: float = 0.22,
        translator: Optional[TranslationService] = None,
        keyboard_language_fn: Callable[[], str] = keyboard_language,
        image_describer=None,
        screen_finder=None,
        clipboard_watcher=None,
        window_inspector=None,
        window_assistant=None,
        voice_listener=None,
        silence_timeout_s: Optional[float] = None,
        click_link_fn: Optional[Callable[[int, object], bool]] = None,
        link_confirm_timeout_s: float = LINK_CONFIRM_LISTEN_SECONDS,
        doc_clear_delay: float = 1.0,
        browser_nav_fn: Optional[Callable[[int, str], bool]] = None,
        browser_scroll_fn: Optional[Callable[..., bool]] = None,
        browser_select_fn: Optional[Callable[[int, str], object]] = None,
        shortcuts_config: Optional[dict] = None,
        shortcuts_path: str = "",
    ):
        self.engine = engine or SpeechEngine()
        self.capturer = capturer or TextCapturer()
        self.hotkey_mgr = hotkey_mgr or HotkeyManager()
        if shortcuts_config is not None:
            self._shortcuts: dict = dict(DEFAULT_SHORTCUTS)
            for k, v in shortcuts_config.items():
                if k in self._shortcuts and isinstance(v, str) and parse_shortcut(v) is not None:
                    self._shortcuts[k] = v
        else:
            self._shortcuts = load_shortcuts_config(shortcuts_path)
        self._translator = translator
        self._image_describer = image_describer
        # On-screen images (UI Automation) and clipboard freshness: only real by default with the
        # real TextCapturer (unit tests with mocked capturers never touch the real screen).
        self._screen_finder = screen_finder
        self._clipboard_watcher = clipboard_watcher
        self._window_inspector = window_inspector
        self._window_assistant = window_assistant
        self._voice_listener = voice_listener
        self._silence_timeout_s = silence_timeout_s
        self._last_window_snapshot = None
        self._listening = False
        self._listen_lock = threading.Lock()
        self._listen_stop: Optional[threading.Event] = None
        self._listen_thread: Optional[threading.Thread] = None
        self._voice_answer_cancel: Optional[threading.Event] = None
        self._click_link_fn = click_link_fn or _default_click_window_control
        self._browser_nav_fn = browser_nav_fn or _default_browser_navigate
        self._browser_scroll_fn = browser_scroll_fn or _default_browser_scroll
        self._browser_select_fn = browser_select_fn
        self._link_confirm_timeout_s = link_confirm_timeout_s
        self._doc_clear_delay = doc_clear_delay
        self._doc_lock = threading.Lock()
        self._doc_gen = 0
        self._browser_nav_hooked = False
        self._focus_watcher_stop: Optional[threading.Event] = None
        self._focus_watcher_thread: Optional[threading.Thread] = None
        self._navigating_links = False
        self._link_nav_lock = threading.Lock()
        self._link_nav_stop: Optional[threading.Event] = None
        self._link_step_stop: Optional[threading.Event] = None
        self._link_pending_cmd: Optional[str] = None
        self._link_yes_hooked = False
        self._link_yes_he_hooked = False
        self._link_nav_thread: Optional[threading.Thread] = None
        self._replace_confirm_lock = threading.Lock()
        self._replace_confirm_ev: Optional[threading.Event] = None
        self._replace_confirm_yes = False
        self._writing_mode = False
        self._dictation_lang: Optional[str] = None
        self._active_section = None
        self._voice_barge_in_active = False
        if self._clipboard_watcher is None and isinstance(self.capturer, TextCapturer):
            from src.clipboard_watch import ClipboardImageWatcher

            self._clipboard_watcher = ClipboardImageWatcher()
        if self._clipboard_watcher is not None and hasattr(self.capturer, "clipboard_watcher"):
            self.capturer.clipboard_watcher = self._clipboard_watcher
        self._keyboard_language = keyboard_language_fn
        self.feedback_beeps = feedback_beeps
        self._active = False
        self._passthrough_active = False
        self._current_doc: Optional[TextDocument] = None
        self._nav_hooked: bool = False
        self._debouncer = NavigationDebouncer(
            on_flush=self._apply_word_navigation,
            debounce_delay=debounce_delay,
        )

    def is_navigation_hooked(self) -> bool:
        """Return True if word navigation arrow hotkeys are currently hooked."""
        return self._nav_hooked

    def is_passthrough_active(self) -> bool:
        """Return True if shortcuts are currently passed through to the focused application."""
        return self._passthrough_active

    def on_toggle_passthrough_pressed(self) -> None:
        """Toggle passthrough mode: releases or restores all tool hotkeys beside Ctrl+Alt+\\."""
        logging.info("Hotkey Ctrl+Alt+\\ triggered (Toggle Passthrough).")
        if not self._passthrough_active:
            # Activate passthrough: release all shortcuts to the focused application
            self._passthrough_active = True
            self._browser_nav_hooked = False
            self._stop_listening()
            self._stop_link_navigation()
            self.stop_speech()
            self._disable_navigation_hotkeys()
            self._unregister_functional_hotkeys()
            logging.info(
                "Passthrough mode ACTIVATED (Ctrl+Alt+\\): All tool shortcuts released to focused application."
            )
            if self.feedback_beeps:
                try:
                    winsound.Beep(500, 100)
                    time.sleep(0.04)
                    winsound.Beep(400, 100)
                except Exception:
                    try:
                        winsound.MessageBeep(winsound.MB_ICONEXCLAMATION)
                    except Exception:
                        pass
        else:
            # Deactivate passthrough: restore all tool hotkeys
            self._passthrough_active = False
            self._register_base_hotkeys()
            logging.info(
                "Passthrough mode DEACTIVATED (Ctrl+Alt+\\): Tool shortcuts restored and active."
            )
            if self.feedback_beeps:
                try:
                    winsound.Beep(600, 100)
                    time.sleep(0.04)
                    winsound.Beep(900, 100)
                except Exception:
                    try:
                        winsound.MessageBeep(winsound.MB_OK)
                    except Exception:
                        pass

    def _shortcut_binding(self, action: str) -> tuple:
        """Return ``(modifiers, (vk_code, ...))`` for ``action`` from `spech-to-text.cng`
        (falling back to the built-in default if invalid)."""
        combo = self._shortcuts.get(action, DEFAULT_SHORTCUTS[action])
        parsed = parse_shortcut(combo)
        if parsed is None:
            parsed = parse_shortcut(DEFAULT_SHORTCUTS[action])
        return parsed

    def _register_action_hotkey(self, action: str, hotkey_id: int, callback: Callable) -> None:
        mods, vks = self._shortcut_binding(action)
        self.hotkey_mgr.add_hotkey(
            hotkey_id=hotkey_id,
            modifiers=mods,
            vk_code=vks[0],
            callback=callback,
        )

    def _register_base_hotkeys(self) -> None:
        """Register the functional read aloud shortcuts from spech-to-text.cng."""
        # 1. Read / Stop (default: Ctrl + Alt + R)
        self._register_action_hotkey("read", HOTKEY_ID_READ, self.on_hotkey_pressed)
        # 2. Pause / Resume (default: Ctrl + Alt + Enter)
        self._register_action_hotkey("pause_resume", HOTKEY_ID_PAUSE, self.on_pause_pressed)
        # 3. Speed Up (default: Ctrl + Alt + Up)
        self._register_action_hotkey("speed_up", HOTKEY_ID_SPEED_UP, self.on_speed_up_pressed)
        # 4. Speed Down (default: Ctrl + Alt + Down)
        self._register_action_hotkey("speed_down", HOTKEY_ID_SPEED_DOWN, self.on_speed_down_pressed)
        # 5. Translate and read (default: Ctrl + Alt + T)
        self._register_action_hotkey("translate", HOTKEY_ID_TRANSLATE, self.on_translate_pressed)
        # 6. High-level description of the focused window (default: Ctrl + Alt + D)
        self._register_action_hotkey("describe_window", HOTKEY_ID_DESCRIBE_WINDOW, self.on_describe_window_pressed)
        # 7. Listen for verbal requests about the focused window (default: Ctrl + Alt + L)
        self._register_action_hotkey("voice_listen", HOTKEY_ID_VOICE_LISTEN, self.on_voice_listen_pressed)
        # 8. Walk clickable links in focused browser window (default: Ctrl + Alt + N)
        self._register_action_hotkey("navigate_links", HOTKEY_ID_NAVIGATE_LINKS, self.on_navigate_links_pressed)

    def _unregister_functional_hotkeys(self) -> None:
        """Unregister functional shortcuts so the active app receives them."""
        self.hotkey_mgr.remove_hotkey(HOTKEY_ID_READ)
        self.hotkey_mgr.remove_hotkey(HOTKEY_ID_PAUSE)
        self.hotkey_mgr.remove_hotkey(HOTKEY_ID_SPEED_UP)
        self.hotkey_mgr.remove_hotkey(HOTKEY_ID_SPEED_DOWN)
        self.hotkey_mgr.remove_hotkey(HOTKEY_ID_TRANSLATE)
        self.hotkey_mgr.remove_hotkey(HOTKEY_ID_DESCRIBE_WINDOW)
        self.hotkey_mgr.remove_hotkey(HOTKEY_ID_VOICE_LISTEN)
        self.hotkey_mgr.remove_hotkey(HOTKEY_ID_NAVIGATE_LINKS)

    def _enable_navigation_hotkeys(self) -> None:
        """Dynamically register word/link/browser navigation hotkeys (default Ctrl+Alt+Left/Right)."""
        if self._nav_hooked:
            return
        self._register_action_hotkey("skip_forward", HOTKEY_ID_SKIP_FORWARD, self.on_skip_forward_pressed)
        self._register_action_hotkey("skip_backward", HOTKEY_ID_SKIP_BACKWARD, self.on_skip_backward_pressed)
        self._nav_hooked = True
        logging.info("Word navigation hotkeys (Ctrl+Alt+Left/Right) activated.")

    def _disable_navigation_hotkeys(self) -> None:
        """Release Ctrl+Alt+Left and Ctrl+Alt+Right arrow hotkeys back to VS Code and other apps."""
        if not self._nav_hooked:
            return
        self.hotkey_mgr.remove_hotkey(HOTKEY_ID_SKIP_FORWARD)
        self.hotkey_mgr.remove_hotkey(HOTKEY_ID_SKIP_BACKWARD)
        self._nav_hooked = False
        logging.info("Word navigation hotkeys (Ctrl+Alt+Left/Right) released to applications.")

    def release_navigation(self) -> None:
        """Explicitly release navigation arrow shortcuts and clear active document."""
        self._debouncer.cancel()
        self._disable_navigation_hotkeys()
        with self._doc_lock:
            self._doc_gen += 1
            self._current_doc = None
        logging.info("Navigation released and document cleared by user.")

    def _set_current_doc(self, doc: Optional[TextDocument], arm_cleanup: bool = True) -> None:
        """Store the active read document and schedule automatic cache cleanup 1 second after
        speech completes so the utility is cleanly ready for new instructions."""
        with self._doc_lock:
            self._doc_gen += 1
            gen = self._doc_gen
            self._current_doc = doc
        if doc is not None and arm_cleanup and self._doc_clear_delay > 0:
            threading.Thread(
                target=self._watch_doc_cleanup,
                args=(gen, doc),
                daemon=True,
                name="DocCacheCleanup",
            ).start()

    def _watch_doc_cleanup(self, gen: int, doc: TextDocument) -> None:
        # Give async SAPI5 / ClipPlayer a brief beat to flip is_speaking() to True on real engine
        if isinstance(self.engine, SpeechEngine):
            deadline = time.monotonic() + 0.25
            while time.monotonic() < deadline:
                with self._doc_lock:
                    if self._doc_gen != gen:
                        return
                if self.engine.is_speaking():
                    break
                time.sleep(0.02)

        idle_since: Optional[float] = None
        while True:
            with self._doc_lock:
                if self._doc_gen != gen or self._current_doc is not doc:
                    return
            try:
                busy = bool(
                    self.engine.is_speaking()
                    or self.engine.is_paused()
                    or self._navigating_links
                    or self._voice_barge_in_active
                )
            except Exception:
                busy = False
            if busy:
                idle_since = None
            else:
                now = time.monotonic()
                if idle_since is None:
                    idle_since = now
                elif now - idle_since >= self._doc_clear_delay:
                    with self._doc_lock:
                        if self._doc_gen != gen or self._current_doc is not doc:
                            return
                        self._current_doc = None
                    if not self._navigating_links and not self._browser_nav_hooked:
                        self._disable_navigation_hotkeys()
                    logging.info(f"Read finished; cleared cached document after {self._doc_clear_delay:.1f}s idle.")
                    return
            time.sleep(0.05)

    def get_current_doc(self) -> Optional[TextDocument]:
        """Return the currently captured TextDocument if any."""
        return self._current_doc

    def on_hotkey_pressed(self) -> None:
        """Triggered whenever the user presses Ctrl+Alt+R globally."""
        logging.info("Hotkey Ctrl+Alt+R triggered.")
        self._cancel_pending_voice_answer()
        self._stop_link_navigation()

        # 1. If actively speaking, pressing hotkey toggles and cancels speech immediately
        if self.engine.is_speaking():
            logging.info("Currently speaking - stopping speech.")
            self.engine.stop()
            return

        # 2. Capture highlighted text (and any images in it) across active window
        text = self.capturer.get_selected_text()
        image_parts = self._add_screen_images(text, self._captured_image_parts())
        if image_parts:
            # Each image in the language of the text around it (src/image_language.py).
            self._read_with_images(image_parts, languages=image_languages(image_parts))
        elif text and self.capturer.has_speakable_content(text):
            self._read_text(text)
        else:
            logging.info(f"No valid speakable text captured (raw: {text!r}).")
            kb_lang = self._keyboard_language()
            if self._describe_image_under_cursor(language=kb_lang):
                return
            pointer_text = self._unselectable_text_under_cursor()
            if pointer_text:
                logging.info(f"Ctrl+Alt+R without a selection: reading unselectable element under the pointer ({len(pointer_text)} chars).")
                self._read_text(pointer_text)
                return
            if self._announce_capture_failure():
                return
            if self._describe_clipboard_image(language=kb_lang):
                return
            if self._current_doc and self._current_doc.total_words > 0:
                logging.info("Re-reading existing captured document from current position.")
                self._enable_navigation_hotkeys()
                current_idx = self.engine.get_current_word_index(self._current_doc)
                self.engine.seek_and_play(self._current_doc, current_idx)
                self._set_current_doc(self._current_doc)
            elif self.feedback_beeps:
                try:
                    winsound.MessageBeep(winsound.MB_ICONASTERISK)
                except Exception:
                    pass

    def _announce_capture_failure(self) -> bool:
        """In terminals / IDEs the copy may fail (e.g. a terminal program that handles the mouse
        itself, so nothing is selected): say so instead of failing silently."""
        if getattr(self.capturer, "last_capture_issue", None) == CAPTURE_ISSUE_NOTHING_COPIED:
            self.engine.say_notice(NOTICE_CANT_READ_SELECTION)
            return True
        return False

    def _read_text(self, text: str, play_cue: bool = True, cache_doc: bool = True) -> None:
        if self.engine.is_hebrew(text) and not self.engine.has_hebrew_voice():
            logging.warning("Hebrew text selected but no Hebrew voice is available.")
            self.engine.say_notice(NOTICE_NO_HEBREW_VOICE)
            return
        logging.info(f"Speaking captured text ({len(text)} chars): {text[:60]!r}")
        if cache_doc:
            self._set_current_doc(TextDocument(text))
            self._enable_navigation_hotkeys()
        if not play_cue and isinstance(self.engine, SpeechEngine):
            self.engine.speak(text, async_mode=True, play_cue=False)
        else:
            self.engine.speak(text, async_mode=True)

    # ------------------------------------------------------------------ images
    @property
    def image_describer(self):
        if self._image_describer is None:
            from src.image_description import ImageDescriber

            self._image_describer = ImageDescriber()
        if getattr(self._image_describer, "translate", False) is None:
            self._image_describer.translate = self._translate_for_images
        return self._image_describer

    def _translate_for_images(self, text: str, source: str, target: str) -> Optional[str]:
        """Translator for image descriptions (Hebrew wording, Ctrl+Alt+T text images); None when
        the optional translation component is not installed."""
        try:
            if not self.translator.is_installed():
                return None
            return " ".join(piece.strip() for piece in self.translator.translate_stream(text, source, target))
        except Exception as e:
            logging.warning(f"Translating an image description failed: {e!r}")
            return None

    def _image_language(self, language: Optional[str]) -> str:
        """Hebrew descriptions need a Hebrew voice; without one they are spoken in English."""
        language = norm_lang(language)
        if language == LANG_HE and not self.engine.has_hebrew_voice():
            return LANG_EN
        return language

    def _captured_image_parts(self) -> Optional[List]:
        """Image parts of the copy just made by get_selected_text(), if the capturer provides them."""
        parts = getattr(self.capturer, "last_image_parts", None)
        if isinstance(parts, list) and any(isinstance(p, ImagePart) for p in parts):
            return parts
        return None

    @staticmethod
    def _stream_drained(stream) -> bool:
        """True when everything appended to the stream so far has been spoken."""
        return bool(getattr(stream, "is_drained", True))

    def _cue_style(self, style: str) -> None:
        set_style = getattr(getattr(self.engine, "cue", None), "set_style", None)
        if callable(set_style):
            try:
                set_style(style)
            except Exception as e:
                logging.debug(f"Cue style could not be changed: {e!r}")

    def _wait_for_description(self, future: concurrent.futures.Future, stream,
                              language: str = LANG_EN) -> Optional[object]:
        """Wait for an image description at the point where it is read.

        1. While earlier text is still being spoken, wait silently.
        2. When reading reaches the image and the description isn't ready (after a short grace),
           say "Describing image..." and switch to the distinct waiting sound; say "Still
           working on the image." every STILL_WORKING_EVERY_SECONDS.
        3. Give up after IMAGE_WAIT_SECONDS at the image (TEXT_IMAGE_WAIT_SECONDS once the engine
           reports it is transcribing a text image); the running description is cancelled.
        Returns the result, or None when skipped or when the read was cancelled."""

        def poll(timeout: float):
            try:
                return True, future.result(timeout=timeout)
            except concurrent.futures.TimeoutError:
                return False, None
            except concurrent.futures.CancelledError:
                return True, None

        while not stream.cancelled:
            done, res = poll(0.05)
            if done:
                return res
            if self._stream_drained(stream):
                break
        if stream.cancelled:
            return None
        done, res = poll(ANNOUNCE_GRACE_SECONDS)
        if done:
            return res
        from src.processing_cue import STYLE_SOFT, STYLE_WAITING

        w = words(language)
        stream.append(w["describing"])
        self._cue_style(STYLE_WAITING)
        reached = time.monotonic()
        next_note = reached + STILL_WORKING_EVERY_SECONDS
        try:
            while not stream.cancelled:
                done, res = poll(0.05)
                if done:
                    return res
                now = time.monotonic()
                cap = IMAGE_WAIT_SECONDS
                if getattr(future, "stage", "") == "text":
                    expected = float(getattr(future, "stage_expected_until", 0.0) or 0.0) - reached
                    cap = min(max(TEXT_IMAGE_WAIT_SECONDS, expected), TEXT_IMAGE_MAX_WAIT_SECONDS)
                if now - reached >= cap:
                    logging.warning(f"Image description not ready after {cap:.0f} s at the image; skipped.")
                    from src.image_diagnostics import REASON_TIMEOUT, log_unreadable

                    log_unreadable(*self._diagnostics_context(), "describe", REASON_TIMEOUT)
                    future.cancel()
                    return None
                if now >= next_note:
                    stream.append(w["still_working"])
                    next_note += STILL_WORKING_EVERY_SECONDS
            return None
        finally:
            self._cue_style(STYLE_SOFT)

    # ------------------------------------------------------------------ images on screen
    @property
    def screen_finder(self):
        if self._screen_finder is None:
            from src.screen_images import ScreenImageFinder

            if isinstance(self.capturer, TextCapturer):
                self._screen_finder = ScreenImageFinder()
            else:  # mocked capturer: never look at the real screen
                self._screen_finder = ScreenImageFinder(available=lambda: False)
        return self._screen_finder

    def _diagnostics_context(self):
        """(process, window class) of the last capture, for the no-content diagnostic log."""
        process = getattr(self.capturer, "last_process", "")
        window_class = getattr(self.capturer, "last_class", "")
        return (process if isinstance(process, str) else "", window_class if isinstance(window_class, str) else "")

    def _add_screen_images(self, text: str, parts: Optional[List]) -> Optional[List]:
        """Images of the selection, completed from the screen where needed; every image that
        still can't be read is logged (process, window class, path, reason - no content)."""
        from src import image_diagnostics

        self._capture_path = "clipboard"
        merged = self._merge_screen_images(text, parts)
        process, window_class = self._diagnostics_context()
        image_diagnostics.report(process, window_class, self._capture_path, merged or [])
        return merged

    def _merge_screen_images(self, text: str, parts: Optional[List]) -> Optional[List]:
        """Fill in images of the selection whose bytes the copy didn't carry (web pages, Teams,
        PDF viewers) by capturing them from the screen. Images are located with UI Automation and
        captured at once, before anything can scroll."""
        from src.screen_parts import has_unresolved, is_image_host, merge_screen_images

        hwnd = getattr(self.capturer, "last_hwnd", 0)
        process = getattr(self.capturer, "last_process", "")
        if not isinstance(hwnd, int) or not isinstance(process, str):
            return parts
        if getattr(self.capturer, "last_host", "gui") != "gui":
            return parts  # terminals / IDEs: no images to look for
        unresolved = has_unresolved(parts)
        if not unresolved and not (parts is None and text and is_image_host(process)):
            return parts
        finder = self.screen_finder
        if not finder.available():
            if unresolved:
                self._capture_path = "clipboard+screen_unavailable"
            return parts
        self._capture_path = "clipboard+screen"
        t0 = time.monotonic()
        found = finder.selection_images(hwnd)
        # The first request to a browser page builds its accessibility tree: give it a moment.
        while not found.images and not found.text and (unresolved or is_image_host(process)) \
                and time.monotonic() - t0 < SCREEN_LOOKUP_RETRY_SECONDS:
            time.sleep(0.25)
            found = finder.selection_images(hwnd)
        def between(before: str, after: str):
            return finder.image_between(hwnd, before, after)

        from src.screen_images import TINTING_WINDOW_CLASSES

        capturing = None
        if getattr(self.capturer, "last_class", "") in TINTING_WINDOW_CLASSES and hasattr(finder, "capturing"):
            def capturing():
                return finder.capturing(hwnd)

        if not found.images:
            if unresolved and found.text:
                logging.info("Images of the selection are not in the accessibility tree; looking between the text.")
                return merge_screen_images(text, parts, found, finder.capture, between, capturing)
            if unresolved and not (text or "").strip():
                # Image-only selection (e.g. Ctrl+A or dragging over a single image / standalone .png tab
                # in Chrome, where UIA exposes no TextPattern selection): fall back to the image under the
                # pointer, or the single prominent image in the window.
                target = finder.image_under_cursor()
                if target is None and sum(1 for p in (parts or []) if isinstance(p, ImagePart) and p.image is None) == 1:
                    single = getattr(finder, "single_window_image", None)
                    if callable(single):
                        target = single(hwnd)
                if target is not None:
                    from src.screen_images import SelectionImages

                    logging.info("Image-only selection had no UIA TextPattern; capturing the on-screen image directly.")
                    merged = merge_screen_images(text, parts, SelectionImages([target], ""), finder.capture, between, capturing)
                    return merged if merged is not None else parts
            return parts
        merged = merge_screen_images(text, parts, found, finder.capture, between, capturing)
        logging.info(f"Screen images: {len(found.images)} found in the selection, merged in {time.monotonic() - t0:.2f}s.")
        return merged if merged is not None else parts

    def _unselectable_text_under_cursor(self) -> str:
        """Text of an unselectable UI element under the mouse pointer (e.g. a dropdown button,
        tab, menu item, dialog label or user-select:none area), or '' when none is found."""
        finder = self.screen_finder
        lookup = getattr(finder, "unselectable_text_under_cursor", None)
        if not callable(lookup) or not finder.available():
            return ""
        text = lookup() or ""
        if text and self.capturer.has_speakable_content(text):
            return text
        return ""

    def _describe_image_under_cursor(self, language: str = LANG_EN, translate_text: bool = False) -> bool:
        """Describe the image directly under the mouse pointer, if any. True if one is being read."""
        hotkey = "Ctrl+Alt+T" if translate_text else "Ctrl+Alt+R"
        from src.image_utils import make_image

        finder = self.screen_finder
        if finder.available():
            target = finder.image_under_cursor()
            if target is not None:
                from src import image_diagnostics as diag

                data = finder.capture(target)
                img = make_image(data, "screen", target.name) if data else None
                if img is None or img.too_small:
                    reason = (diag.REASON_TOO_SMALL if img is not None else
                              diag.REASON_OFFSCREEN if target.offscreen else diag.REASON_CAPTURE_FAILED)
                    diag.log_unreadable(*self._diagnostics_context(), "under_pointer", reason)
                if img is not None:
                    if not img.too_small:
                        logging.info(f"{hotkey} without a selection: describing the image under the pointer "
                                     f"({img.width}x{img.height}, {language}; process={self._diagnostics_context()[0] or '-'} "
                                     f"class={self._diagnostics_context()[1] or '-'}).")
                        self._describe_single_image(img, language, translate_text)
                        return True
        return False

    def _describe_clipboard_image(self, language: str = LANG_EN, translate_text: bool = False) -> bool:
        """Describe an image that arrived on the clipboard in the last minute (Win+Shift+S)."""
        hotkey = "Ctrl+Alt+T" if translate_text else "Ctrl+Alt+R"
        watcher = self._clipboard_watcher
        if watcher is not None and watcher.has_fresh_image():
            img = self.capturer.get_clipboard_image()
            if img is not None and hasattr(img, "data"):
                logging.info(f"{hotkey} without a selection: describing the clipboard image from "
                             f"{watcher.fresh_image_age():.0f}s ago ({language}).")
                self._describe_single_image(img, language, translate_text)
                return True
        return False

    def _describe_without_selection(self, language: str = LANG_EN, translate_text: bool = False) -> bool:
        """Ctrl+Alt+R / Ctrl+Alt+T with nothing selected: the image under the mouse pointer, else an
        image that arrived on the clipboard in the last minute (Win+Shift+S), described in the
        keyboard language (``language``). True if one is being read."""
        if self._describe_image_under_cursor(language=language, translate_text=translate_text):
            return True
        return self._describe_clipboard_image(language=language, translate_text=translate_text)

    @staticmethod
    def _announce_without_bytes(part: ImagePart, language: str = LANG_EN) -> str:
        w = words(language)
        if part.reason == "offscreen":
            return w["offscreen"]
        return f"{w['image'].rstrip('.')}: {part.alt}." if part.alt else w["image"]

    @staticmethod
    def _result_piece(res, notices: dict, language: str = LANG_EN) -> str:
        """Spoken text for a description result, with the once-per-read notices in front."""
        w = words(language)
        if res is None or not res.text:
            return w["skipped"]
        piece = res.text
        if res.engine_failed and not notices.get("failed"):
            piece = f"{w['failed']} {piece}"
            notices["failed"] = True
        if getattr(res, "labels_unavailable", False) and not notices.get("labels"):
            piece = f"{w['labels_not_installed']} {piece}"
            notices["labels"] = True
        return piece

    def _setup_notice(self, describer, language: str) -> str:
        """'Diagram reading is not installed.' (or another reason) in ``language``."""
        reason = describer.unavailable_reason()
        if language != LANG_EN and reason == words(LANG_EN)["not_installed"]:
            return words(language)["not_installed"]
        return reason

    def _text_pieces(self, text: str, translate_to: Optional[str], stream):
        """The pieces of a text part as spoken: as-is, or translated into ``translate_to``
        (Ctrl+Alt+T) sentence by sentence; on a failure the original text is read."""
        if not translate_to:
            yield text
            return
        plan = plan_translation(text, translate_to)
        if not plan.translate:
            yield text
            return
        produced = False
        try:
            for piece in self.translator.translate_stream(text, plan.source, plan.target,
                                                          cancelled=lambda: stream.cancelled):
                produced = True
                yield piece
        except TranslationCancelled:
            return
        except Exception as e:
            logging.error(f"Ctrl+Alt+T: translating a text part failed: {e!r}")
            if not produced and not stream.cancelled:
                yield text

    def _read_with_images(self, parts: List, languages: Optional[List[str]] = None,
                          translate_to: Optional[str] = None) -> None:
        """Read text and images in document order. Descriptions start at once, in the background
        and in order; see _wait_for_description for what happens at an image that isn't ready.
        ``languages``: the description language of every part (default English);
        ``translate_to``: Ctrl+Alt+T - text parts are translated into this language and text
        images are translated too."""
        full_text = " ".join(p.text for p in parts if isinstance(p, TextPart))
        spoken_text = full_text if not translate_to else ""
        if (self.engine.is_hebrew(spoken_text) or translate_to == LANG_HE) and not self.engine.has_hebrew_voice():
            self.engine.say_notice(NOTICE_NO_HEBREW_VOICE)
            return
        langs = [self._image_language(l) for l in (languages or [LANG_EN] * len(parts))]
        describer = self.image_describer
        jobs = {}
        for i, p in enumerate(parts):
            if isinstance(p, ImagePart) and p.image is not None:
                jobs[i] = describer.submit(p.image, language=langs[i], translate_text=bool(translate_to))
        status = describer.status()
        logging.info(
            f"Reading a selection with {sum(isinstance(p, ImagePart) for p in parts)} image(s) "
            f"({len(jobs)} to describe, diagram reading: {status}, languages: "
            f"{sorted({langs[i] for i in jobs}) or '-'}{', translating' if translate_to else ''})."
        )
        from src.image_description import STATUS_NOT_SET_UP

        # Diagram reading is selected but not installed: say so once, then read the labels.
        first_image = min(jobs) if jobs else 0
        setup_notice = self._setup_notice(describer, langs[first_image]) if (status == STATUS_NOT_SET_UP and jobs) else ""
        stream = self.engine.start_stream()
        self._current_doc = None
        self._enable_navigation_hotkeys()
        notices: dict = {}
        offscreen = sum(1 for p in parts if isinstance(p, ImagePart) and p.image is None and p.reason == "offscreen")
        try:
            for i, p in enumerate(parts):
                if stream.cancelled:
                    break
                if isinstance(p, ImagePart) and p.image is None and p.reason == "offscreen" and offscreen > 2:
                    if notices.get("offscreen"):
                        continue  # several: said once per read
                    notices["offscreen"] = True
                    piece = words(langs[i])["several_offscreen"]
                elif isinstance(p, TextPart):
                    piece = None
                    for text_piece in self._text_pieces(p.text, translate_to, stream):
                        if not stream.append(text_piece):
                            break
                    if stream.cancelled:
                        break
                elif i in jobs:
                    res = self._wait_for_description(jobs[i], stream, langs[i])
                    if stream.cancelled:
                        break
                    piece = self._result_piece(res, notices, langs[i])
                    if setup_notice:
                        piece = f"{setup_notice} {piece}"
                        setup_notice = ""
                else:
                    piece = self._announce_without_bytes(p, langs[i])
                if piece is not None and not stream.append(piece):
                    break
                if not stream.cancelled:
                    self._current_doc = TextDocument(stream.text)
        finally:
            stream.finish()
            if self._current_doc is not None and not stream.cancelled:
                self._set_current_doc(self._current_doc)
            for fut in jobs.values():
                fut.cancel()  # also stops a description that is still running

    def _describe_single_image(self, img, language: str = LANG_EN, translate_text: bool = False) -> None:
        """Read one image (Ctrl+Alt+R / Ctrl+Alt+T without a selection) with the same waiting
        experience, cache and fallbacks as images inside a selection."""
        from src.image_description import STATUS_OFF, STATUS_READY

        if self.engine.is_speaking():
            self.stop_speech()
        language = self._image_language(language)
        describer = self.image_describer
        status = describer.status()
        stream = self.engine.start_stream()
        self._current_doc = None
        self._enable_navigation_hotkeys()
        future = None
        try:
            if status != STATUS_READY:
                stream.append(words(language)["off"] if status == STATUS_OFF else self._setup_notice(describer, language))
            future = describer.submit(img, allow_engine=status == STATUS_READY, language=language,
                                      translate_text=translate_text)
            res = self._wait_for_description(future, stream, language)
            if stream.cancelled:
                return
            if stream.append(self._result_piece(res, {}, language)) and not stream.cancelled:
                self._current_doc = TextDocument(stream.text)
        finally:
            stream.finish()
            if self._current_doc is not None and not stream.cancelled:
                self._set_current_doc(self._current_doc)
            if future is not None:
                future.cancel()

    @property
    def translator(self) -> TranslationService:
        if self._translator is None:
            self._translator = TranslationService()
        return self._translator

    # ------------------------------------------------------------------ focused window (Ctrl+Alt+D / Ctrl+Alt+L)
    def is_listening(self) -> bool:
        return self._listening

    @property
    def window_inspector(self):
        if self._window_inspector is None:
            from src.window_inspector import WindowInspector

            if isinstance(self.capturer, TextCapturer):
                self._window_inspector = WindowInspector()
            else:
                self._window_inspector = WindowInspector(available=lambda: False)
        return self._window_inspector

    def _local_vision_model(self):
        """Return the loaded/ready local DiagramModel when diagram-reading is installed, else None."""
        try:
            describer = self.image_describer
            from src.description_engines import ENGINE_LOCAL

            eng = getattr(describer, "engines", {}).get(ENGINE_LOCAL)
            if eng is not None and eng.is_available() and hasattr(eng, "_get_model"):
                model = eng._get_model()
                ensure = getattr(model, "ensure_server", None)
                if callable(ensure):
                    ensure()
                return model
        except Exception as e:
            logging.debug(f"Local vision model not available for window assistant: {e!r}")
        return None

    @property
    def window_assistant(self):
        if self._window_assistant is None:
            from src.window_assistant import WindowAssistant

            self._window_assistant = WindowAssistant(
                local_model_getter=self._local_vision_model,
                translate=self._translate_for_images,
                image_describer=self.image_describer,
                screen_capture=self.screen_finder.capture,
            )
        return self._window_assistant

    @property
    def voice_listener(self):
        if self._voice_listener is None:
            from src.settings import load_settings
            from src.voice_listener import DEFAULT_SILENCE_TIMEOUT_S, VoiceListener, WhisperTranscriber

            s = load_settings()
            transcriber = WhisperTranscriber(
                device_pref=str(s.get("voice_device", "auto")),
                idle_seconds=60.0 * float(s.get("voice_idle_unload_minutes", 5)),
            )
            timeout = self._silence_timeout_s
            if timeout is None:
                timeout = float(s.get("voice_silence_timeout_seconds", DEFAULT_SILENCE_TIMEOUT_S))
            self._voice_listener = VoiceListener(transcriber=transcriber, silence_timeout_s=timeout)
        return self._voice_listener

    def on_describe_window_pressed(self) -> None:
        """Triggered by Ctrl+Alt+D: describe the currently focused window at a high level in the
        keyboard language, providing spatial keywords usable in follow-up Ctrl+Alt+L requests."""
        kb_lang = norm_lang(self._keyboard_language())
        logging.info(f"Hotkey Ctrl+Alt+D triggered (keyboard language: {kb_lang}).")
        if self.engine.is_speaking():
            logging.info("Currently speaking - stopping speech.")
            self.engine.stop()
            return
        if self._listening:
            self._stop_listening()
        if self._navigating_links:
            self._stop_link_navigation()
        if kb_lang == LANG_HE and not self.engine.has_hebrew_voice():
            self.engine.say_notice(NOTICE_NO_HEBREW_VOICE)
            return

        from src.window_assistant import NOTICE_NO_FOCUSED_WINDOW

        snapshot = self.window_inspector.inspect_focused(include_screenshot=True)
        if snapshot is None or not snapshot.has_content():
            self.engine.say_notice(NOTICE_NO_FOCUSED_WINDOW[kb_lang])
            return
        self._last_window_snapshot = snapshot
        if self._window_assistant is not None and hasattr(self._window_assistant, "reset_session"):
            self._window_assistant.reset_session()
        stream = self.engine.start_stream()
        self._current_doc = None
        self._enable_navigation_hotkeys()
        try:
            description = self.window_assistant.describe_window(
                snapshot, language=kb_lang, cancelled=lambda: stream.cancelled
            )
            if description and not stream.cancelled and stream.append(description):
                self._current_doc = TextDocument(stream.text)
        except Exception as e:
            logging.error(f"Ctrl+Alt+D: window description failed: {e!r}")
        finally:
            stream.finish()
            if self._current_doc is not None and not stream.cancelled:
                self._set_current_doc(self._current_doc)

    def _notice_lang(self, lang: str) -> str:
        """Return 'he' only if Hebrew voice is available; otherwise 'en'."""
        lang = norm_lang(lang)
        if lang == LANG_HE and not self.engine.has_hebrew_voice():
            return LANG_EN
        return lang

    def _cancel_pending_voice_answer(self) -> None:
        """Cancel any in-flight Ctrl+Alt+L answer generation so it cannot overwrite a newer user command."""
        with self._listen_lock:
            ev = self._voice_answer_cancel
        if ev is not None:
            ev.set()

    def _stop_listening(self) -> None:
        with self._listen_lock:
            ev = self._listen_stop
            ans_ev = self._voice_answer_cancel
            was_listening = self._listening
            self._listening = False
            self._listen_stop = None
            self._voice_answer_cancel = None
        if ans_ev is not None:
            ans_ev.set()
        if ev is not None:
            ev.set()
        with self._replace_confirm_lock:
            rc_ev = self._replace_confirm_ev
        if rc_ev is not None:
            rc_ev.set()
        if was_listening:
            self.engine.stop()
            if self._window_assistant is not None and hasattr(self._window_assistant, "reset_session"):
                self._window_assistant.reset_session()
            logging.info("Ctrl+Alt+L: voice listening stopped.")

    def on_voice_listen_pressed(self) -> None:
        """Triggered by Ctrl+Alt+L: toggle continuous listening for spoken requests about the
        focused window (stops on second Ctrl+Alt+L press or after 30 s of silence)."""
        kb_lang = norm_lang(self._keyboard_language())
        notice_lang = self._notice_lang(kb_lang)
        logging.info(f"Hotkey Ctrl+Alt+L triggered (listening={self._listening}, keyboard={kb_lang}).")
        from src.window_assistant import (
            NOTICE_LISTENING,
            NOTICE_NO_FOCUSED_WINDOW,
            NOTICE_STOP_LISTENING,
            NOTICE_VOICE_NOT_INSTALLED,
        )

        if self._listening:
            self._stop_listening()
            self.engine.say_notice(NOTICE_STOP_LISTENING[notice_lang])
            return
        if self._navigating_links:
            self._stop_link_navigation()

        if not self.voice_listener.is_available():
            logging.warning("Ctrl+Alt+L: voice-commands component is not installed.")
            self.engine.say_notice(NOTICE_VOICE_NOT_INSTALLED[notice_lang])
            return

        if self.engine.is_speaking():
            self.engine.stop()

        snapshot = self.window_inspector.inspect_focused(include_screenshot=True)
        if snapshot is None or not snapshot.has_content():
            snapshot = self._last_window_snapshot
        if snapshot is None or not snapshot.has_content():
            self.engine.say_notice(NOTICE_NO_FOCUSED_WINDOW[notice_lang])
            return
        self._last_window_snapshot = snapshot
        if self._window_assistant is not None and hasattr(self._window_assistant, "reset_session"):
            self._window_assistant.reset_session()

        stop_event = threading.Event()
        with self._listen_lock:
            self._listening = True
            self._listen_stop = stop_event
        self.engine.say_notice(NOTICE_LISTENING[notice_lang])
        # Pre-warm offline Whisper on CUDA/CPU while "Listening." is spoken so the very first
        # voice command responds immediately with zero cold-load delay.
        preload_fn = getattr(getattr(self.voice_listener, "transcriber", None), "preload", None)
        if callable(preload_fn) and isinstance(self.capturer, TextCapturer):
            threading.Thread(target=preload_fn, daemon=True, name="WhisperPreload").start()
        worker = threading.Thread(
            target=self._voice_listen_loop,
            args=(snapshot, kb_lang, stop_event),
            daemon=True,
            name="VoiceListenLoop",
        )
        self._listen_thread = worker
        worker.start()

    def _wait_speech_finish(self, stop_event: threading.Event, max_wait: float = 120.0, tail_s: float = 0.18) -> None:
        """Wait until ongoing speech finishes (or listening is stopped) before opening the mic."""
        saw_speaking = False
        # For the real SpeechEngine, SAPI5 async Speak() may take a few milliseconds to flip
        # RunningState to speaking; give it a brief window so we never open the mic over it.
        if isinstance(self.engine, SpeechEngine) and not self.engine.is_speaking():
            start_deadline = time.monotonic() + 0.2
            while not stop_event.is_set() and time.monotonic() < start_deadline:
                if self.engine.is_speaking():
                    saw_speaking = True
                    break
                time.sleep(0.02)

        deadline = time.monotonic() + max_wait
        while not stop_event.is_set() and time.monotonic() < deadline:
            if not self.engine.is_speaking():
                break
            saw_speaking = True
            time.sleep(0.05)

        if saw_speaking and tail_s > 0 and not stop_event.is_set():
            # Brief acoustic tail so speaker decay does not immediately trip the microphone VAD.
            stop_event.wait(tail_s)

    def _listen_once_with_hooks(self, stop_event: threading.Event, hint_language: str,
                                timeout_s: Optional[float], on_speech_end, on_transcribe_empty,
                                is_tts_speaking, on_barge_in, force_language: bool = False):
        fn = self.voice_listener.listen_once
        target = getattr(fn, "side_effect", None)
        inspect_fn = target if callable(target) else fn
        try:
            params = inspect.signature(inspect_fn).parameters
        except (TypeError, ValueError):
            params = {}
        has_varkw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
        kwargs = {
            "hint_language": hint_language,
            "silence_timeout_s": timeout_s,
        }
        if "on_speech_end" in params:
            kwargs["on_speech_end"] = on_speech_end
        if "on_transcribe_empty" in params:
            kwargs["on_transcribe_empty"] = on_transcribe_empty
        if "is_tts_speaking" in params:
            kwargs["is_tts_speaking"] = is_tts_speaking
        if "on_barge_in" in params:
            kwargs["on_barge_in"] = on_barge_in
        if force_language and (has_varkw or "force_language" in params):
            kwargs["force_language"] = True
        supports_barge_in = "is_tts_speaking" in params
        return fn(stop_event, **kwargs), supports_barge_in

    def _is_reading_active(self) -> bool:
        """True when a document is currently being read aloud or paused mid-read."""
        if not self._current_doc or self._current_doc.total_words == 0:
            return False
        try:
            return bool(self.engine.is_speaking() or self.engine.is_paused())
        except Exception:
            return False

    def _apply_verbal_speed_change(
        self,
        delta: int,
        doc_override: Optional[TextDocument] = None,
        word_idx_override: Optional[int] = None,
        notice_lang: str = LANG_EN,
    ) -> None:
        """Apply +delta (faster) or -delta (slower) speech speed immediately; if a document was
        being read (or just paused via barge-in), resume from the current word at the new rate."""
        current_rate = self.engine.get_rate()
        new_rate = max(-10, min(10, current_rate + delta))
        self.engine.set_rate(new_rate)
        logging.info(f"Verbal speech speed change: {current_rate} -> {new_rate}")
        doc = doc_override or self._current_doc
        if doc is not None and doc.total_words > 0:
            try:
                cur_idx = (
                    doc.clamp_word_index(word_idx_override)
                    if word_idx_override is not None
                    else self.engine.get_current_word_index(doc)
                )
                self._enable_navigation_hotkeys()
                self.engine.seek_and_play(doc, cur_idx)
                self._set_current_doc(doc)
                return
            except Exception:
                pass
        notice = NOTICE_SPEED_FASTER[notice_lang] if delta > 0 else NOTICE_SPEED_SLOWER[notice_lang]
        self.engine.say_notice(notice)

    def _announce_editable_field(self, edit_ctx, lang: str, section_num: Optional[int] = None) -> None:
        """Speak the purpose (and current value, if any) of a newly focused editable field."""
        purpose = (getattr(edit_ctx, "control_name", "") or "Text box").strip()
        cur_val = (getattr(edit_ctx, "current_value", "") or "").strip()
        idx = int(getattr(edit_ctx, "index", 0) or 0)
        total = int(getattr(edit_ctx, "total", 0) or 0)
        if lang == LANG_HE:
            sec_part = f"סעיף {section_num}, " if section_num else ""
            pos_part = f"שדה {idx} מתוך {total}: " if (idx and total > 1) else ""
            val_part = f", מכיל כרגע: {cur_val}" if cur_val else ""
            msg = f"{sec_part}{pos_part}{purpose}{val_part}."
        else:
            sec_part = f"Section {section_num}, " if section_num else ""
            pos_part = f"Field {idx} of {total}: " if (idx and total > 1) else ""
            val_part = f", currently contains: {cur_val}" if cur_val else ""
            msg = f"{sec_part}{pos_part}{purpose}{val_part}."
        self.engine.say_notice(msg)

    def _voice_listen_loop(self, snapshot, initial_lang: str, stop_event: threading.Event) -> None:
        from src.window_assistant import NOTICE_STOP_LISTENING, parse_section_command
        from src.window_inspector import is_browser_process, parse_browser_select_instruction

        timeout_s = self._silence_timeout_s
        cue = getattr(self.engine, "cue", None)
        snapshot_box = [snapshot]
        refreshed_for_utterance = [False]
        refresh_thread_box: List[Optional[threading.Thread]] = [None]
        barge_in_doc_box: List[Optional[TextDocument]] = [None]
        barge_in_word_box: List[Optional[int]] = [None]
        barge_in_occurred = [False]
        barge_in_awaiting_resume = [False]
        self._writing_mode = False
        self._dictation_lang = None
        self._active_section = None
        self._voice_barge_in_active = False
        pending_confirm: Optional[dict] = None
        last_dictated_ended_with_word = [False]
        last_dictation_hwnd = [0]

        def _should_use_shift_enter(edit_ctx) -> bool:
            proc_low = (getattr(edit_ctx, "process_name", "") or "").lower()
            if is_browser_process(proc_low):
                return True
            return any(p in proc_low for p in ("claude", "teams", "slack", "discord", "whatsapp", "antigravity"))

        def _enforce_explicit_dictation_lang(raw_text: str) -> str:
            """When the user explicitly requested a dictation language ('write in Hebrew' /
            'write in English'), guarantee that any opposite-script text that slipped past STT
            is converted into the requested language before writing."""
            target = self._dictation_lang
            if not target or not raw_text:
                return raw_text
            if target == LANG_HE and re.search(r"[A-Za-z]", raw_text):
                converted = self._translate_for_images(raw_text, LANG_EN, LANG_HE)
                if converted and converted.strip():
                    logging.info(
                        f"Ctrl+Alt+L: enforced explicit Hebrew dictation: {raw_text!r} -> {converted.strip()!r}."
                    )
                    return converted.strip()
            elif target == LANG_EN and re.search(r"[\u0590-\u05ff]", raw_text):
                converted = self._translate_for_images(raw_text, LANG_HE, LANG_EN)
                if converted and converted.strip():
                    logging.info(
                        f"Ctrl+Alt+L: enforced explicit English dictation: {raw_text!r} -> {converted.strip()!r}."
                    )
                    return converted.strip()
            return raw_text

        def _insert_dictated(raw_text: str, edit_ctx=None) -> bool:
            if not hasattr(self.capturer, "insert_text"):
                return False
            raw_prev = getattr(edit_ctx, "prev_char", None) if edit_ctx is not None else None
            prev_ch = raw_prev if isinstance(raw_prev, str) else None
            cur_hwnd = int(getattr(edit_ctx, "hwnd", 0) or 0) if edit_ctx is not None else 0
            if cur_hwnd and last_dictation_hwnd[0] and cur_hwnd != last_dictation_hwnd[0]:
                last_dictated_ended_with_word[0] = False
            formatted = format_dictated_text(
                raw_text, prev_ch, last_ended_with_word=last_dictated_ended_with_word[0]
            )
            if not formatted:
                return False
            ok = bool(self.capturer.insert_text(formatted))
            if ok:
                last_dictated_ended_with_word[0] = bool(formatted and not formatted[-1].isspace())
                if cur_hwnd:
                    last_dictation_hwnd[0] = cur_hwnd
            return ok

        def cue_start() -> None:
            fn = getattr(cue, "start", None)
            if callable(fn):
                try:
                    fn(stop_event)
                except Exception:
                    pass

        def cue_stop() -> None:
            fn = getattr(cue, "stop", None)
            if callable(fn):
                try:
                    fn(stop_event)
                except Exception:
                    pass

        def is_tts_speaking() -> bool:
            try:
                return bool(self.engine.is_speaking() and not self.engine.is_paused())
            except Exception:
                return False

        def on_barge_in() -> None:
            logging.info("Ctrl+Alt+L: voice barge-in detected; pausing active speech for command.")
            self._cancel_pending_voice_answer()
            cue_stop()
            # Snapshot the currently read document & word index BEFORE stopping so DocCacheCleanup
            # cannot wipe _current_doc while the user finishes speaking & Whisper transcribes!
            # If we are currently speaking NOTICE_BARGE_IN_UNCLEAR, keep the previously saved doc/word.
            self._voice_barge_in_active = True
            barge_in_occurred[0] = True
            if not barge_in_awaiting_resume[0]:
                cur_doc = self._current_doc
                if cur_doc is not None and cur_doc.total_words > 0:
                    barge_in_doc_box[0] = cur_doc
                    try:
                        barge_in_word_box[0] = self.engine.get_current_word_index(cur_doc)
                    except Exception:
                        barge_in_word_box[0] = 0
            try:
                if not self.engine.pause():
                    self.engine.stop()
            except Exception:
                self.engine.stop()

        def on_speech_end() -> None:
            # Play the soft "thinking" beep only while transcribing and computing the answer.
            cue_start()
            # During a voice barge-in interruption, skip UIA/screenshot capture so
            # Whisper transcribes immediately with zero extra latency!
            if barge_in_occurred[0]:
                return

            def _do_refresh() -> None:
                try:
                    fresh = self.window_inspector.inspect_focused(include_screenshot=True)
                    if fresh is not None and fresh.has_content():
                        snapshot_box[0] = fresh
                        self._last_window_snapshot = fresh
                        refreshed_for_utterance[0] = True
                except Exception as e:
                    logging.debug(f"Ctrl+Alt+L: snapshot refresh on speech end failed: {e!r}")

            if isinstance(self.capturer, TextCapturer):
                # Run UIA + screenshot refresh in parallel with Whisper so transcription starts at
                # t=0.00s and fast commands (translate/read/write/playback/scroll) never wait on it!
                t = threading.Thread(target=_do_refresh, daemon=True, name="VoiceSnapshotRefresh")
                refresh_thread_box[0] = t
                t.start()
            else:
                _do_refresh()

        def on_transcribe_empty() -> None:
            refreshed_for_utterance[0] = False
            refresh_thread_box[0] = None
            cue_stop()

        try:
            # Wait for the initial "Listening." / "מקשיב." announcement before opening the mic.
            self._wait_speech_finish(stop_event)
            while not stop_event.is_set():
                # Coordinate microphone access if Ctrl+Alt+T is running its 2-second replace prompt
                while not stop_event.is_set() and self._replace_confirm_ev is not None:
                    stop_event.wait(0.05)
                if stop_event.is_set():
                    break
                active_write_lang = (
                    (self._dictation_lang or norm_lang(self._keyboard_language()) or initial_lang)
                    if (self._writing_mode and not pending_confirm)
                    else None
                )
                lang = active_write_lang or self._dictation_lang or norm_lang(self._keyboard_language()) or initial_lang
                refreshed_for_utterance[0] = False
                refresh_thread_box[0] = None
                barge_in_occurred[0] = False
                was_reading_before = self._is_reading_active()
                res, supports_barge_in = self._listen_once_with_hooks(
                    stop_event, lang, timeout_s,
                    on_speech_end, on_transcribe_empty,
                    is_tts_speaking, on_barge_in,
                    force_language=bool(active_write_lang),
                )
                self._voice_barge_in_active = False
                if stop_event.is_set() or res.status == "stopped":
                    cue_stop()
                    break
                if res.status == "timeout":
                    cue_stop()
                    self._writing_mode = False
                    timeout_lang = self._notice_lang(norm_lang(self._keyboard_language()) or lang)
                    logging.info(f"Ctrl+Alt+L: silence timeout reached; saying '{NOTICE_STOP_LISTENING[timeout_lang]}'.")
                    self.engine.say_notice(NOTICE_STOP_LISTENING[timeout_lang])
                    break
                if res.status == "error":
                    cue_stop()
                    logging.error(f"Ctrl+Alt+L: listening error: {res.error}")
                    break
                if res.status == "unclear":
                    # Barge-in interrupted active reading but Whisper could not recognize the command:
                    # communicate clearly and offer to repeat or say "continue" to resume reading!
                    cue_stop()
                    barge_in_awaiting_resume[0] = barge_in_doc_box[0] is not None
                    unclear_lang = self._notice_lang(norm_lang(self._keyboard_language()) or res.language or lang)
                    logging.info("Ctrl+Alt+L: voice barge-in utterance was unclear; prompting user to repeat or continue.")
                    self.engine.say_notice(NOTICE_BARGE_IN_UNCLEAR[unclear_lang])
                    if supports_barge_in:
                        if isinstance(self.engine, SpeechEngine):
                            stop_event.wait(0.25)
                    else:
                        self._wait_speech_finish(stop_event)
                    continue
                if not (res.status == "speech" and res.text):
                    continue

                spoken_q = res.text.strip()
                spoken_is_he = any("\u0590" <= ch <= "\u05ff" for ch in spoken_q)
                kb_now = norm_lang(self._keyboard_language())
                notice_lang = self._notice_lang(
                    LANG_HE if (kb_now == LANG_HE or spoken_is_he) else (res.language or lang)
                )

                def _ensure_fresh_snapshot():
                    rt = refresh_thread_box[0]
                    if rt is not None and rt.is_alive():
                        rt.join(timeout=3.0)
                    refresh_thread_box[0] = None
                    if not refreshed_for_utterance[0]:
                        try:
                            fresh = self.window_inspector.inspect_focused(include_screenshot=True)
                            if fresh is not None and fresh.has_content():
                                snapshot_box[0] = fresh
                                self._last_window_snapshot = fresh
                                refreshed_for_utterance[0] = True
                        except Exception:
                            pass
                    return snapshot_box[0]

                def _settle_after_notice() -> None:
                    if supports_barge_in:
                        if isinstance(self.engine, SpeechEngine):
                            stop_event.wait(0.25)
                    else:
                        self._wait_speech_finish(stop_event)

                def _settle_after_playback_start() -> None:
                    # Brief settle so async SAPI5 playback flips is_speaking()=True before mic barge-in
                    # check, without ever blocking until a full document finishes reading.
                    if supports_barge_in and isinstance(self.engine, SpeechEngine):
                        stop_event.wait(0.25)

                def _execute_section_action(snap_now, sec_cmd: dict, reply_lang: str) -> None:
                    act = sec_cmd["action"]
                    sec_num = sec_cmd["section"]
                    if act == "focus":
                        sec, total = self.window_assistant.resolve_section(snap_now, sec_num)
                        if sec is None:
                            msg = (
                                f"יש רק {total} סעיפים בחלון הזה." if reply_lang == LANG_HE else f"There are only {total} sections in this window."
                            )
                            self.engine.say_notice(msg)
                        else:
                            focus_fn = getattr(self.window_inspector, "focus_section", None)
                            if callable(focus_fn):
                                focus_fn(snap_now.hwnd, sec)
                            self._active_section = sec
                            msg = (
                                f"מתמקד בסעיף {sec.index}: {sec.title}."
                                if reply_lang == LANG_HE
                                else f"Focused on section {sec.index}: {sec.title}."
                            )
                            self.engine.say_notice(msg)
                        _settle_after_notice()
                        return
                    if act == "edit_in_section":
                        sec, total = self.window_assistant.resolve_section(snap_now, sec_num)
                        if sec is None:
                            msg = (
                                f"יש רק {total} סעיפים בחלון הזה." if reply_lang == LANG_HE else f"There are only {total} sections in this window."
                            )
                            self.engine.say_notice(msg)
                        else:
                            self._active_section = sec
                            nav_fn = getattr(self.window_inspector, "focus_next_editable", None)
                            edit_ctx = nav_fn(snap_now.hwnd, section=sec, index=sec_cmd.get("field_index", 1)) if callable(nav_fn) else None
                            if edit_ctx is not None:
                                self._announce_editable_field(edit_ctx, reply_lang, section_num=sec.index)
                            else:
                                msg = (
                                    f"אין שדות לעריכה בסעיף {sec.index}."
                                    if reply_lang == LANG_HE
                                    else f"There are no editable fields in section {sec.index}."
                                )
                                self.engine.say_notice(msg)
                        _settle_after_notice()
                        return
                    if act == "read":
                        txt, _ok = self.window_assistant.read_section(snap_now, sec_num, language=reply_lang)
                        if txt:
                            self._read_text(txt, play_cue=True)
                            _settle_after_notice()
                        return
                    if act == "translate":
                        t_lang = sec_cmd.get("target_lang") or norm_lang(self._keyboard_language())
                        if t_lang == LANG_HE and not self.engine.has_hebrew_voice():
                            self.engine.say_notice(NOTICE_NO_HEBREW_VOICE)
                            _settle_after_notice()
                            return
                        cue_start()
                        try:
                            txt, _ok = self.window_assistant.translate_section(
                                snap_now, sec_num, target_lang=t_lang, notice_lang=reply_lang
                            )
                        finally:
                            cue_stop()
                        if txt:
                            self._read_text(txt, play_cue=True)
                            _settle_after_notice()
                        return
                    if act == "summarize":
                        cue_start()
                        try:
                            txt, _ok = self.window_assistant.summarize_section(
                                snap_now, sec_num, language=reply_lang, cancelled=lambda: stop_event.is_set()
                            )
                        finally:
                            cue_stop()
                        if txt:
                            self._read_text(txt, play_cue=True)
                            _settle_after_notice()
                        return
                    if act == "describe_images":
                        cue_start()
                        try:
                            txt, _ok = self.window_assistant.describe_section_images(
                                snap_now, sec_num, language=reply_lang, cancelled=lambda: stop_event.is_set()
                            )
                        finally:
                            cue_stop()
                        if txt:
                            self._read_text(txt, play_cue=True)
                            _settle_after_notice()
                        return

                # 0. Stop listening always wins immediately (even in writing mode or confirmation)
                if _SPOKEN_STOP_LISTENING_RE.match(spoken_q):
                    cue_stop()
                    self._writing_mode = False
                    pending_confirm = None
                    stop_lang = self._notice_lang(kb_now or res.language or lang)
                    logging.info(f"Ctrl+Alt+L: spoken stop-listening command ({spoken_q!r}).")
                    self.engine.stop()
                    self.engine.say_notice(NOTICE_STOP_LISTENING[stop_lang])
                    break

                # 1. Pending confirmation resolution (replace translation / word choice / cmd vs write / guess)
                if pending_confirm is not None:
                    cue_stop()
                    p_item = pending_confirm
                    pending_confirm = None
                    conf = match_spoken_confirm(spoken_q)
                    ptype = p_item["type"]
                    if ptype in ("replace_translation", "replace_selected"):
                        if conf == "yes":
                            repl_txt = p_item.get("replacement", p_item.get("translated", ""))
                            if repl_txt and hasattr(self.capturer, "replace_selected_text"):
                                self.capturer.replace_selected_text(repl_txt)
                            self.engine.say_notice(NOTICE_REPLACED[notice_lang])
                        else:
                            self.engine.say_notice(NOTICE_KEPT_ORIGINAL[notice_lang])
                        _settle_after_notice()
                        continue
                    if ptype == "selected_cmd_confirm":
                        if conf == "yes":
                            pending_confirm = _execute_selected_text_cmd(
                                p_item["cmd"],
                                p_item["sel_txt"],
                                p_item["is_editable"],
                                notice_lang,
                                kb_now,
                            )
                        else:
                            self.engine.say_notice(NOTICE_CANCELLED[notice_lang])
                            _settle_after_notice()
                        continue
                    if ptype == "word_choice":
                        options = p_item["options"]
                        chosen = None
                        if conf in ("1", "2", "3"):
                            idx_opt = int(conf) - 1
                            if 0 <= idx_opt < len(options):
                                chosen = options[idx_opt]
                        elif conf == "no":
                            self.engine.say_notice(NOTICE_CANCELLED[notice_lang])
                            _settle_after_notice()
                            continue
                        else:
                            # Allow repeating one of the offered options directly
                            low_sq = _clean_spoken_cmd(spoken_q).lower()
                            for opt in options:
                                if _clean_spoken_cmd(opt).lower() == low_sq:
                                    chosen = opt
                                    break
                        if chosen is not None:
                            edit_ctx_fn_wc = getattr(self.window_inspector, "focused_edit_context", None)
                            edit_ctx_wc = edit_ctx_fn_wc() if callable(edit_ctx_fn_wc) else None
                            _insert_dictated(chosen, edit_ctx_wc)
                            self.engine.say_notice(chosen)
                        else:
                            self.engine.say_notice(NOTICE_CANCELLED[notice_lang])
                        _settle_after_notice()
                        continue
                    if ptype == "guess_confirm":
                        if conf == "yes":
                            snap_now = _ensure_fresh_snapshot()
                            _execute_section_action(snap_now, p_item["action"], notice_lang)
                        else:
                            self.engine.say_notice(NOTICE_CANCELLED[notice_lang])
                            _settle_after_notice()
                        continue
                    if ptype == "cmd_or_write":
                        if conf == "write":
                            edit_ctx_fn_w = getattr(self.window_inspector, "focused_edit_context", None)
                            edit_ctx_w = edit_ctx_fn_w() if callable(edit_ctx_fn_w) else None
                            if edit_ctx_w is not None and edit_ctx_w.is_editable and edit_ctx_w.has_selection:
                                # Never overwrite selected text without explicit confirmation!
                                txt_w = p_item["text"]
                                pending_confirm = {
                                    "type": "replace_selected",
                                    "replacement": txt_w,
                                    "kind": "write",
                                }
                                prompt_w = (
                                    f"יש טקסט מסומן. להחליף אותו ב: {txt_w}? אמור כן או לא."
                                    if notice_lang == LANG_HE else
                                    f"Text is selected. Replace it with: {txt_w}? Say yes or no."
                                )
                                self.engine.say_notice(prompt_w)
                                _settle_after_notice()
                            else:
                                _insert_dictated(p_item["text"], edit_ctx_w)
                            continue
                        if conf == "no":
                            self.engine.say_notice(NOTICE_CANCELLED[notice_lang])
                            _settle_after_notice()
                            continue
                        if conf == "command":
                            # Fall through and execute p_item["text"] as a command below!
                            spoken_q = p_item["text"]
                            spoken_is_he = any("\u0590" <= ch <= "\u05ff" for ch in spoken_q)
                            notice_lang = self._notice_lang(
                                LANG_HE if (kb_now == LANG_HE or spoken_is_he) else (res.language or lang)
                            )
                        else:
                            self.engine.say_notice(NOTICE_CANCELLED[notice_lang])
                            _settle_after_notice()
                            continue

                    if ptype == "delete_selected":
                        if conf == "yes":
                            if hasattr(self.capturer, "delete_last_word_or_sign"):
                                self.capturer.delete_last_word_or_sign(prev_char=".")
                            last_dictated_ended_with_word[0] = False
                        else:
                            self.engine.say_notice(NOTICE_KEPT_ORIGINAL[notice_lang])
                            _settle_after_notice()
                        continue

                # 1b. Literal "write <command>" / "כתוב <פקודה>" escape when ALREADY in writing mode
                if self._writing_mode:
                    lit_text = match_spoken_literal_write(spoken_q)
                    if lit_text is not None:
                        cue_stop()
                        edit_ctx_fn_lit = getattr(self.window_inspector, "focused_edit_context", None)
                        edit_ctx_lit = edit_ctx_fn_lit() if callable(edit_ctx_fn_lit) else None
                        if edit_ctx_lit is not None and getattr(edit_ctx_lit, "is_editable", True) is False:
                            self._writing_mode = False
                            self.engine.say_notice(NOTICE_NOT_IN_EDITABLE[notice_lang])
                            _settle_after_notice()
                            continue
                        has_sel_lit = (
                            edit_ctx_lit is not None
                            and getattr(edit_ctx_lit, "has_selection", False) is True
                            and isinstance(getattr(edit_ctx_lit, "selected_text", None), str)
                            and bool(edit_ctx_lit.selected_text)
                        )
                        if has_sel_lit:
                            pending_confirm = {
                                "type": "replace_selected",
                                "replacement": lit_text,
                                "kind": "write",
                            }
                            prompt_lit = (
                                f"יש טקסט מסומן. להחליף את הטקסט המסומן ב: {lit_text}? אמור כן או לא."
                                if notice_lang == LANG_HE else
                                f"Text is selected. Replace the selected text with: {lit_text}? Say yes or no."
                            )
                            self.engine.say_notice(prompt_lit)
                            _settle_after_notice()
                        else:
                            logging.info(f"Ctrl+Alt+L: literal write command -> {lit_text!r}.")
                            _insert_dictated(lit_text, edit_ctx_lit)
                        continue

                # 1c. Voice Help ("help please" / "עזרה בבקשה" and "help with <topic>" / "עזרה עם <נושא>")
                help_cmd = match_spoken_help(spoken_q)
                if help_cmd is not None:
                    from src.voice_help import answer_help_with, build_full_voice_help

                    h_kind, h_topic = help_cmd
                    barge_in_awaiting_resume[0] = False
                    barge_in_doc_box[0] = None
                    barge_in_word_box[0] = None
                    if h_kind == "full":
                        cue_stop()
                        logging.info(f"Ctrl+Alt+L: reading full voice commands help ({notice_lang}).")
                        help_text = build_full_voice_help(notice_lang)
                    else:
                        logging.info(f"Ctrl+Alt+L: focused voice help for topic {h_topic!r} ({notice_lang}).")
                        cue_start()
                        try:
                            help_text = answer_help_with(
                                h_topic,
                                language=notice_lang,
                                local_model_getter=self._local_vision_model,
                                cancelled=lambda: stop_event.is_set(),
                            )
                        finally:
                            cue_stop()
                    if help_text and not stop_event.is_set():
                        self._read_text(help_text, play_cue=True)
                        _settle_after_playback_start()
                    continue

                # 2. Spoken stop-speech interrupt
                if _SPOKEN_STOP_SPEECH_RE.match(spoken_q):
                    cue_stop()
                    barge_in_awaiting_resume[0] = False
                    barge_in_doc_box[0] = None
                    barge_in_word_box[0] = None
                    logging.info(f"Ctrl+Alt+L: spoken stop-speech interrupt ({spoken_q!r}).")
                    self.engine.stop()
                    continue

                # 3. Verbal playback controls (forward/backward xN, faster/slower, continue/resume)
                playback_cmd = match_spoken_playback_nav(spoken_q)
                active_doc = self._current_doc or barge_in_doc_box[0]
                reading_now = (
                    was_reading_before
                    or barge_in_occurred[0]
                    or barge_in_awaiting_resume[0]
                    or self._is_reading_active()
                )
                if playback_cmd is not None:
                    pb_act, pb_count = playback_cmd
                    use_saved_word = (
                        (barge_in_occurred[0] or barge_in_awaiting_resume[0])
                        and barge_in_word_box[0] is not None
                    )
                    if pb_act in ("faster", "slower"):
                        cue_stop()
                        barge_in_awaiting_resume[0] = False
                        logging.info(f"Ctrl+Alt+L: verbal speed command ({spoken_q!r}) -> {pb_act} x{pb_count}.")
                        delta = pb_count if pb_act == "faster" else -pb_count
                        resume_doc = active_doc if (reading_now and active_doc is not None and active_doc.total_words > 0) else None
                        resume_idx = barge_in_word_box[0] if (resume_doc is barge_in_doc_box[0] and use_saved_word) else None
                        self._apply_verbal_speed_change(
                            delta, doc_override=resume_doc, word_idx_override=resume_idx, notice_lang=notice_lang
                        )
                        if resume_doc is not None:
                            _settle_after_playback_start()
                        else:
                            _settle_after_notice()
                        continue
                    if pb_act == "continue" and active_doc is not None and active_doc.total_words > 0:
                        cue_stop()
                        barge_in_awaiting_resume[0] = False
                        resume_idx = (
                            barge_in_word_box[0]
                            if barge_in_word_box[0] is not None
                            else self.engine.get_current_word_index(active_doc)
                        )
                        logging.info(f"Ctrl+Alt+L: resuming reading from word {resume_idx}.")
                        self._enable_navigation_hotkeys()
                        self.engine.seek_and_play(active_doc, active_doc.clamp_word_index(resume_idx))
                        self._set_current_doc(active_doc)
                        _settle_after_playback_start()
                        continue
                    if pb_act in ("forward", "backward") and (reading_now or barge_in_doc_box[0] is not None) and active_doc is not None and active_doc.total_words > 0:
                        cue_stop()
                        barge_in_awaiting_resume[0] = False
                        delta = pb_count if pb_act == "forward" else -pb_count
                        base_idx = (
                            barge_in_word_box[0]
                            if use_saved_word
                            else self.engine.get_current_word_index(active_doc)
                        )
                        target_idx = active_doc.clamp_word_index(base_idx + delta)
                        barge_in_word_box[0] = target_idx
                        logging.info(
                            f"Ctrl+Alt+L: verbal playback command ({spoken_q!r}) -> {pb_act} x{pb_count} "
                            f"(word {base_idx} -> {target_idx})."
                        )
                        self._enable_navigation_hotkeys()
                        self.engine.seek_and_play(active_doc, target_idx)
                        self._set_current_doc(active_doc)
                        _settle_after_playback_start()
                        continue
                # User moved on to a non-playback command: clear any stale barge-in resume snapshot.
                barge_in_awaiting_resume[0] = False
                barge_in_doc_box[0] = None
                barge_in_word_box[0] = None

                # 4. Write-mode toggle & dictation language commands ('write', 'stop write', 'write in Hebrew/English')
                write_cmd = match_spoken_write_mode(spoken_q, in_editable=False)
                edit_ctx_write = None
                if write_cmd is None and not self._writing_mode and re.match(
                    r"^(?:please\s+)?right(?:\s+please)?$",
                    _clean_spoken_cmd(spoken_q),
                    re.I,
                ):
                    edit_ctx_fn_w0 = getattr(self.window_inspector, "focused_edit_context", None)
                    edit_ctx_write = edit_ctx_fn_w0() if callable(edit_ctx_fn_w0) else None
                    if edit_ctx_write is not None and getattr(edit_ctx_write, "is_editable", False) is True:
                        write_cmd = match_spoken_write_mode(spoken_q, in_editable=True)
                if write_cmd is not None:
                    cue_stop()
                    w_kind, w_lang, w_inline = write_cmd
                    if w_kind == "stop_writing":
                        self._writing_mode = False
                        self._dictation_lang = None
                        logging.info("Ctrl+Alt+L: stopped writing mode (still listening).")
                        self.engine.say_notice(NOTICE_STOPPED_WRITING[notice_lang])
                        _settle_after_notice()
                        continue
                    if edit_ctx_write is None:
                        edit_ctx_fn = getattr(self.window_inspector, "focused_edit_context", None)
                        edit_ctx_write = edit_ctx_fn() if callable(edit_ctx_fn) else None
                    if edit_ctx_write is not None and getattr(edit_ctx_write, "is_editable", True) is False:
                        self.engine.say_notice(NOTICE_NOT_IN_EDITABLE[notice_lang])
                        _settle_after_notice()
                        continue
                    self._writing_mode = True
                    if w_kind == "write_lang" and w_lang:
                        self._dictation_lang = w_lang
                        notice = NOTICE_WRITING_HEBREW[notice_lang] if w_lang == LANG_HE else NOTICE_WRITING_ENGLISH[notice_lang]
                    else:
                        self._dictation_lang = None
                        notice = NOTICE_WRITING_STARTED[notice_lang]
                    logging.info(f"Ctrl+Alt+L: writing mode ON (dictation_lang={self._dictation_lang or 'keyboard'}).")
                    if w_inline:
                        has_sel_w = (
                            edit_ctx_write is not None
                            and getattr(edit_ctx_write, "has_selection", False) is True
                            and isinstance(getattr(edit_ctx_write, "selected_text", None), str)
                            and bool(edit_ctx_write.selected_text)
                        )
                        if has_sel_w:
                            pending_confirm = {
                                "type": "replace_selected",
                                "replacement": w_inline,
                                "kind": "write",
                            }
                            prompt_w_sel = (
                                f"יש טקסט מסומן. להחליף את הטקסט המסומן ב: {w_inline}? אמור כן או לא."
                                if notice_lang == LANG_HE else
                                f"Text is selected. Replace the selected text with: {w_inline}? Say yes or no."
                            )
                            self.engine.say_notice(prompt_w_sel)
                            _settle_after_notice()
                        else:
                            _insert_dictated(w_inline, edit_ctx_write)
                    else:
                        self.engine.say_notice(notice)
                        _settle_after_notice()
                    continue

                # 4b. "new line" / "next line" / "שורה חדשה" / "שורה הבאה"
                if match_spoken_new_line(spoken_q):
                    edit_ctx_fn_nl = getattr(self.window_inspector, "focused_edit_context", None)
                    edit_ctx_nl = edit_ctx_fn_nl() if callable(edit_ctx_fn_nl) else None
                    if edit_ctx_nl is None or getattr(edit_ctx_nl, "is_editable", False) is True:
                        cue_stop()
                        use_shift = _should_use_shift_enter(edit_ctx_nl)
                        logging.info(f"Ctrl+Alt+L: new line command (shift_enter={use_shift}).")
                        if hasattr(self.capturer, "send_new_line"):
                            self.capturer.send_new_line(use_shift_enter=use_shift)
                        last_dictated_ended_with_word[0] = False
                        continue
                    cue_stop()
                    self.engine.say_notice(NOTICE_NOT_IN_EDITABLE[notice_lang])
                    _settle_after_notice()
                    continue

                # 4c. "delete" / "מחק" (delete last word or punctuation sign)
                if match_spoken_delete(spoken_q):
                    edit_ctx_fn_del = getattr(self.window_inspector, "focused_edit_context", None)
                    edit_ctx_del = edit_ctx_fn_del() if callable(edit_ctx_fn_del) else None
                    if edit_ctx_del is not None and getattr(edit_ctx_del, "is_editable", True) is False:
                        cue_stop()
                        self.engine.say_notice(NOTICE_NOT_IN_EDITABLE[notice_lang])
                        _settle_after_notice()
                        continue
                    cue_stop()
                    has_sel_del = (
                        edit_ctx_del is not None
                        and getattr(edit_ctx_del, "has_selection", False) is True
                        and isinstance(getattr(edit_ctx_del, "selected_text", None), str)
                        and bool(edit_ctx_del.selected_text)
                    )
                    if has_sel_del:
                        pending_confirm = {"type": "delete_selected"}
                        prompt_del = (
                            "יש טקסט מסומן. למחוק את הטקסט המסומן? אמור כן או לא."
                            if notice_lang == LANG_HE else
                            "Text is selected. Delete the selected text? Say yes or no."
                        )
                        self.engine.say_notice(prompt_del)
                        _settle_after_notice()
                        continue
                    raw_prev_del = getattr(edit_ctx_del, "prev_char", None) if edit_ctx_del is not None else None
                    prev_del = raw_prev_del if isinstance(raw_prev_del, str) else None
                    logging.info(f"Ctrl+Alt+L: delete last word/sign (prev_char={prev_del!r}).")
                    if hasattr(self.capturer, "delete_last_word_or_sign"):
                        self.capturer.delete_last_word_or_sign(prev_char=prev_del)
                    last_dictated_ended_with_word[0] = False
                    continue

                # 5. Form editable-field navigation ('next to edit' / 'הבא לערוך', 'previous to edit' / 'הקודם לערוך')
                edit_nav = match_spoken_edit_nav(spoken_q)
                if edit_nav is not None:
                    cue_stop()
                    snap_now = _ensure_fresh_snapshot()
                    nav_fn = getattr(self.window_inspector, "focus_next_editable", None)
                    edit_ctx = nav_fn(snap_now.hwnd, reverse=(edit_nav == "prev")) if (snap_now and callable(nav_fn)) else None
                    if edit_ctx is not None:
                        self._announce_editable_field(edit_ctx, notice_lang)
                    else:
                        self.engine.say_notice(NOTICE_NO_EDITABLE_FIELDS[notice_lang])
                    _settle_after_notice()
                    continue

                def _execute_selected_text_cmd(
                    cmd_spec: dict,
                    sel_txt: str,
                    is_editable: bool,
                    n_lang: str,
                    kb_lang_now: str,
                ) -> Optional[dict]:
                    """Execute a confirmed or explicit selected-text command. NEVER replaces selected
                    text directly: always reads the result aloud and returns a pending_confirm dict so
                    replacement happens ONLY after explicit user confirmation."""
                    cmd_kind = cmd_spec["cmd"]
                    if cmd_kind == "read_selection":
                        cue_stop()
                        self._read_text(sel_txt, play_cue=True)
                        _settle_after_playback_start()
                        return None
                    if cmd_kind in ("spelling", "improve"):
                        cue_stop()
                        if not is_editable:
                            self.engine.say_notice(NOTICE_NO_SELECTED_TEXT[n_lang])
                            _settle_after_notice()
                            return None
                        cue_start()
                        try:
                            if cmd_kind == "spelling":
                                updated, err = self.window_assistant.correct_spelling(
                                    sel_txt, cancelled=lambda: stop_event.is_set()
                                )
                            else:
                                updated, err = self.window_assistant.improve_wording(
                                    sel_txt, cancelled=lambda: stop_event.is_set()
                                )
                        finally:
                            cue_stop()
                        if err == "no_llm":
                            self.engine.say_notice(NOTICE_LLM_NOT_INSTALLED[n_lang])
                            _settle_after_notice()
                            return None
                        if updated:
                            self._read_text(updated, play_cue=True)
                            self._wait_speech_finish(stop_event)
                            if not stop_event.is_set():
                                prompt_map = (
                                    PROMPT_REPLACE_SPELLING if cmd_kind == "spelling" else PROMPT_REPLACE_IMPROVED
                                )
                                self.engine.say_notice(prompt_map[n_lang])
                                _settle_after_notice()
                                return {
                                    "type": "replace_selected",
                                    "replacement": updated,
                                    "kind": cmd_kind,
                                }
                            return None
                        self.engine.say_notice(NOTICE_KEPT_ORIGINAL[n_lang])
                        _settle_after_notice()
                        return None
                    if cmd_kind == "translate_selection":
                        explicit_target = cmd_spec.get("target_lang")
                        t_lang = explicit_target or kb_lang_now
                        plan = plan_translation(sel_txt, t_lang)
                        if not plan.translate:
                            # Same as Ctrl+Alt+T: text is already in the target language -> read as-is.
                            cue_stop()
                            logging.info(
                                f"Ctrl+Alt+L translate: text is already in target language ({t_lang}); reading as-is."
                            )
                            self._read_text(sel_txt, play_cue=True)
                            _settle_after_playback_start()
                            return None
                        if plan.target == LANG_HE and not self.engine.has_hebrew_voice():
                            cue_stop()
                            self.engine.say_notice(NOTICE_NO_HEBREW_VOICE)
                            _settle_after_notice()
                            return None
                        cue_start()
                        try:
                            translated = (
                                self._translate_for_images(sel_txt, plan.source, plan.target)
                                if self._translate_for_images
                                else ""
                            )
                        finally:
                            cue_stop()
                        if not translated:
                            self.engine.say_notice(NOTICE_TRANSLATION_FAILED)
                            _settle_after_notice()
                            return None
                        self._read_text(translated, play_cue=True)
                        if is_editable and not stop_event.is_set():
                            # Ask "Replace the text with the translated text?" / "להחליף את הטקסט בתרגום?"
                            # and listen for 2 seconds (never stuck waiting 30s in pending_confirm!).
                            self._confirm_replace_editable_translation(
                                translated,
                                n_lang,
                                timeout_s=TRANSLATE_REPLACE_CONFIRM_SECONDS,
                                parent_stop=stop_event,
                            )
                        else:
                            _settle_after_playback_start()
                        return None
                    return None

                # 6. Selected-text commands ('read', 'translate', 'spelling correction', 'improve wording/text')
                text_edit_cmd = match_spoken_text_edit_cmd(spoken_q)
                if text_edit_cmd is not None:
                    edit_ctx_fn = getattr(self.window_inspector, "focused_edit_context", None)
                    edit_ctx = edit_ctx_fn() if callable(edit_ctx_fn) else None
                    raw_sel = getattr(edit_ctx, "selected_text", "") if (edit_ctx is not None and getattr(edit_ctx, "has_selection", False) is True) else ""
                    sel_txt = raw_sel if isinstance(raw_sel, str) else ""
                    is_editable = bool(edit_ctx is not None and getattr(edit_ctx, "is_editable", False) is True)
                    if not sel_txt and hasattr(self.capturer, "get_selected_text"):
                        try:
                            cap_sel = self.capturer.get_selected_text()
                            sel_txt = cap_sel if isinstance(cap_sel, str) else ""
                        except Exception:
                            sel_txt = ""
                    # If in writing_mode with NO selected text, ask whether user meant command or text!
                    if self._writing_mode and not sel_txt:
                        cue_stop()
                        pending_confirm = {"type": "cmd_or_write", "text": spoken_q}
                        self.engine.say_notice(PROMPT_CMD_OR_WRITE[notice_lang])
                        _settle_after_notice()
                        continue
                    if not sel_txt:
                        cue_stop()
                        self.engine.say_notice(NOTICE_NO_SELECTED_TEXT[notice_lang])
                        _settle_after_notice()
                        continue
                    pending_confirm = _execute_selected_text_cmd(
                        text_edit_cmd,
                        sel_txt,
                        is_editable,
                        notice_lang,
                        kb_now,
                    )
                    continue

                # 7. Active writing mode (dictation into focused editable field!)
                if self._writing_mode:
                    edit_ctx_fn = getattr(self.window_inspector, "focused_edit_context", None)
                    edit_ctx = edit_ctx_fn() if callable(edit_ctx_fn) else None
                    if edit_ctx is not None and not edit_ctx.is_editable:
                        cue_stop()
                        self._writing_mode = False
                        self.engine.say_notice(NOTICE_NOT_IN_EDITABLE[notice_lang])
                        _settle_after_notice()
                        continue
                    # Disambiguate command-like utterances while writing (Requirement 4)
                    looks_like_cmd = bool(
                        match_spoken_text_edit_cmd(spoken_q)
                        or parse_section_command(spoken_q)
                        or match_spoken_describe_window(spoken_q)
                        or match_spoken_browser_scroll(spoken_q)
                        or match_spoken_browser_nav(spoken_q)
                        or parse_browser_select_instruction(spoken_q)
                    )
                    if looks_like_cmd:
                        cue_stop()
                        pending_confirm = {"type": "cmd_or_write", "text": spoken_q}
                        self.engine.say_notice(PROMPT_CMD_OR_WRITE[notice_lang])
                        _settle_after_notice()
                        continue
                    # If text is currently selected in the editable field, NEVER blindly overwrite it!
                    if (
                        edit_ctx is not None
                        and getattr(edit_ctx, "has_selection", False) is True
                        and isinstance(getattr(edit_ctx, "selected_text", None), str)
                        and edit_ctx.selected_text
                    ):
                        cue_stop()
                        guessed_sel = guess_selected_text_cmd(spoken_q, language=notice_lang)
                        if guessed_sel is not None:
                            g_cmd, g_prompt = guessed_sel
                            pending_confirm = {
                                "type": "selected_cmd_confirm",
                                "cmd": g_cmd,
                                "sel_txt": edit_ctx.selected_text,
                                "is_editable": True,
                            }
                            self.engine.say_notice(g_prompt)
                        else:
                            pending_confirm = {
                                "type": "replace_selected",
                                "replacement": spoken_q,
                                "kind": "write",
                            }
                            prompt_sel = (
                                f"יש טקסט מסומן. להחליף את הטקסט המסומן ב: {spoken_q}? אמור כן או לא."
                                if notice_lang == LANG_HE else
                                f"Text is selected. Replace the selected text with: {spoken_q}? Say yes or no."
                            )
                            self.engine.say_notice(prompt_sel)
                        _settle_after_notice()
                        continue
                    # Low-confidence / unclear dictated word -> offer heard + max 2 close guesses (Requirement 3c)
                    if getattr(res, "low_confidence", False):
                        dict_lang = self._dictation_lang or kb_now
                        cue_start()
                        try:
                            guesses = self.window_assistant.suggest_word_guesses(
                                spoken_q, language=dict_lang, cancelled=lambda: stop_event.is_set()
                            )
                        finally:
                            cue_stop()
                        options = [spoken_q] + guesses[:2]
                        pending_confirm = {"type": "word_choice", "options": options}
                        if notice_lang == LANG_HE:
                            other_opts = " ".join(f"אפשרות {i}: {o}." for i, o in enumerate(options[1:], 2))
                            nums = ", ".join(str(i) for i in range(1, len(options) + 1))
                            self.engine.say_notice(
                                f"לא הייתי בטוח לגבי {spoken_q}. אפשרות 1: לכתוב {spoken_q} בכל זאת. "
                                f"{other_opts} אמור {nums}, או בטל."
                            )
                        else:
                            other_opts = " ".join(f"Option {i}: {o}." for i, o in enumerate(options[1:], 2))
                            nums = ", ".join(str(i) for i in range(1, len(options) + 1))
                            self.engine.say_notice(
                                f"I wasn't sure about {spoken_q}. Option 1: write {spoken_q} anyway. "
                                f"{other_opts} Say {nums}, or cancel."
                            )
                        _settle_after_notice()
                        continue
                    cue_stop()
                    text_to_write = _enforce_explicit_dictation_lang(spoken_q)
                    logging.info(f"Ctrl+Alt+L: dictating into editable field ({len(text_to_write)} chars).")
                    _insert_dictated(text_to_write, edit_ctx)
                    continue

                # 8. "Describe the focused window" / "תאר את החלון שבפוקוס" (behaves like Ctrl+Alt+D)
                if match_spoken_describe_window(spoken_q):
                    snap_now = _ensure_fresh_snapshot()
                    if snap_now is not None:
                        cue_start()
                        try:
                            desc = self.window_assistant.describe_window(
                                snap_now, language=notice_lang, cancelled=lambda: stop_event.is_set()
                            )
                        finally:
                            cue_stop()
                        if desc and not stop_event.is_set():
                            self._read_text(desc, play_cue=True)
                            _settle_after_notice()
                    continue

                # 9. Numbered section commands (read, translate, translate to HE/EN, summarize, images, focus, edit-in-section)
                sec_cmd = parse_section_command(spoken_q)
                if sec_cmd is not None:
                    cue_stop()
                    snap_now = _ensure_fresh_snapshot()
                    if snap_now is not None:
                        _execute_section_action(snap_now, sec_cmd, notice_lang)
                    continue

                # 10. Browser history navigation ('back' / 'forward' when NOT reading in a browser)
                browser_dir = match_spoken_browser_nav(spoken_q)
                if browser_dir is not None:
                    snap_now = _ensure_fresh_snapshot()
                    if snap_now is not None and is_browser_process(getattr(snap_now, "process_name", "")):
                        cue_stop()
                        logging.info(f"Ctrl+Alt+L: browser voice command ({spoken_q!r}) -> go {browser_dir}.")
                        self._browser_nav_fn(snap_now.hwnd, browser_dir)
                        if self._window_assistant is not None and hasattr(self._window_assistant, "reset_session"):
                            self._window_assistant.reset_session()
                        notice = NOTICE_BROWSER_BACK[notice_lang] if browser_dir == "back" else NOTICE_BROWSER_FORWARD[notice_lang]
                        self.engine.say_notice(notice)
                        _settle_after_notice()
                        continue

                # 11. Context-aware scrolling in ANY focused window (inner scrollable frame > active section > main pane)
                scroll_cmd = match_spoken_browser_scroll(spoken_q)
                if scroll_cmd is not None:
                    snap_now = _ensure_fresh_snapshot()
                    if snap_now is not None:
                        cue_stop()
                        scroll_dir, scroll_amount = scroll_cmd
                        scroll_ctx_fn = getattr(self.window_inspector, "scrollable_context_rect", None)
                        target_rect = None
                        if callable(scroll_ctx_fn):
                            try:
                                ctx_rect, _is_inner = scroll_ctx_fn(snap_now.hwnd, active_section=self._active_section)
                                if ctx_rect and (ctx_rect[2] - ctx_rect[0]) >= 80 and (ctx_rect[3] - ctx_rect[1]) >= 80:
                                    target_rect = ctx_rect
                            except Exception:
                                target_rect = None
                        if target_rect is None:
                            if self._active_section is not None and (self._active_section.rect[2] - self._active_section.rect[0]) >= 80:
                                target_rect = self._active_section.rect
                            else:
                                doc_regs = [r for r in getattr(snap_now, "regions", []) if getattr(r, "kind", "") == "document"]
                                target_rect = (
                                    max(doc_regs, key=lambda r: max(0, r.rect[2] - r.rect[0]) * max(0, r.rect[3] - r.rect[1])).rect
                                    if doc_regs
                                    else getattr(snap_now, "rect", None)
                                )
                        logging.info(
                            f"Ctrl+Alt+L: context scroll ({spoken_q!r}) -> {scroll_dir} ({scroll_amount}) rect={target_rect}."
                        )
                        self._browser_scroll_fn(snap_now.hwnd, scroll_dir, scroll_amount, target_rect)
                        if self._window_assistant is not None and hasattr(self._window_assistant, "reset_session"):
                            self._window_assistant.reset_session()
                        self.engine.say_notice(NOTICE_BROWSER_SCROLL[scroll_dir][notice_lang])
                        _settle_after_notice()
                        continue

                # 12. Browser voice text selection
                select_spec = parse_browser_select_instruction(spoken_q)
                if select_spec is not None:
                    snap_now = _ensure_fresh_snapshot()
                    if snap_now is not None and is_browser_process(getattr(snap_now, "process_name", "")):
                        cue_stop()
                        logging.info(
                            f"Ctrl+Alt+L: browser voice text selection ({spoken_q!r}) -> {select_spec}."
                        )
                        select_fn = self._browser_select_fn or getattr(self.window_inspector, "select_browser_text", None)
                        sel_res = select_fn(snap_now.hwnd, spoken_q) if callable(select_fn) else None
                        if sel_res is not None and getattr(sel_res, "ok", False):
                            if getattr(sel_res, "reason", "") == "cleared":
                                self.engine.say_notice(NOTICE_BROWSER_SELECTION_CLEARED[notice_lang])
                            else:
                                self.engine.say_notice(NOTICE_BROWSER_SELECTED[notice_lang])
                        else:
                            self.engine.say_notice(NOTICE_BROWSER_SELECT_NOT_FOUND[notice_lang])
                        _settle_after_notice()
                        continue

                # 12b. When text is selected in an editable field (outside writing mode) and the user
                # spoke an unclear/loose command, guess and ask for confirmation before doing anything!
                edit_ctx_fn_sel = getattr(self.window_inspector, "focused_edit_context", None)
                edit_ctx_sel = edit_ctx_fn_sel() if callable(edit_ctx_fn_sel) else None
                if (
                    edit_ctx_sel is not None
                    and getattr(edit_ctx_sel, "is_editable", False) is True
                    and getattr(edit_ctx_sel, "has_selection", False) is True
                    and isinstance(getattr(edit_ctx_sel, "selected_text", None), str)
                    and edit_ctx_sel.selected_text
                ):
                    guessed_sel = guess_selected_text_cmd(spoken_q, language=notice_lang)
                    if guessed_sel is not None:
                        cue_stop()
                        g_cmd, g_prompt = guessed_sel
                        pending_confirm = {
                            "type": "selected_cmd_confirm",
                            "cmd": g_cmd,
                            "sel_txt": edit_ctx_sel.selected_text,
                            "is_editable": True,
                        }
                        self.engine.say_notice(g_prompt)
                        _settle_after_notice()
                        continue
                    looks_like_window_q = bool(
                        "?" in spoken_q
                        or re.search(
                            r"\b(?:what|where|how|who|which|why|list|count|tell|show|explain|section|window|menu|email|file|paragraph)\b|"
                            r"(?:מה|איפה|איך|מי|איזה|למה|כמה|הצג|ספר|הסבר|סעיף|חלון|תפריט|אימייל|מייל|קובץ|פסקה)",
                            spoken_q,
                            re.I,
                        )
                    )
                    if not looks_like_window_q:
                        cue_stop()
                        self.engine.say_notice(PROMPT_SELECTED_UNCLEAR[notice_lang])
                        _settle_after_notice()
                        continue

                # 13. General focused-window Q&A (with guess-and-confirm when unclear!)
                reply_lang = norm_lang(self._keyboard_language()) or res.language or lang
                logging.info(f"Ctrl+Alt+L request ({res.language} -> {reply_lang}): {spoken_q[:80]!r}")
                ans_cancel = threading.Event()
                with self._listen_lock:
                    self._voice_answer_cancel = ans_cancel
                cue_start()
                try:
                    snap_now = _ensure_fresh_snapshot()
                    answer = self.window_assistant.answer_request(
                        snap_now,
                        spoken_q,
                        language=reply_lang,
                        cancelled=lambda: stop_event.is_set() or ans_cancel.is_set(),
                    )
                    # If assistant couldn't understand, offer a best guess & ask for confirmation
                    # (never execute a guess without confirmation!).
                    from src.window_assistant import NOTICE_CLARIFY_REQUEST
                    if answer == NOTICE_CLARIFY_REQUEST.get(reply_lang):
                        guess_fn = getattr(self.window_assistant, "guess_unclear_command", None)
                        guessed = guess_fn(snap_now, spoken_q, language=reply_lang) if callable(guess_fn) else None
                        if guessed is not None:
                            g_act, g_prompt = guessed
                            pending_confirm = {"type": "guess_confirm", "action": g_act}
                            answer = g_prompt
                finally:
                    cue_stop()
                    with self._listen_lock:
                        if self._voice_answer_cancel is ans_cancel:
                            self._voice_answer_cancel = None
                if answer and not stop_event.is_set() and not ans_cancel.is_set():
                    self._read_text(answer, play_cue=True)
                    _settle_after_notice()
        except Exception as e:
            logging.error(f"Ctrl+Alt+L listen loop failed: {e!r}")
        finally:
            cue_stop()
            self._voice_barge_in_active = False
            self._writing_mode = False
            self._dictation_lang = None
            if self._window_assistant is not None and hasattr(self._window_assistant, "reset_session"):
                self._window_assistant.reset_session()
            with self._listen_lock:
                if self._listen_stop is stop_event:
                    self._listening = False
                    self._listen_stop = None
                    self._voice_answer_cancel = None

    # ------------------------------------------------------------------ browser link navigator (Ctrl+Alt+N)
    def is_navigating_links(self) -> bool:
        return self._navigating_links

    def _enable_link_confirm_hotkeys(self, include_hebrew_key: bool = False) -> None:
        """Temporarily bind 'y', 'Y' (Shift+Y), and Hebrew 'כ' (physical 'F' key) while Ctrl+Alt+N
        is walking browser links so pressing any of them immediately clicks the current link."""
        if not self._link_yes_hooked:
            self.hotkey_mgr.add_hotkey(
                hotkey_id=HOTKEY_ID_LINK_YES_LOWER,
                modifiers=0,
                vk_code=ord("Y"),
                callback=self.on_link_confirm_yes_pressed,
            )
            self.hotkey_mgr.add_hotkey(
                hotkey_id=HOTKEY_ID_LINK_YES_UPPER,
                modifiers=MOD_SHIFT,
                vk_code=ord("Y"),
                callback=self.on_link_confirm_yes_pressed,
            )
            self._link_yes_hooked = True
        if include_hebrew_key and not self._link_yes_he_hooked:
            # On the standard Israeli Hebrew keyboard layout, 'כ' is on physical key 'F' (0x46).
            self.hotkey_mgr.add_hotkey(
                hotkey_id=HOTKEY_ID_LINK_YES_HE,
                modifiers=0,
                vk_code=ord("F"),
                callback=self.on_link_confirm_he_key_pressed,
            )
            self._link_yes_he_hooked = True
        elif not include_hebrew_key and self._link_yes_he_hooked:
            self.hotkey_mgr.remove_hotkey(HOTKEY_ID_LINK_YES_HE)
            self._link_yes_he_hooked = False

    def _disable_link_confirm_hotkeys(self) -> None:
        if self._link_yes_hooked:
            self.hotkey_mgr.remove_hotkey(HOTKEY_ID_LINK_YES_LOWER)
            self.hotkey_mgr.remove_hotkey(HOTKEY_ID_LINK_YES_UPPER)
            self._link_yes_hooked = False
        if self._link_yes_he_hooked:
            self.hotkey_mgr.remove_hotkey(HOTKEY_ID_LINK_YES_HE)
            self._link_yes_he_hooked = False

    def _trigger_link_nav_cmd(self, cmd: str) -> bool:
        """Deliver 'confirm', 'prev', or 'next' immediately to an active Ctrl+Alt+N session."""
        with self._link_nav_lock:
            if not self._navigating_links:
                return False
            self._link_pending_cmd = cmd
            step_ev = self._link_step_stop
        if step_ev is not None:
            step_ev.set()
        self.engine.stop()
        return True

    def _trigger_replace_confirm_yes(self) -> bool:
        with self._replace_confirm_lock:
            ev = self._replace_confirm_ev
            if ev is None:
                return False
            self._replace_confirm_yes = True
        ev.set()
        self.engine.stop()
        return True

    def on_link_confirm_yes_pressed(self) -> None:
        """Pressed 'y' or 'Y' while walking browser links or confirming translation replacement."""
        if self._trigger_link_nav_cmd("confirm"):
            logging.info("Ctrl+Alt+N: keyboard confirmation ('y'/'Y') pressed.")
        elif self._trigger_replace_confirm_yes():
            logging.info("Ctrl+Alt+T: keyboard confirmation ('y'/'Y') to replace with translation.")

    def on_link_confirm_he_key_pressed(self) -> None:
        """Pressed 'כ' (physical F on Hebrew layout) while walking links or confirming replacement."""
        if norm_lang(self._keyboard_language()) == LANG_HE:
            if self._trigger_link_nav_cmd("confirm"):
                logging.info("Ctrl+Alt+N: keyboard confirmation ('כ') pressed.")
            elif self._trigger_replace_confirm_yes():
                logging.info("Ctrl+Alt+T: keyboard confirmation ('כ') to replace with translation.")

    def _stop_link_navigation(self) -> None:
        with self._link_nav_lock:
            ev = self._link_nav_stop
            step_ev = self._link_step_stop
            was_active = self._navigating_links
            self._navigating_links = False
            self._link_nav_stop = None
            self._link_step_stop = None
            self._link_pending_cmd = None
        if step_ev is not None:
            step_ev.set()
        if ev is not None:
            ev.set()
        self._disable_link_confirm_hotkeys()
        if was_active:
            cue = getattr(self.engine, "cue", None)
            stop_cue = getattr(cue, "stop", None)
            if callable(stop_cue):
                try:
                    stop_cue(ev)
                except Exception:
                    pass
            self.engine.stop()
            if self._current_doc is None and not self._browser_nav_hooked:
                self._disable_navigation_hotkeys()
            logging.info("Ctrl+Alt+N: browser link navigation stopped.")

    def _listen_for_link_confirm(
        self,
        stop_event: threading.Event,
        language: str,
        on_speech_end: Callable[[], None],
        on_transcribe_empty: Callable[[], None],
        mic=None,
    ):
        fn = self.voice_listener.listen_once
        target = getattr(fn, "side_effect", None)
        inspect_fn = target if callable(target) else fn
        try:
            params = inspect.signature(inspect_fn).parameters
        except (TypeError, ValueError):
            params = {}
        has_varkw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
        kwargs = {
            "hint_language": language,
            "silence_timeout_s": self._link_confirm_timeout_s,
        }
        if has_varkw or "on_speech_end" in params:
            kwargs["on_speech_end"] = on_speech_end
        if has_varkw or "on_transcribe_empty" in params:
            kwargs["on_transcribe_empty"] = on_transcribe_empty
        if has_varkw or "force_language" in params:
            kwargs["force_language"] = True
        if has_varkw or "short_confirm" in params:
            kwargs["short_confirm"] = True
        if has_varkw or "min_speech_s" in params:
            kwargs["min_speech_s"] = 0.10
        if has_varkw or "end_silence_s" in params:
            kwargs["end_silence_s"] = 0.40
        if (has_varkw or "min_rms" in params) and mic is not None:
            kwargs["min_rms"] = 0.004
        if (has_varkw or "mic" in params) and mic is not None:
            kwargs["mic"] = mic
        return fn(stop_event, **kwargs)

    def _activate_browser_link(self, hwnd: int, link) -> None:
        """Emulate clicking ``link`` in browser ``hwnd`` (UIA InvokePattern first, DPI-aware mouse fallback)."""
        invoked = False
        if self._click_link_fn is _default_click_window_control:
            inv_fn = getattr(self.window_inspector, "invoke_browser_link", None)
            if callable(inv_fn):
                try:
                    invoked = bool(inv_fn(hwnd, link))
                except Exception as e:
                    logging.debug(f"Ctrl+Alt+N: UIA invoke raised {e!r}; falling back to mouse click.")
        if not invoked:
            self._click_link_fn(hwnd, link)

    def _drain_mic_while_speaking(self, mic, step_stop: threading.Event, tail_s: float = 0.04) -> None:
        """Keep draining frames from an already-open mic while TTS speaks so zero stale audio sits
        in the Win32 waveIn buffers and single-word 'yes'/'כן' is captured with zero open delay."""
        if mic is None:
            self._wait_speech_finish(step_stop, tail_s=tail_s)
            return
        saw_speaking = False
        if isinstance(self.engine, SpeechEngine) and not self.engine.is_speaking():
            start_deadline = time.monotonic() + 0.2
            while not step_stop.is_set() and time.monotonic() < start_deadline:
                if self.engine.is_speaking():
                    saw_speaking = True
                    break
                time.sleep(0.02)
        deadline = time.monotonic() + 120.0
        while not step_stop.is_set() and time.monotonic() < deadline:
            if not self.engine.is_speaking():
                break
            saw_speaking = True
            try:
                mic.read_chunk(step_stop)
            except Exception:
                time.sleep(0.05)
        if saw_speaking and tail_s > 0 and not step_stop.is_set():
            step_stop.wait(tail_s)

    def on_navigate_links_pressed(self) -> None:
        """Triggered by Ctrl+Alt+N: walk clickable URI links in the focused browser window one by one,
        supporting voice ('yes'/'כן'), keyboard ('y'/'Y'/'כ'), and Ctrl+Alt+Left/Right link navigation."""
        kb_lang = norm_lang(self._keyboard_language())
        notice_lang = self._notice_lang(kb_lang)
        logging.info(f"Hotkey Ctrl+Alt+N triggered (navigating={self._navigating_links}, keyboard={kb_lang}).")
        from src.window_assistant import NOTICE_VOICE_NOT_INSTALLED

        if self._navigating_links:
            self._stop_link_navigation()
            return

        if self._listening:
            self._stop_listening()

        if not self.voice_listener.is_available():
            logging.warning("Ctrl+Alt+N: voice-commands component is not installed.")
            self.engine.say_notice(NOTICE_VOICE_NOT_INSTALLED[notice_lang])
            return

        if self.engine.is_speaking():
            self.engine.stop()

        inspect_token = object()
        cue = getattr(self.engine, "cue", None)
        start_cue = getattr(cue, "start", None)
        stop_cue = getattr(cue, "stop", None)
        if callable(start_cue):
            try:
                start_cue(inspect_token)
            except Exception:
                pass
        try:
            res = self.window_inspector.inspect_browser_links()
        finally:
            if callable(stop_cue):
                try:
                    stop_cue(inspect_token)
                except Exception:
                    pass

        if res is None or not res.is_browser:
            logging.info("Ctrl+Alt+N: focused window is not a browser.")
            self.engine.say_notice(NOTICE_NOT_A_BROWSER[notice_lang])
            return

        if not res.links:
            if getattr(res, "from_selection", False):
                logging.info(f"Ctrl+Alt+N: no clickable links found in selected text ({res.app_name}).")
                self.engine.say_notice(NOTICE_NO_SELECTION_LINKS[notice_lang])
            else:
                logging.info(f"Ctrl+Alt+N: no clickable links found in {res.app_name}.")
                self.engine.say_notice(NOTICE_NO_BROWSER_LINKS[notice_lang])
            return

        if getattr(res, "from_selection", False):
            scope_note = "selected text"
        elif getattr(res, "from_pointer", False):
            scope_note = "pointer link"
        else:
            scope_note = res.app_name
        logging.info(f"Ctrl+Alt+N: found {len(res.links)} clickable link(s) in {scope_note}; starting link walk.")
        stop_event = threading.Event()
        with self._link_nav_lock:
            self._navigating_links = True
            self._link_nav_stop = stop_event
            self._link_step_stop = None
            self._link_pending_cmd = None
        self._enable_navigation_hotkeys()
        self._enable_link_confirm_hotkeys(include_hebrew_key=(kb_lang == LANG_HE))
        worker = threading.Thread(
            target=self._navigate_links_loop,
            args=(res.hwnd, list(res.links), kb_lang, stop_event),
            daemon=True,
            name="LinkNavigatorLoop",
        )
        self._link_nav_thread = worker
        worker.start()

    def _navigate_links_loop(self, hwnd: int, links: List, initial_lang: str, stop_event: threading.Event) -> None:
        cue = getattr(self.engine, "cue", None)

        def cue_start() -> None:
            fn = getattr(cue, "start", None)
            if callable(fn):
                try:
                    fn(stop_event)
                except Exception:
                    pass

        def cue_stop() -> None:
            fn = getattr(cue, "stop", None)
            if callable(fn):
                try:
                    fn(stop_event)
                except Exception:
                    pass

        def consume_cmd() -> Optional[str]:
            with self._link_nav_lock:
                cmd = self._link_pending_cmd
                self._link_pending_cmd = None
                return cmd

        # Keep one mic stream open across all links (when real VoiceListener) so there is zero
        # waveInOpen latency right after "Do you want me to click it?" finishes.
        mic_ctx = None
        mic = None
        open_mic_fn = getattr(self.voice_listener, "open_mic", None)
        if callable(open_mic_fn) and not getattr(self.voice_listener.listen_once, "side_effect", None):
            try:
                mic_ctx = open_mic_fn()
                mic = mic_ctx.__enter__()
            except Exception as e:
                logging.debug(f"Ctrl+Alt+N: persistent mic open failed; using per-link mic: {e!r}")
                mic_ctx = None
                mic = None

        clicked = False
        idx = 0
        try:
            while 0 <= idx < len(links) and not stop_event.is_set():
                link = links[idx]
                step_stop = threading.Event()
                with self._link_nav_lock:
                    if stop_event.is_set():
                        break
                    self._link_step_stop = step_stop
                    self._link_pending_cmd = None

                kb_lang = norm_lang(self._keyboard_language()) or initial_lang
                prompt_lang = self._notice_lang(kb_lang)
                self._enable_link_confirm_hotkeys(include_hebrew_key=(kb_lang == LANG_HE))
                prompt = PROMPT_CLICK_LINK[prompt_lang]
                utterance = f"{link.name}. {prompt}"
                logging.info(f"Ctrl+Alt+N: link {idx + 1}/{len(links)} ({prompt_lang}): {link.name!r}")
                self._read_text(utterance, play_cue=False, cache_doc=False)
                self._drain_mic_while_speaking(mic, step_stop, tail_s=0.04)

                cmd = consume_cmd()
                if stop_event.is_set():
                    break
                if cmd == "confirm":
                    logging.info(f"Ctrl+Alt+N: key confirmed -> clicking link {link.name!r} at {link.rect}.")
                    clicked = True
                    self._activate_browser_link(hwnd, link)
                    break
                if cmd == "prev":
                    idx = max(0, idx - 1)
                    continue
                if cmd == "next":
                    idx += 1
                    continue

                res = self._listen_for_link_confirm(
                    step_stop, prompt_lang, on_speech_end=cue_start, on_transcribe_empty=cue_stop, mic=mic
                )
                cue_stop()

                cmd = consume_cmd()
                if stop_event.is_set():
                    break
                if cmd == "confirm":
                    logging.info(f"Ctrl+Alt+N: key confirmed -> clicking link {link.name!r} at {link.rect}.")
                    clicked = True
                    self._activate_browser_link(hwnd, link)
                    break
                if cmd == "prev":
                    idx = max(0, idx - 1)
                    continue
                if cmd == "next":
                    idx += 1
                    continue
                if res.status == "stopped":
                    break
                if res.status == "error":
                    logging.error(f"Ctrl+Alt+N: listening error: {res.error}")
                    break
                if res.status == "speech" and is_click_yes(res.text, prompt_lang):
                    logging.info(f"Ctrl+Alt+N: voice confirmed ({res.text!r}) -> clicking link {link.name!r} at {link.rect}.")
                    clicked = True
                    self._activate_browser_link(hwnd, link)
                    break
                idx += 1

            if not clicked and not stop_event.is_set():
                end_lang = self._notice_lang(norm_lang(self._keyboard_language()) or initial_lang)
                self.engine.say_notice(NOTICE_NO_MORE_LINKS[end_lang])
        except Exception as e:
            logging.error(f"Ctrl+Alt+N link navigator loop failed: {e!r}")
        finally:
            cue_stop()
            if mic_ctx is not None:
                try:
                    mic_ctx.__exit__(None, None, None)
                except Exception:
                    pass
            self._disable_link_confirm_hotkeys()
            with self._link_nav_lock:
                if self._link_nav_stop is stop_event:
                    self._navigating_links = False
                    self._link_nav_stop = None
                    self._link_step_stop = None
                    self._link_pending_cmd = None
            if self._current_doc is None and not self._browser_nav_hooked:
                self._disable_navigation_hotkeys()

    def on_translate_pressed(self) -> None:
        """Triggered by Ctrl+Alt+T: translate the selection into the current keyboard language
        and read it. Text already in that language is read as-is. Like Ctrl+Alt+R it toggles:
        pressing it while anything is speaking or being prepared (a translation, a picture
        description or its waiting cue, a Ctrl+Alt+R read) only stops it."""
        # Read the layout at key-press time, before the copy changes focus/input state.
        kb_lang = self._keyboard_language()
        logging.info(f"Hotkey Ctrl+Alt+T triggered (keyboard language: {kb_lang}).")
        self._cancel_pending_voice_answer()
        self._stop_link_navigation()
        if self.engine.is_speaking():
            # Same as Ctrl+Alt+R: stopping cancels the stream, so a running translation or
            # description and the waiting cue end at once and nothing is spoken later.
            logging.info("Currently speaking - stopping speech.")
            self.engine.stop()
            return

        text = self.capturer.get_selected_text()
        image_parts = self._add_screen_images(text, self._captured_image_parts())
        if image_parts:
            self._translate_with_images(image_parts, kb_lang)
            return
        if not text or not self.capturer.has_speakable_content(text):
            logging.info(f"Ctrl+Alt+T: no valid text captured (raw: {text!r}).")
            if self._describe_image_under_cursor(language=kb_lang, translate_text=True):
                return
            pointer_text = self._unselectable_text_under_cursor()
            if pointer_text:
                logging.info(f"Ctrl+Alt+T without a selection: using unselectable element under the pointer ({len(pointer_text)} chars).")
                text = pointer_text
            else:
                if self._announce_capture_failure():
                    return
                if self._describe_clipboard_image(language=kb_lang, translate_text=True):
                    return
                if self.feedback_beeps:
                    try:
                        winsound.MessageBeep(winsound.MB_ICONASTERISK)
                    except Exception:
                        pass
                return

        plan = plan_translation(text, kb_lang)
        if not plan.translate:
            logging.info(f"Ctrl+Alt+T: text is already in the keyboard language ({kb_lang}); reading as-is.")
            self._read_text(text)
            return
        if plan.target == "he" and not self.engine.has_hebrew_voice():
            self.engine.say_notice(NOTICE_NO_HEBREW_VOICE)
            return
        if not self.translator.is_installed():
            logging.warning("Ctrl+Alt+T: the optional translation component is not installed.")
            self.engine.say_notice(NOTICE_TRANSLATION_NOT_INSTALLED)
            return
        is_editable_selection = False
        if self._window_inspector is not None or isinstance(self.capturer, TextCapturer):
            try:
                edit_ctx_fn = getattr(self.window_inspector, "focused_edit_context", None)
                if callable(edit_ctx_fn):
                    ectx = edit_ctx_fn()
                    is_editable_selection = bool(ectx and ectx.is_editable)
            except Exception:
                is_editable_selection = False
        if is_editable_selection and self._voice_listener is None:
            # Preload Whisper in background while translating/reading so the 2s voice confirmation
            # after Ctrl+Alt+T has zero cold-start delay.
            try:
                vl = self.voice_listener
                preload_fn = getattr(getattr(vl, "transcriber", None), "preload", None)
                if vl.is_available() and callable(preload_fn):
                    threading.Thread(target=preload_fn, daemon=True, name="WhisperPreload").start()
            except Exception:
                pass
        translated_text = self._translate_and_read(text, plan.source, plan.target)
        if is_editable_selection and translated_text:
            self._confirm_replace_editable_translation(translated_text, kb_lang)

    def _confirm_replace_editable_translation(
        self,
        translated_text: str,
        kb_lang: str,
        timeout_s: float = TRANSLATE_REPLACE_CONFIRM_SECONDS,
        parent_stop: Optional[threading.Event] = None,
    ) -> None:
        """After reading a translation of editable selected text, ask 'Replace the text with the
        translated text?' / 'להחליף את הטקסט בתרגום?' and listen for ``timeout_s`` (2 seconds).
        Replaces only if confirmed via voice ('yes'/'כן') or keyboard ('y'/'Y'/'כ')."""
        notice_lang = self._notice_lang(kb_lang)
        ev = threading.Event()
        with self._replace_confirm_lock:
            self._replace_confirm_ev = ev
            self._replace_confirm_yes = False

        def _is_cancelled() -> bool:
            return ev.is_set() or (parent_stop is not None and parent_stop.is_set())

        include_he_key = norm_lang(kb_lang) == LANG_HE or norm_lang(self._keyboard_language()) == LANG_HE
        self._enable_link_confirm_hotkeys(include_hebrew_key=include_he_key)

        mic_ctx = None
        mic = None
        try:
            self._wait_speech_finish(parent_stop or ev)

            confirmed = False
            explicit_no = False
            with self._replace_confirm_lock:
                confirmed = self._replace_confirm_yes

            voice_ready = not confirmed and not _is_cancelled() and (
                self._voice_listener is not None or self.voice_listener.is_available()
            )

            # Inspect listen_once signature so real VoiceListener gets pre-opened mic, barge-in,
            # short single-word VAD thresholds, and bilingual short_confirm=True, while lightweight
            # unit-test mocks keep receiving only the arguments they accept.
            listen_fn = self.voice_listener.listen_once if voice_ready else None
            params = {}
            has_varkw = False
            if listen_fn is not None:
                target_fn = getattr(listen_fn, "side_effect", None)
                inspect_fn = target_fn if callable(target_fn) else listen_fn
                try:
                    params = inspect.signature(inspect_fn).parameters
                    has_varkw = any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
                except (TypeError, ValueError):
                    params = {}
                    has_varkw = False

            use_live_barge_in = (
                voice_ready
                and not has_varkw
                and "is_tts_speaking" in params
                and "short_confirm" in params
            )

            # Pre-open the microphone BEFORE speaking the prompt so there is ZERO waveInOpen /
            # Bluetooth HFP wake-up delay eating into the 2-second confirmation window.
            if use_live_barge_in:
                open_mic_fn = getattr(self.voice_listener, "open_mic", None)
                if callable(open_mic_fn):
                    try:
                        mic_ctx = open_mic_fn()
                        mic = mic_ctx.__enter__()
                    except Exception as e:
                        logging.debug(f"Translate replace confirm: mic pre-open failed: {e!r}")
                        mic_ctx = None
                        mic = None

            if not confirmed and not _is_cancelled():
                self.engine.say_notice(PROMPT_REPLACE_TRANSLATION[notice_lang])
                if use_live_barge_in:
                    # Wait briefly for real SAPI5 / Piper clip playback to flip is_speaking()=True
                    # so listen_once tracks TTS cleanly and starts the 2s timer right after the prompt.
                    if isinstance(self.engine, SpeechEngine) and not self.engine.is_speaking():
                        start_deadline = time.monotonic() + 0.25
                        while not _is_cancelled() and time.monotonic() < start_deadline:
                            if self.engine.is_speaking():
                                break
                            time.sleep(0.02)
                else:
                    self._wait_speech_finish(parent_stop or ev)

            with self._replace_confirm_lock:
                confirmed = self._replace_confirm_yes

            if not confirmed and not _is_cancelled():
                if voice_ready and listen_fn is not None:
                    try:
                        # Mirror parent_stop into ev so pressing Ctrl+Alt+L also stops the listener.
                        stop_bridge = None
                        if parent_stop is not None and use_live_barge_in:
                            def _bridge_parent():
                                while not ev.is_set():
                                    if parent_stop.is_set():
                                        ev.set()
                                        return
                                    time.sleep(0.05)
                            stop_bridge = threading.Thread(target=_bridge_parent, daemon=True)
                            stop_bridge.start()

                        kwargs = {
                            "hint_language": notice_lang,
                            "silence_timeout_s": timeout_s,
                        }
                        if use_live_barge_in:
                            kwargs["min_speech_s"] = 0.10
                            kwargs["end_silence_s"] = 0.35
                            kwargs["min_rms"] = 0.004
                            kwargs["short_confirm"] = True
                            kwargs["is_tts_speaking"] = lambda: bool(
                                self.engine.is_speaking() and not self.engine.is_paused()
                            )
                            kwargs["on_barge_in"] = lambda: self.engine.stop()
                            if mic is not None:
                                kwargs["mic"] = mic
                        elif has_varkw or "short_confirm" in params:
                            kwargs["short_confirm"] = True

                        res = listen_fn(ev, **kwargs)
                        ans = match_spoken_confirm(res.text) if res.status == "speech" else None
                        logging.info(
                            f"Translate replace confirm: status={res.status}, "
                            f"text={res.text!r}, lang={res.language}, parsed={ans!r}."
                        )
                        if res.status == "speech":
                            if ans == "yes":
                                confirmed = True
                            else:
                                explicit_no = True
                    except Exception as e:
                        logging.warning(f"Translate replace confirm voice listen failed: {e!r}")
                else:
                    ev.wait(timeout_s)
            with self._replace_confirm_lock:
                confirmed = confirmed or self._replace_confirm_yes
            if confirmed:
                if hasattr(self.capturer, "replace_selected_text"):
                    self.capturer.replace_selected_text(translated_text)
                self.engine.say_notice(NOTICE_REPLACED[notice_lang])
            elif explicit_no:
                self.engine.say_notice(NOTICE_KEPT_ORIGINAL[notice_lang])
        finally:
            ev.set()
            if mic_ctx is not None:
                try:
                    mic_ctx.__exit__(None, None, None)
                except Exception:
                    pass
            with self._replace_confirm_lock:
                if self._replace_confirm_ev is ev:
                    self._replace_confirm_ev = None
                    self._replace_confirm_yes = False
            if not self._navigating_links:
                self._disable_link_confirm_hotkeys()

    def _translate_with_images(self, parts: List, kb_lang: str) -> None:
        """Ctrl+Alt+T on a selection with images: the text is translated as usual and every image
        is described in the keyboard language (text images translated, numbers kept exact)."""
        target = norm_lang(kb_lang)
        full_text = " ".join(p.text for p in parts if isinstance(p, TextPart))
        needs_translation = any(plan_translation(p.text, target).translate
                                for p in parts if isinstance(p, TextPart) and p.text.strip())
        if needs_translation and not self.translator.is_installed():
            logging.warning("Ctrl+Alt+T: the optional translation component is not installed.")
            self.engine.say_notice(NOTICE_TRANSLATION_NOT_INSTALLED)
            return
        logging.info(f"Ctrl+Alt+T: selection with images ({len(full_text)} chars of text) -> {target}.")
        self._read_with_images(parts, languages=[target] * len(parts), translate_to=target)

    def _translate_and_read(self, text: str, source: str, target: str) -> str:
        """Translate sentence by sentence into an open-ended read. Returns the translated text
        if completed without cancellation, else ''. No lock is held: pressing Ctrl+Alt+T (or
        Ctrl+Alt+R) again cancels this stream, after which this loop stops at once (a running
        TranslateGemma request is aborted) and can no longer touch the new read."""
        logging.info(f"Ctrl+Alt+T: translating {len(text)} chars {source}->{target}.")
        stream = self.engine.start_stream()  # processing cue plays while we translate
        self._current_doc = None
        self._enable_navigation_hotkeys()
        t0 = time.perf_counter()
        appended = 0
        try:
            for piece in self.translator.translate_stream(text, source, target, cancelled=lambda: stream.cancelled):
                if appended == 0:
                    logging.info(f"Ctrl+Alt+T: first sentence translated in {time.perf_counter() - t0:.2f}s.")
                if not stream.append(piece):
                    break  # cancelled
                appended += 1
                doc = TextDocument(stream.text)
                if not stream.cancelled:
                    self._current_doc = doc
        except TranslationCancelled:
            logging.info("Ctrl+Alt+T: translation cancelled.")
            return ""
        except TranslationNotInstalled:
            if not stream.cancelled:
                self.engine.say_notice(NOTICE_TRANSLATION_NOT_INSTALLED)
            return ""
        except Exception as e:
            logging.error(f"Ctrl+Alt+T: translation failed: {e!r}")
            if appended == 0 and not stream.cancelled:
                self.engine.say_notice(NOTICE_TRANSLATION_FAILED)
            return ""
        finally:
            stream.finish()
            if self._current_doc is not None and not stream.cancelled:
                self._set_current_doc(self._current_doc)
        logging.info(
            f"Ctrl+Alt+T: translation complete in {time.perf_counter() - t0:.2f}s "
            f"({appended} piece(s), {len(stream.text)} chars)."
        )
        return "" if stream.cancelled else (stream.text or "").strip()

    def on_pause_pressed(self) -> None:
        """Triggered whenever user presses Ctrl+Alt+Enter (or configured pause_resume shortcut)."""
        logging.info(
            f"Hotkey {format_shortcut_display(self._shortcuts.get('pause_resume', 'ctrl+alt+enter'))} triggered (Pause/Resume)."
        )
        if self.engine.is_paused():
            logging.info("Resuming paused speech.")
            self.engine.resume()
        elif self.engine.is_speaking():
            logging.info("Pausing ongoing speech.")
            self.engine.pause()
        else:
            logging.info("No active speech to pause or resume.")

    def on_speed_up_pressed(self) -> None:
        """Triggered whenever user presses Ctrl+Alt+Up (increase speech speed)."""
        current_rate = self.engine.get_rate()
        new_rate = min(10, current_rate + 1)
        self.engine.set_rate(new_rate)
        logging.info(f"Speech speed increased: {current_rate} -> {new_rate}")
        if self.feedback_beeps:
            try:
                winsound.Beep(1200, 70)
            except Exception:
                pass

    def on_speed_down_pressed(self) -> None:
        """Triggered whenever user presses Ctrl+Alt+Down (decrease speech speed)."""
        current_rate = self.engine.get_rate()
        new_rate = max(-10, current_rate - 1)
        self.engine.set_rate(new_rate)
        logging.info(f"Speech speed decreased: {current_rate} -> {new_rate}")
        if self.feedback_beeps:
            try:
                winsound.Beep(700, 70)
            except Exception:
                pass

    def _try_browser_history_nav(self, direction: str) -> bool:
        """When a browser window is focused and nothing is selected, navigate browser history
        (Go Back / Go Forward) via Ctrl+Alt+Left / Ctrl+Alt+Right."""
        inspector = self._window_inspector
        if inspector is None and isinstance(self.capturer, TextCapturer):
            inspector = self.window_inspector
        if inspector is None:
            return False
        ctx_fn = getattr(inspector, "browser_navigation_context", None)
        if not callable(ctx_fn):
            return False
        try:
            hwnd, is_browser, has_selection = ctx_fn()
        except Exception as e:
            logging.debug(f"Browser navigation context check failed: {e!r}")
            return False
        if not is_browser or has_selection:
            return False
        logging.info(f"Hotkey Ctrl+Alt+{'Left' if direction == 'back' else 'Right'} -> browser go {direction}.")
        return bool(self._browser_nav_fn(hwnd, direction))

    def on_skip_forward_pressed(self) -> None:
        """Triggered whenever user presses Ctrl+Alt+Right: next link in Ctrl+Alt+N, else skip
        forward 1 word while reading, else browser Go Forward when focused on a browser with
        nothing selected."""
        if self._trigger_link_nav_cmd("next"):
            logging.info("Hotkey Ctrl+Alt+Right triggered (Next Browser Link).")
            return
        if not self._current_doc or self._current_doc.total_words == 0:
            if self._try_browser_history_nav("forward"):
                return
            logging.info("Ctrl+Alt+Right pressed but no active document to navigate.")
            if self.feedback_beeps:
                try:
                    winsound.MessageBeep(winsound.MB_ICONASTERISK)
                except Exception:
                    pass
            return

        logging.info("Hotkey Ctrl+Alt+Right triggered (Skip Forward).")
        self._debouncer.add_step(1, on_first_click=self.engine.pause)

    def on_skip_backward_pressed(self) -> None:
        """Triggered whenever user presses Ctrl+Alt+Left: previous link in Ctrl+Alt+N, else move
        back 1 word while reading, else browser Go Back when focused on a browser with nothing
        selected."""
        if self._trigger_link_nav_cmd("prev"):
            logging.info("Hotkey Ctrl+Alt+Left triggered (Previous Browser Link).")
            return
        if not self._current_doc or self._current_doc.total_words == 0:
            if self._try_browser_history_nav("back"):
                return
            logging.info("Ctrl+Alt+Left pressed but no active document to navigate.")
            if self.feedback_beeps:
                try:
                    winsound.MessageBeep(winsound.MB_ICONASTERISK)
                except Exception:
                    pass
            return

        logging.info("Hotkey Ctrl+Alt+Left triggered (Skip Backward).")
        self._debouncer.add_step(-1, on_first_click=self.engine.pause)

    def _apply_word_navigation(self, delta: int) -> None:
        """Callback invoked after a sequence of navigation clicks settles."""
        if not self._current_doc or self._current_doc.total_words == 0:
            return

        current_idx = self.engine.get_current_word_index(self._current_doc)
        target_idx = self._current_doc.clamp_word_index(current_idx + delta)
        logging.info(
            f"Word navigation applied: delta={delta:+d}, from word {current_idx} -> {target_idx} ('{self._current_doc.spans[target_idx].text}')"
        )

        if self.feedback_beeps:
            try:
                freq = 1100 if delta > 0 else 850
                winsound.Beep(freq, 60)
            except Exception:
                pass

        self.engine.seek_and_play(self._current_doc, target_idx)
        self._set_current_doc(self._current_doc)

    def stop_speech(self) -> None:
        """Immediately stop ongoing speech."""
        self._debouncer.cancel()
        self.engine.stop()

    def start(self) -> None:
        """Register all Ctrl+Alt global hotkeys and start listening."""
        if self._active:
            return

        # Register functional shortcuts (Read, Translate, Pause, SpeedUp, SpeedDown)
        self._register_base_hotkeys()

        # Toggle Passthrough (default: Ctrl + Alt + \, registering both US ANSI VK_OEM_5 and ISO VK_OEM_102)
        pt_mods, pt_vks = self._shortcut_binding("toggle_passthrough")
        self.hotkey_mgr.add_hotkey(
            hotkey_id=HOTKEY_ID_TOGGLE_PASSTHROUGH_1,
            modifiers=pt_mods,
            vk_code=pt_vks[0],
            callback=self.on_toggle_passthrough_pressed,
        )
        if len(pt_vks) > 1:
            self.hotkey_mgr.add_hotkey(
                hotkey_id=HOTKEY_ID_TOGGLE_PASSTHROUGH_2,
                modifiers=pt_mods,
                vk_code=pt_vks[1],
                callback=self.on_toggle_passthrough_pressed,
            )

        self.hotkey_mgr.start()
        if self._clipboard_watcher is not None:
            try:
                self._clipboard_watcher.start()
            except Exception as e:
                logging.error(f"Clipboard watcher could not start: {e!r}")
        # Refresh SAPI5 audio output automatically on laptop wake/unlock so Bluetooth/speaker
        # switches during sleep never leave speech bound to a dead audio endpoint.
        set_resume = getattr(self.hotkey_mgr, "set_on_system_resume", None)
        refresh_audio = getattr(self.engine, "refresh_audio_output", None)
        if callable(set_resume) and callable(refresh_audio):
            set_resume(lambda: refresh_audio(force=True))
        # Load the local Hebrew voice in the background so the first read starts quickly.
        warm_up = getattr(self.engine, "warm_up_async", None)
        if callable(warm_up):
            try:
                warm_up()
            except Exception as e:
                logging.error(f"Voice warm-up could not be started: {e!r}")
        self._active = True
        self._passthrough_active = False
        if isinstance(self.capturer, TextCapturer):
            self._focus_watcher_stop = threading.Event()
            self._focus_watcher_thread = threading.Thread(
                target=self._browser_focus_watcher_loop,
                args=(self._focus_watcher_stop,),
                daemon=True,
                name="BrowserFocusWatcher",
            )
            self._focus_watcher_thread.start()
        logging.info(
            "ReadAloudService started with hotkeys: "
            f"{format_shortcut_display(self._shortcuts['read'])}, "
            f"{format_shortcut_display(self._shortcuts['translate'])}, "
            f"{format_shortcut_display(self._shortcuts['describe_window'])}, "
            f"{format_shortcut_display(self._shortcuts['voice_listen'])}, "
            f"{format_shortcut_display(self._shortcuts['navigate_links'])}, "
            f"{format_shortcut_display(self._shortcuts['pause_resume'])}, "
            f"{format_shortcut_display(self._shortcuts['speed_up'])}, "
            f"{format_shortcut_display(self._shortcuts['speed_down'])}, and "
            f"{format_shortcut_display(self._shortcuts['toggle_passthrough'])} (Passthrough Toggle)."
        )

    def _browser_focus_watcher_loop(self, stop_event: threading.Event) -> None:
        """Dynamically hook Ctrl+Alt+Left/Right while a web browser window is focused (for browser
        Go Back / Go Forward when nothing is selected) and release them when focus moves to IDEs or
        other apps while not reading."""
        from src.window_inspector import is_browser_process

        while not stop_event.is_set() and self._active:
            try:
                if self._passthrough_active:
                    self._browser_nav_hooked = False
                else:
                    hwnd, _, _ = self.capturer.get_foreground_window_info()
                    proc = self.capturer.get_foreground_process_name(hwnd) if hwnd else ""
                    if is_browser_process(proc):
                        if not self._browser_nav_hooked:
                            self._browser_nav_hooked = True
                            self._enable_navigation_hotkeys()
                    else:
                        if self._browser_nav_hooked:
                            self._browser_nav_hooked = False
                            if self._current_doc is None and not self._navigating_links:
                                self._disable_navigation_hotkeys()
            except Exception:
                pass
            stop_event.wait(0.25)

    def stop(self) -> None:
        """Stop listening and cleanly shutdown."""
        if not self._active:
            return
        self._active = False
        self._passthrough_active = False
        self._browser_nav_hooked = False
        if self._focus_watcher_stop is not None:
            self._focus_watcher_stop.set()
            self._focus_watcher_stop = None
        self._stop_listening()
        self._stop_link_navigation()
        self._debouncer.cancel()
        self._disable_navigation_hotkeys()
        self.hotkey_mgr.stop()
        self.engine.stop()
        if self._voice_listener is not None:
            try:
                self._voice_listener.transcriber.unload()
            except Exception as e:
                logging.error(f"Voice transcriber unload failed: {e!r}")
        if self._translator is not None:
            # Release translation models and stop the optional TranslateGemma helper process.
            try:
                self._translator.unload()
            except Exception as e:
                logging.error(f"Translator unload failed: {e!r}")
        if self._image_describer is not None:
            try:
                self._image_describer.close()
            except Exception as e:
                logging.error(f"Image describer shutdown failed: {e!r}")
        if self._clipboard_watcher is not None:
            self._clipboard_watcher.stop()
        logging.info("ReadAloudService stopped.")

    def is_active(self) -> bool:
        return self._active
