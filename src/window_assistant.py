"""High-level focused-window description (Ctrl+Alt+D) and strictly grounded, read-only verbal
reading & exploration (Ctrl+Alt+L). Everything runs 100% locally on this computer.

- ``Ctrl+Alt+D`` (``describe_window``): Hybrid description combining UI Automation named areas
  (menus, toolbars, tabs, folder trees, email/file lists, forms & clickable buttons/links,
  paragraphs, images) with the optional local vision model (Qwen3.5-4B from ``diagram-reading``)
  when installed, falling back cleanly to a pure UIA overview otherwise. Speaks in the keyboard
  language with clear, repeatable area names and saves the overview for follow-up ``Ctrl+Alt+L``
  drill-down requests.
- ``Ctrl+Alt+L`` (``answer_request``): Strictly read-only verbal requests scoped to the focused
  window's text, named areas, forms & clickable buttons, open submenus, and visible images —
  reading specific items (e.g. "read the second email"), sentences, paragraphs, forms, regions,
  describing images via ``ImageDescriber``, or answering grounded questions (asking for
  clarification when a request is unclear).
"""

import logging
import re
from typing import Callable, List, Optional, Tuple

from src.image_language import LANG_EN, LANG_HE, Translate, norm_lang, translate_sentences
from src.image_utils import make_image, prepare_for_upload
from src.translation import detect_text_language
from src.voice_listener import is_whisper_hallucination
from src.window_inspector import WindowControl, WindowImage, WindowRegion, WindowSection, WindowSnapshot

NOTICE_LISTENING = {
    LANG_EN: "Listening.",
    LANG_HE: "מקשיב.",
}
NOTICE_STOP_LISTENING = {
    LANG_EN: "Stop listening.",
    LANG_HE: "מפסיק להקשיב.",
}
NOTICE_VOICE_NOT_INSTALLED = {
    LANG_EN: "Voice commands are not installed.",
    LANG_HE: "פקודות קוליות אינן מותקנות.",
}
NOTICE_NO_FOCUSED_WINDOW = {
    LANG_EN: "Could not inspect the focused window.",
    LANG_HE: "לא הצלחתי לקרוא את החלון הפעיל.",
}
NOTICE_NO_IMAGES = {
    LANG_EN: "There are no visible images in the focused window.",
    LANG_HE: "אין תמונות גלויות בחלון הפעיל.",
}
NOTICE_NOT_IN_WINDOW = {
    LANG_EN: "That information is not in the focused window.",
    LANG_HE: "המידע הזה אינו נמצא בחלון הפעיל.",
}
NOTICE_NO_OPEN_SUBMENU = {
    LANG_EN: "There is no submenu currently open in the focused window.",
    LANG_HE: "אין תפריט משנה פתוח כרגע בחלון הפעיל.",
}
NOTICE_CLARIFY_REQUEST = {
    LANG_EN: "I did not understand your request. Please clarify which area or part of this window you would like me to read or describe.",
    LANG_HE: "לא הבנתי את הבקשה. אפשר להבהיר איזה אזור או חלק מהחלון תרצה שאקריא או אתאר?",
}

WINDOW_OVERVIEW_PROMPT = (
    "Describe this focused application window at a high level for a blind listener using numbered "
    "sections that match the exact numbered sections listed in the verified UI Automation facts below.\n"
    "STRICT FORMAT RULES:\n"
    "1. Start immediately with 'Section 1:' and describe each section in order ('Section 1: ... Section 2: ...').\n"
    "2. Mention the application name in Section 1 and keep each section concise (1-2 sentences) using "
    "clear, repeatable area names (main menu, open submenu, icon toolbar, browser tabs, navigation pane, "
    "list of folders, list of emails, list of files, reading pane, text editor, paragraphs of text, form, "
    "clickable buttons, clickable links, visible images/photos/diagrams).\n"
    "3. Keep the EXACT same section numbers (Section 1 through Section N) as the verified facts below so "
    "the user can follow up with 'read section 2', 'translate section 2', 'summarize section 2', "
    "'focus section 2', or 'describe the images in section 3'.\n"
    "4. If a section contains form fields, buttons, or links, explicitly mention them. Never invent elements.\n"
    "5. Output plain spoken prose with no markdown bullets, asterisks, or headings.\n\n"
    "Verified UI Automation facts for this focused window:\n{context}"
)

SECTION_SUMMARY_PROMPT = (
    "Summarize Section {index} ({title}) of the focused window ({app_name}) for a blind listener "
    "in 3 to 6 clear spoken sentences. Provide MORE concrete detail than a one-sentence overview "
    "(main topics, key facts, numbers, notable items, form fields, buttons, or visual elements), "
    "strictly grounded in the content below. No markdown bullets or asterisks.\n\n"
    "Section {index} content:\n{content}"
)

SPELLING_CORRECTION_PROMPT = (
    "Correct ONLY spelling and typo mistakes in the following {lang_name} text. "
    "Keep the EXACT same language ({lang_name}), meaning, tone, punctuation style, and line structure. "
    "Do NOT translate, do NOT explain, do NOT add quotes or commentary — output ONLY the corrected text.\n\n"
    "{text}"
)

IMPROVE_WORDING_PROMPT = (
    "Improve the wording and clarity of the following {lang_name} text so it reads more naturally "
    "and professionally while preserving ALL facts, meaning, names, numbers, and the EXACT same language "
    "({lang_name}). Do NOT translate, do NOT explain, do NOT add quotes or commentary — output ONLY the improved text.\n\n"
    "{text}"
)

WORD_GUESS_PROMPT = (
    "An offline speech recognizer heard the following {lang_name} dictation with low confidence:\n"
    "\"{text}\"\n"
    "Provide at most 2 close, natural, reasonable alternative phrases or word corrections in {lang_name} "
    "that sound very similar to what was heard and make sense in context. "
    "Output ONLY one alternative per line (maximum 2 lines), with no numbering, quotes, or explanations."
)

WINDOW_QA_PROMPT = (
    "You are a strictly read-only assistant answering a user's spoken request about ONLY the currently "
    "focused window shown in the image and described in the verified UI Automation data below.\n"
    "STRICT RULES:\n"
    "1. Answer ONLY using text, UI controls, images, and visual content present inside this focused window.\n"
    "2. Never use outside knowledge, never guess, and never refer to anything outside this window.\n"
    "3. If a previous high-level overview is included below, map the user's request directly to the areas "
    "mentioned in that overview and read the exact requested details (such as the specific email, file, "
    "paragraph, sentence, section, or area).\n"
    "4. If the requested information is not present in this focused window, reply ONLY with: "
    "'That information is not in the focused window.'\n"
    "5. When reading or describing a form or dialog, always mention its fields and the clickable buttons that exist.\n"
    "6. If the user's request is unclear or ambiguous, briefly ask for clarification.\n"
    "7. Never output conversational filler or pleasantries such as 'You are welcome' or 'Is there anything else I can help you with?'.\n"
    "8. Keep the answer clear and concise for speech (no markdown bullets, asterisks, or headings).\n\n"
    "Focused window content:\n{context}\n\n"
    "User request: {question}"
)

# Conversational reading lead-ins stripped for cleaner verbatim matching (English & Hebrew)
_READ_LEADIN_RE = re.compile(
    r"^(?:"
    r"(?:so|now|then|please|ok|okay|hey|just)\s+|"
    r"(?:i\s+(?:want|would\s+like)\s+you\s+to|can\s+you|could\s+you|would\s+you)\s+|"
    r"(?:אז|עכשיו|בבקשה|שמע|תראה)\s+|"
    r"(?:אני\s+(?:רוצה|רוצים)\s+ש(?:אתה\s+)?)|"
    r"(?:האם\s+)?(?:אתה\s+יכול|את\s+יכולה|תוכל|תוכלי|אפשר)\s+"
    r")+",
    re.I,
)

# Ordinal matching (English & Hebrew)
_ORDINALS: List[Tuple[str, int]] = [
    (r"\b(?:first|1st|one)\b|ראשונה|ראשון", 1),
    (r"\b(?:second|2nd|two)\b|שנייה|שניה|שני", 2),
    (r"\b(?:third|3rd|three)\b|שלישית|שלישי", 3),
    (r"\b(?:fourth|4th|four)\b|רביעית|רביעי", 4),
    (r"\b(?:fifth|5th|five)\b|חמישית|חמישי", 5),
    (r"\b(?:sixth|6th|six)\b|שישית|שישי", 6),
    (r"\b(?:seventh|7th|seven)\b|שביעית|שביעי", 7),
    (r"\b(?:eighth|8th|eight)\b|שמינית|שמיני", 8),
    (r"\b(?:ninth|9th|nine)\b|תשיעית|תשיעי", 9),
    (r"\b(?:tenth|10th|ten)\b|עשירית|עשירי", 10),
    (r"\b(?:eleventh|11th|eleven)\b", 11),
    (r"\b(?:twelfth|12th|twelve)\b", 12),
    (r"\b(?:thirteenth|13th|thirteen)\b", 13),
    (r"\b(?:fourteenth|14th|fourteen)\b", 14),
    (r"\b(?:fifteenth|15th|fifteen)\b", 15),
    (r"\b(?:sixteenth|16th|sixteen)\b", 16),
    (r"\b(?:seventeenth|17th|seventeen)\b", 17),
    (r"\b(?:eighteenth|18th|eighteen)\b", 18),
    (r"\b(?:nineteenth|19th|nineteen)\b", 19),
    (r"\b(?:twentieth|20th|twenty)\b", 20),
]
_LAST_RE = re.compile(r"\b(?:last|final)\b|אחרונה|אחרון", re.I)
_ALL_RE = re.compile(r"\b(?:all|everything|entire|whole)\b|כל\s+הטקסט|הכל|את\s+כול", re.I)
_PARAGRAPH_RE = re.compile(r"\bparagraphs?\b|פסק(?:ה|אות|ת)", re.I)
_SENTENCE_RE = re.compile(r"\bsentences?\b|משפט(?:ים)?", re.I)
_READ_RE = re.compile(
    r"\b(?:read|say|tell\s+me|list|what(?:'s|\s+is)(?:\s+in)?|what\s+are|which(?:\s+is)?|name|give\s+me|show|details?\s+(?:of|about|on))\b|"
    r"להקריא|תקריא?|הקרא|קרא|מה\s+יש|מה\s+כתוב|מהו|מהי|מה\s+הוא|מה\s+היא|מהם|מהן|איזה|איזו|אילו|תן\s+לי|תגיד|פרטים\s+על",
    re.I,
)
_SELECTED_Q_RE = re.compile(
    r"\b(?:which|what)\b.{0,28}\bselected\b|\bselected\s+(?:item|folder|email|file|tab)\b|"
    r"(?:מה|איזה|איזו)\s+.{0,18}נבחר(?:ה|ים|ות)?|הפריט\s+הנבחר",
    re.I,
)
_MAIN_MENU_RE = re.compile(
    r"\b(?:main|top|application)\s+menu\b|\bmenu\s+bar\b|תפריט\s+(?:ראשי|עליון)|שורת\s+תפריטים",
    re.I,
)
_OPEN_MENU_RE = re.compile(
    r"\b(?:sub\s*-?\s*menus?|secondary\s+menus?|open(?:ed)?\s+menus?|drop\s*-?\s*down(?:\s+menu)?|"
    r"pop\s*-?\s*up(?:\s+menu)?|context\s+menu|flyout)\b|"
    r"\bmenu\s+(?:items?\s+)?that(?:'s|\s+is|\s+are|\s+i)\s+(?:open|opened|presented|shown)\b|"
    r"\b(?:of|in)\s+the\s+(?:file|edit|view|search|format|tools|help|window|insert|encoding|language|settings|macro|run|plugins)\s+menu\b|"
    r"תפריט\s+(?:משנה|פתוח|שפתחתי|הנפתח|שמוצג)|תת\s*-?\s*תפריט",
    re.I,
)
_IMAGE_RE = re.compile(r"\b(?:image|images|picture|pictures|photo|photos|diagram|diagrams|chart|graphic)\b|תמונ(?:ה|ות)|תרשים|תרשימים|צילום|גרף", re.I)
_COUNT_RE = re.compile(r"\bhow\s+many\b|כמה", re.I)
_FORM_RE = re.compile(r"\b(?:form|dialog|fields?|inputs?|text\s*box(?:es)?)\b|טופס|שדות|תיבות\s+טקסט", re.I)
_BUTTONS_Q_RE = re.compile(r"\bbuttons?\b|כפתור(?:ים)?", re.I)
_LINKS_Q_RE = re.compile(r"\blinks?\b|קישור(?:ים)?|לינק(?:ים)?", re.I)
_DESCRIBE_RE = re.compile(r"\b(?:describe|explain|summarize|overview|what\s+is\s+in\s+this)\b|תתאר|תאר|הסבר|סכם", re.I)
_SUMMARIZE_RE = re.compile(r"\b(?:summarize|explain|analyze|compare)\b|סכם|הסבר|נתח", re.I)
_WINDOW_OVERVIEW_Q_RE = re.compile(
    r"\b(?:describe|summarize|overview\s+of)\s+(?:this|the)(?:\s+focused)?\s+windows?\b|"
    r"\bwhat(?:'s|\s+is)\s+in\s+(?:this|the)(?:\s+focused)?\s+windows?\b|"
    r"(?:תאר|תתאר|סכם)\s+(?:את\s+)?ה?חלון(?:\s+(?:שבפוקוס|שבפוסט|הפעיל|הנוכחי|הזה))?|"
    r"מה\s+יש\s+בחלון",
    re.I,
)
_SECTION_REF_RE = re.compile(
    r"\b(?:section|part|area)\s+(?:number\s+)?(\d{1,2}|first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth|one|two|three|four|five|six|seven|eight|nine|ten|last)\b|"
    r"\b(first|second|third|fourth|fifth|sixth|seventh|eighth|ninth|tenth|last)\s+(?:section|part|area)\b|"
    r"(?:ב?ה?(?:סעיף|חלק|אזור))\s+(?:מספר\s+)?(\d{1,2}|ראשון|ראשונה|הראשון|הראשונה|אחד|אחת|שני|שנייה|שניה|השני|השנייה|השניה|שניים|שתיים|שלישי|שלישית|השלישי|השלישית|שלוש|שלושה|רביעי|רביעית|הרביעי|הרביעית|ארבע|ארבעה|חמישי|חמישית|החמישי|החמישית|חמש|חמישה|שישי|שישית|שש|שביעי|שביעית|שבע|שמיני|שמינית|שמונה|תשיעי|תשיעית|תשע|עשירי|עשירית|עשר|אחרון|אחרונה|האחרון|האחרונה)",
    re.I,
)
_TRANSLATE_CMD_RE = re.compile(r"\btranslate\b|תרגם|לתרגם|תתרגם", re.I)
_TO_HEBREW_RE = re.compile(r"\b(?:to|into|in)\s+hebrew\b|לעברית|בעברית", re.I)
_TO_ENGLISH_RE = re.compile(r"\b(?:to|into|in)\s+english\b|לאנגלית|באנגלית", re.I)
_FOCUS_CMD_RE = re.compile(r"\b(?:focus(?:\s+on)?|go\s+to|switch\s+to|move\s+to)\b|התמקד|תתמקד|להתמקד|עבור\s+ל|תעבור\s+ל|גש\s+ל", re.I)
_EDITABLE_IN_SEC_RE = re.compile(
    r"\b(?:edit(?:able)?\s*(?:area|box|field|input)?|input\s*(?:box|field)?|text\s*box)\b|"
    r"(?:שדה|אזור|תיבת)\s*(?:ה?עריכה|ה?טקסט|קלט)|לערוך|ערוך",
    re.I,
)
_SEC_ORDINAL_MAP = {
    "first": 1, "one": 1, "1": 1, "ראשון": 1, "ראשונה": 1, "הראשון": 1, "הראשונה": 1, "אחד": 1, "אחת": 1,
    "second": 2, "two": 2, "2": 2, "שני": 2, "שנייה": 2, "שניה": 2, "השני": 2, "השנייה": 2, "השניה": 2, "שניים": 2, "שתיים": 2,
    "third": 3, "three": 3, "3": 3, "שלישי": 3, "שלישית": 3, "השלישי": 3, "השלישית": 3, "שלוש": 3, "שלושה": 3,
    "fourth": 4, "four": 4, "4": 4, "רביעי": 4, "רביעית": 4, "הרביעי": 4, "הרביעית": 4, "ארבע": 4, "ארבעה": 4,
    "fifth": 5, "five": 5, "5": 5, "חמישי": 5, "חמישית": 5, "החמישי": 5, "החמישית": 5, "חמש": 5, "חמישה": 5,
    "sixth": 6, "six": 6, "6": 6, "שישי": 6, "שישית": 6, "שש": 6,
    "seventh": 7, "seven": 7, "7": 7, "שביעי": 7, "שביעית": 7, "שבע": 7,
    "eighth": 8, "eight": 8, "8": 8, "שמיני": 8, "שמינית": 8, "שמונה": 8,
    "ninth": 9, "nine": 9, "9": 9, "תשיעי": 9, "תשיעית": 9, "תשע": 9,
    "tenth": 10, "ten": 10, "10": 10, "עשירי": 10, "עשירית": 10, "עשר": 10,
    "last": -1, "אחרון": -1, "אחרונה": -1, "האחרון": -1, "האחרונה": -1,
}


def parse_section_command(text: str) -> Optional[dict]:
    """Parse numbered-section verbal commands in English or Hebrew:
    - read section N
    - translate section N (keyboard lang) / translate to hebrew|english section N
    - summarize section N
    - describe images/photos/diagrams in section N
    - focus section N
    - go to first/Nth editable area in section N
    Returns a structured dict or None if ``text`` does not reference a numbered section."""
    if not text:
        return None
    cleaned = re.sub(r"[\u0591-\u05c7\u200e\u200f\u202a-\u202e\ufeff]", "", text)
    cleaned = re.sub(r"[.,!?;:\"'״׳…]+", " ", cleaned)
    cleaned = " ".join(cleaned.split()).strip()
    m = _SECTION_REF_RE.search(cleaned)
    if not m:
        return None
    tok = (m.group(1) or m.group(2) or m.group(3) or "").strip().lower()
    sec_num = int(tok) if tok.isdigit() else _SEC_ORDINAL_MAP.get(tok)
    if sec_num is None or sec_num == 0:
        return None

    # 1) Editable area inside section N (e.g. "get into the first editable area in section 3")
    if _EDITABLE_IN_SEC_RE.search(cleaned):
        # Remove the section phrase before looking for an optional field ordinal ("first"/"second")
        without_sec = (cleaned[: m.start()] + " " + cleaned[m.end() :]).strip()
        field_idx = _parse_index(without_sec) or 1
        return {"action": "edit_in_section", "section": sec_num, "field_index": field_idx}

    # 2) Describe images / photos / diagrams in section N
    if _IMAGE_RE.search(cleaned):
        return {"action": "describe_images", "section": sec_num}

    # 3) Translate section N (optional explicit target_lang: 'he' / 'en', else None = keyboard lang)
    if _TRANSLATE_CMD_RE.search(cleaned):
        target_lang: Optional[str] = None
        if _TO_HEBREW_RE.search(cleaned):
            target_lang = LANG_HE
        elif _TO_ENGLISH_RE.search(cleaned):
            target_lang = LANG_EN
        return {"action": "translate", "section": sec_num, "target_lang": target_lang}

    # 4) Summarize section N
    if _SUMMARIZE_RE.search(cleaned) or re.search(r"\bsummary\b|סיכום|תמצית", cleaned, re.I):
        return {"action": "summarize", "section": sec_num}

    # 5) Focus section N
    if _FOCUS_CMD_RE.search(cleaned) and not _READ_RE.search(cleaned):
        return {"action": "focus", "section": sec_num}

    # 6) Read section N (explicit 'read' or bare 'section N')
    if _READ_RE.search(cleaned) or re.match(r"^(?:section|part|area|סעיף|חלק|אזור)\b", cleaned, re.I):
        return {"action": "read", "section": sec_num}

    return {"action": "read", "section": sec_num}
_TEXT_BODY_RE = re.compile(r"\b(?:the\s+)?(?:text|content|body|article)\b|את\s+הטקסט|את\s+התוכן", re.I)
_FACTUAL_Q_RE = re.compile(r"\b(?:what|who|where|when|why|how|which|is\s+there|are\s+there|does|do\s+you)\b|מה|מי|איפה|מתי|למה|איך|האם|כמה", re.I)

_NUMBER_WORDS = {
    "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
    "eleven": 11, "twelve": 12, "fifteen": 15, "twenty": 20,
    "שני": 2, "שתי": 2, "שניים": 2, "שתיים": 2,
    "שלוש": 3, "שלושה": 3, "שלושת": 3,
    "ארבע": 4, "ארבעה": 4, "ארבעת": 4,
    "חמש": 5, "חמישה": 5, "חמשת": 5,
    "שש": 6, "שישה": 6, "ששת": 6,
    "שבע": 7, "שבעה": 7, "שבעת": 7,
    "שמונה": 8, "שמונת": 8,
    "תשע": 9, "תשעה": 9, "תשעת": 9,
    "עשר": 10, "עשרה": 10, "עשרת": 10,
}
_EN_NUM_ALT = r"\d{1,2}|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|fifteen|twenty"
_HE_NUM_ALT = (
    r"\d{1,2}|שני|שתי|שניים|שתיים|שלושת|שלושה|שלוש|ארבעת|ארבעה|ארבע|"
    r"חמשת|חמישה|חמש|ששת|שישה|שש|שבעת|שבעה|שבע|שמונת|שמונה|תשעת|תשעה|תשע|עשרת|עשרה|עשר"
)
_EN_SLICE_RE = re.compile(rf"\b(first|top|last|bottom)\s+({_EN_NUM_ALT})\b", re.I)
_HE_SLICE_FIRST_RE = re.compile(rf"(?:^|\s)({_HE_NUM_ALT})\b.{{0,24}}ה?ראשונ(?:י?ים|ות)", re.I)
_HE_SLICE_LAST_RE = re.compile(rf"(?:^|\s)({_HE_NUM_ALT})\b.{{0,24}}ה?אחרונ(?:י?ים|ות)", re.I)

_REGION_KEYWORDS = {
    "popup_menu": (
        r"\b(?:menus?|sub\s*-?\s*menus?|secondary\s+menus?|drop\s*-?\s*downs?|flyouts?)\b",
        r"תפריט", r"תת\s*-?\s*תפריט",
    ),
    "menu": (r"\bmenus?\b", r"תפריט"),
    "toolbar": (r"\b(?:toolbar|ribbon|icon\s+menu|icons)\b", r"סרגל\s+כלים", r"סרגל\s+אייקונים", r"אייקונים"),
    "tabs": (r"\btabs?\b", r"לשוני(?:ת|ות)", r"טאב(?:ים)?", r"כרטיסיי?(?:ה|ות)"),
    "list": (
        r"\b(?:list|files?|file\s+names?|e-?mails?|messages?|inbox|rows?|entries)\b",
        r"רשימ(?:ה|ת)", r"קבצים", r"קובץ", r"מייל(?:ים)?", r"אימייל(?:ים)?", r"הודע(?:ה|ות)",
    ),
    "tree": (
        r"\b(?:tree|folders?|groups?|side\s*bar|nav(?:igation)?(?:\s+(?:bar|pane|panel|tree))?|left\s+(?:bar|pane|panel))\b",
        r"תיקיי?(?:ה|ות)", r"קבוצות", r"סרגל\s+ניווט", r"חלונית\s+ניווט", r"סרגל\s+שמאלי", r"ניווט",
    ),
    "document": (r"\b(?:reading\s+pane|document|article|page\s+text|body)\b", r"חלונית\s+קריאה", r"מסמך", r"תוכן\s+ההודעה"),
    "editor": (r"\b(?:editor|text\s+area|notes?)\b", r"עורך"),
    "status": (r"\bstatus(?:\s+bar)?\b", r"שורת\s+מצב", r"סטטוס"),
}
_POSITION_KEYWORDS = {
    "left": (r"\bleft\b", r"שמאל"),
    "right": (r"\bright\b", r"ימין"),
    "top": (r"\btop\b", r"למעלה", r"עליון"),
    "bottom": (r"\bbottom\b", r"למטה", r"תחתון"),
    "center": (r"\b(?:center|centre|middle)\b", r"מרכז", r"אמצע"),
}


def _clean_model_text(raw: str) -> str:
    from src.diagram_model import final_answer

    text = final_answer(raw)
    text = re.sub(r"[*_#`]+", "", text)
    lines = [" ".join(l.strip().lstrip("-• ").split()) for l in text.splitlines() if l.strip()]
    return " ".join(lines).strip()


def _parse_count_token(token: str) -> Optional[int]:
    t = token.strip().lower()
    if t.isdigit():
        val = int(t)
        return val if val >= 1 else None
    return _NUMBER_WORDS.get(t)


def _parse_slice(text: str) -> Optional[Tuple[str, int]]:
    """Extract ``('first', N)`` or ``('last', N)`` from requests like 'first 5 emails',
    'top three files', or 'חמשת הקבצים הראשונים'."""
    m = _EN_SLICE_RE.search(text)
    if m:
        n = _parse_count_token(m.group(2))
        if n is not None and n >= 1:
            direction = "first" if m.group(1).lower() in ("first", "top") else "last"
            return direction, n
    m = _HE_SLICE_FIRST_RE.search(text)
    if m:
        n = _parse_count_token(m.group(1))
        if n is not None and n >= 1:
            return "first", n
    m = _HE_SLICE_LAST_RE.search(text)
    if m:
        n = _parse_count_token(m.group(1))
        if n is not None and n >= 1:
            return "last", n
    return None


def _parse_index(text: str) -> Optional[int]:
    """Extract a 1-based index (or -1 for 'last') from an English or Hebrew request."""
    if _LAST_RE.search(text):
        return -1
    m = re.search(r"\b(\d{1,3})(?:st|nd|rd|th)?\b", text, re.I)
    if m:
        val = int(m.group(1))
        if val >= 1:
            return val
    for pat, num in _ORDINALS:
        if re.search(pat, text, re.I):
            return num
    return None


def _split_sentences(paragraphs: List[str]) -> List[str]:
    """Split extracted paragraphs into clean speakable sentences for verbatim sentence lookup."""
    out: List[str] = []
    for p in paragraphs:
        pieces = re.split(r"(?<=[.!?])\s+", p.strip())
        for piece in pieces:
            s = piece.strip()
            if s and any(ch.isalnum() for ch in s):
                out.append(s)
    return out


def _matched_positions(text: str) -> List[str]:
    return [pos for pos, pats in _POSITION_KEYWORDS.items() if any(re.search(p, text, re.I) for p in pats)]


def _matched_kinds(text: str) -> List[str]:
    return [kind for kind, pats in _REGION_KEYWORDS.items() if any(re.search(p, text, re.I) for p in pats)]


def _localize_english(text: str, language: str, translate: Optional[Translate]) -> str:
    language = norm_lang(language)
    if language == LANG_EN or not text:
        return text
    return translate_sentences(text, LANG_EN, language, translate)


class WindowAssistant:
    """High-level window describer (Ctrl+Alt+D) and strictly read-only verbal detail reader (Ctrl+Alt+L)."""

    def __init__(
        self,
        local_model_getter: Optional[Callable[[], Optional[object]]] = None,
        translate: Optional[Translate] = None,
        image_describer=None,
        screen_capture: Optional[Callable[[object], Optional[bytes]]] = None,
    ):
        self._local_model_getter = local_model_getter
        self.translate = translate
        self._image_describer = image_describer
        self._screen_capture = screen_capture
        # Remembers the last Ctrl+Alt+D overview & numbered sections for hwnd so Ctrl+Alt+L
        # follow-ups map 1-to-1 to the exact Section 1..N numbers Ctrl+Alt+D announced.
        self._last_overview: Optional[Tuple[int, str]] = None
        self._last_sections: Optional[Tuple[int, List[WindowSection]]] = None

    def get_sections(self, snapshot: WindowSnapshot) -> List[WindowSection]:
        """Return remembered numbered sections for ``snapshot.hwnd`` if available, else build them."""
        if (
            self._last_sections is not None
            and self._last_sections[0] == snapshot.hwnd
            and self._last_sections[1]
        ):
            return self._last_sections[1]
        secs = snapshot.build_sections()
        self._last_sections = (snapshot.hwnd, secs)
        return secs

    def resolve_section(self, snapshot: WindowSnapshot, section_num: int) -> Tuple[Optional[WindowSection], int]:
        """Resolve a 1-based (or -1 for last) section number against ``snapshot``."""
        secs = self.get_sections(snapshot)
        total = len(secs)
        if not secs:
            return None, 0
        if section_num == -1:
            return secs[-1], total
        if 1 <= section_num <= total:
            return secs[section_num - 1], total
        return None, total

    def reset_session(self) -> None:
        """Hook called when Ctrl+Alt+L starts/stops. Preserves ``_last_overview`` so follow-up
        Ctrl+Alt+L sessions still know the areas just described by Ctrl+Alt+D."""
        return None

    def _vision_model(self):
        if self._local_model_getter is not None:
            try:
                return self._local_model_getter()
            except Exception as e:
                logging.debug(f"Local vision model unavailable for window assistant: {e!r}")
                return None
        return None

    # ------------------------------------------------------------------ Ctrl+Alt+D
    def describe_window(
        self,
        snapshot: WindowSnapshot,
        language: str = LANG_EN,
        cancelled: Callable[[], bool] = lambda: False,
    ) -> str:
        """High-level description of ``snapshot`` in ``language`` ('en' or 'he') using clear,
        repeatable area names so follow-up Ctrl+Alt+L requests can ask for details about any area."""
        language = norm_lang(language)
        if not snapshot or not snapshot.has_content():
            return NOTICE_NO_FOCUSED_WINDOW[language]

        sections = snapshot.build_sections()
        english = ""
        model = self._vision_model()
        if model is not None and snapshot.screenshot:
            try:
                img = make_image(snapshot.screenshot, "window")
                if img is not None:
                    gpu = getattr(model, "device", "cpu") == "cuda"
                    edge = 1024 if gpu else 768
                    prep = prepare_for_upload(img, max_edge=edge, upscale_below=0)
                    if prep is not None:
                        prompt = WINDOW_OVERVIEW_PROMPT.format(context=snapshot.summary_context(4500))
                        raw = model.describe_raw(prep[0], prep[1], cancelled=cancelled, prompt=prompt, max_tokens=500)
                        cand = _clean_model_text(raw)
                        # Ensure the spoken overview always starts with "Section 1" so section
                        # numbering matches self._last_sections 1-to-1.
                        if cand and re.match(r"^section\s+1\b", cand, re.I):
                            english = cand
                        elif cand and re.search(r"\bsection\s+1\b", cand, re.I):
                            m_s1 = re.search(r"\bsection\s+1\b", cand, re.I)
                            english = cand[m_s1.start() :]
                        elif cand:
                            english = f"Section 1: {cand}" if len(sections) <= 1 else snapshot.fallback_overview(sections)
            except Exception as e:
                logging.warning(f"Vision window overview failed; falling back to UIA summary: {e!r}")

        if not english:
            english = snapshot.fallback_overview(sections)
        self._last_sections = (snapshot.hwnd, sections)
        self._last_overview = (snapshot.hwnd, english)
        return _localize_english(english, language, self.translate)

    # ------------------------------------------------------------------ Section operations
    def read_section(self, snapshot: WindowSnapshot, section_num: int, language: str = LANG_EN) -> Tuple[str, bool]:
        """Return ``(text, ok)`` for reading numbered section ``section_num`` verbatim."""
        language = norm_lang(language)
        sec, total = self.resolve_section(snapshot, section_num)
        if sec is None:
            msg = (
                f"There are only {total} sections in this window."
                if total
                else "There are no sections in this window."
            )
            return _localize_english(msg, language, self.translate), False
        return sec.readable_text(), True

    def translate_section(
        self,
        snapshot: WindowSnapshot,
        section_num: int,
        target_lang: str,
        notice_lang: str = LANG_EN,
    ) -> Tuple[str, bool]:
        """Translate numbered section ``section_num`` into ``target_lang`` ('en' or 'he')."""
        target_lang = norm_lang(target_lang)
        notice_lang = norm_lang(notice_lang)
        sec, total = self.resolve_section(snapshot, section_num)
        if sec is None:
            msg = f"There are only {total} sections in this window." if total else "There are no sections in this window."
            return _localize_english(msg, notice_lang, self.translate), False
        text = sec.readable_text()
        if not text:
            return _localize_english(f"Section {sec.index} has no text to translate.", notice_lang, self.translate), False
        src = detect_text_language(text)
        if src is None or src == target_lang:
            return text, True
        if self.translate is None:
            return _localize_english("Translation is not installed.", notice_lang, self.translate), False
        translated = translate_sentences(text, src, target_lang, self.translate)
        return translated or text, True

    def summarize_section(
        self,
        snapshot: WindowSnapshot,
        section_num: int,
        language: str = LANG_EN,
        cancelled: Callable[[], bool] = lambda: False,
    ) -> Tuple[str, bool]:
        """Summarize numbered section ``section_num`` with more detail than the Ctrl+Alt+D overview."""
        language = norm_lang(language)
        sec, total = self.resolve_section(snapshot, section_num)
        if sec is None:
            msg = f"There are only {total} sections in this window." if total else "There are no sections in this window."
            return _localize_english(msg, language, self.translate), False

        content_parts: List[str] = [f"Title: {sec.title} ({sec.kind}, {sec.position})"]
        if sec.selected:
            content_parts.append(f"Selected item: {sec.selected}")
        if sec.items:
            content_parts.append(f"Items ({len(sec.items)}): " + ", ".join(sec.items[:40]))
        if sec.text:
            content_parts.append(f"Text:\n{sec.text[:3500]}")
        if sec.controls:
            ctrls = ", ".join(
                f"{c.name or c.kind} ({c.kind})" + (f" = {c.value}" if c.value else "")
                for c in sec.controls[:20]
            )
            content_parts.append(f"Controls: {ctrls}")
        if sec.images:
            imgs = ", ".join(im.name or f"Image {im.index}" for im in sec.images[:8])
            content_parts.append(f"Images ({len(sec.images)}): {imgs}")
        sec_content = "\n".join(content_parts)

        model = self._vision_model()
        if model is not None:
            try:
                prompt = SECTION_SUMMARY_PROMPT.format(
                    index=sec.index, title=sec.title, app_name=snapshot.app_name, content=sec_content
                )
                chat_fn = getattr(model, "chat_text", None)
                if callable(chat_fn):
                    raw = chat_fn(prompt, cancelled=cancelled, max_tokens=420)
                elif snapshot.screenshot:
                    img = make_image(snapshot.screenshot, "window")
                    prep = prepare_for_upload(img, max_edge=768, upscale_below=0) if img else None
                    raw = model.describe_raw(prep[0], prep[1], cancelled=cancelled, prompt=prompt, max_tokens=420) if prep else ""
                else:
                    raw = ""
                ans = _clean_model_text(raw)
                if ans:
                    return _localize_english(ans, language, self.translate), True
            except Exception as e:
                logging.warning(f"Local LLM section summary failed; using structured fallback: {e!r}")

        # Detailed UIA fallback (richer than the one-sentence high-level Ctrl+Alt+D overview)
        details: List[str] = [f"Section {sec.index} is the {sec.title} at the {sec.position}."]
        if sec.selected:
            details.append(f"Currently selected: {sec.selected}.")
        if sec.items:
            shown = ", ".join(sec.items[:10])
            more = f", plus {len(sec.items) - 10} more" if len(sec.items) > 10 else ""
            details.append(f"It lists {len(sec.items)} items, including: {shown}{more}.")
        if sec.text and not sec.items:
            sents = _split_sentences([sec.text])
            preview = " ".join(sents[:3]) if sents else sec.text[:400]
            details.append(f"It contains {len(sents)} sentence{'s' if len(sents) != 1 else ''}. Opening details: {preview}")
        if sec.controls:
            fields = [c for c in sec.controls if c.kind in ("input", "checkbox", "radio", "combobox")]
            btns = [c for c in sec.controls if c.kind == "button" and c.enabled]
            if fields:
                details.append("Editable fields: " + ", ".join(c.name or c.kind for c in fields[:8]) + ".")
            if btns:
                details.append("Clickable buttons: " + ", ".join(c.name for c in btns[:8]) + ".")
        if sec.images:
            details.append(f"It includes {len(sec.images)} image{'s' if len(sec.images) != 1 else ''}.")
        return _localize_english(" ".join(details), language, self.translate), True

    def describe_section_images(
        self,
        snapshot: WindowSnapshot,
        section_num: int,
        language: str = LANG_EN,
        cancelled: Callable[[], bool] = lambda: False,
    ) -> Tuple[str, bool]:
        """Describe every image / photo / diagram in numbered section ``section_num``."""
        language = norm_lang(language)
        sec, total = self.resolve_section(snapshot, section_num)
        if sec is None:
            msg = f"There are only {total} sections in this window." if total else "There are no sections in this window."
            return _localize_english(msg, language, self.translate), False

        imgs = list(sec.images)
        descriptions: List[str] = []
        if imgs and self._image_describer is not None and self._screen_capture is not None:
            for idx_im, im in enumerate(imgs, 1):
                if cancelled():
                    break
                data = self._screen_capture(im.screen_image)
                if not data:
                    continue
                img_obj = make_image(data, "window", im.name)
                if img_obj is None:
                    continue
                res = self._image_describer.describe(img_obj, allow_engine=True, cancelled=cancelled, language=language)
                if res and res.text:
                    prefix = (
                        f"תמונה {idx_im}: " if language == LANG_HE else f"Image {idx_im}: "
                    ) if len(imgs) > 1 else ""
                    descriptions.append(f"{prefix}{res.text}")
        if descriptions:
            return " ".join(descriptions), True

        # Fallback: if section has no UIA Image elements (e.g. inline SVG/canvas diagram) but we
        # have a screenshot + local vision model, ask Qwen to describe any images in that section.
        model = self._vision_model()
        if model is not None and snapshot.screenshot:
            try:
                img_obj = make_image(snapshot.screenshot, "window")
                prep = prepare_for_upload(img_obj, max_edge=1024 if getattr(model, "device", "cpu") == "cuda" else 768, upscale_below=0) if img_obj else None
                if prep is not None:
                    prompt = (
                        f"Look ONLY at Section {sec.index} ({sec.title}, at the {sec.position}) of this window. "
                        "Describe every image, photo, chart, or diagram visible in that section in detail. "
                        "If there are no images, photos, or diagrams in that section, reply ONLY with: "
                        "'There are no images in this section.'"
                    )
                    raw = model.describe_raw(prep[0], prep[1], cancelled=cancelled, prompt=prompt, max_tokens=450)
                    ans = _clean_model_text(raw)
                    if ans:
                        return _localize_english(ans, language, self.translate), True
            except Exception as e:
                logging.warning(f"Vision fallback for section images failed: {e!r}")

        msg = f"There are no visible images in section {sec.index}."
        return _localize_english(msg, language, self.translate), False

    # ------------------------------------------------------------------ Text editing & close-word guesses
    def correct_spelling(
        self,
        text: str,
        cancelled: Callable[[], bool] = lambda: False,
    ) -> Tuple[Optional[str], str]:
        """Correct spelling errors in ``text`` in its OWN language (independent of keyboard state).
        Returns ``(corrected_text, error_code)``."""
        if not (text or "").strip():
            return None, "empty"
        text_lang = detect_text_language(text) or LANG_EN
        lang_name = "Hebrew" if text_lang == LANG_HE else "English"
        model = self._vision_model()
        if model is None:
            return None, "no_llm"
        chat_fn = getattr(model, "chat_text", None)
        if not callable(chat_fn):
            return None, "no_llm"
        try:
            prompt = SPELLING_CORRECTION_PROMPT.format(lang_name=lang_name, text=text)
            raw = chat_fn(prompt, cancelled=cancelled, max_tokens=max(256, len(text) + 128))
            cleaned = _clean_model_text(raw).strip("\"'")
            if cleaned:
                return cleaned, ""
        except Exception as e:
            logging.warning(f"Spelling correction failed: {e!r}")
        return None, "failed"

    def improve_wording(
        self,
        text: str,
        cancelled: Callable[[], bool] = lambda: False,
    ) -> Tuple[Optional[str], str]:
        """Improve wording of ``text`` in its OWN language (independent of keyboard state).
        Returns ``(improved_text, error_code)``."""
        if not (text or "").strip():
            return None, "empty"
        text_lang = detect_text_language(text) or LANG_EN
        lang_name = "Hebrew" if text_lang == LANG_HE else "English"
        model = self._vision_model()
        if model is None:
            return None, "no_llm"
        chat_fn = getattr(model, "chat_text", None)
        if not callable(chat_fn):
            return None, "no_llm"
        try:
            prompt = IMPROVE_WORDING_PROMPT.format(lang_name=lang_name, text=text)
            raw = chat_fn(prompt, cancelled=cancelled, max_tokens=max(256, len(text) + 180))
            cleaned = _clean_model_text(raw).strip("\"'")
            if cleaned:
                return cleaned, ""
        except Exception as e:
            logging.warning(f"Improve wording failed: {e!r}")
        return None, "failed"

    def suggest_word_guesses(
        self,
        heard_text: str,
        language: str = LANG_EN,
        cancelled: Callable[[], bool] = lambda: False,
    ) -> List[str]:
        """Return at most 2 close, reasonable replacement guesses for an uncertain dictated word/phrase."""
        heard = (heard_text or "").strip()
        if not heard:
            return []
        lang = norm_lang(language)
        lang_name = "Hebrew" if lang == LANG_HE else "English"
        guesses: List[str] = []
        model = self._vision_model()
        chat_fn = getattr(model, "chat_text", None) if model is not None else None
        if callable(chat_fn):
            try:
                from src.diagram_model import final_answer

                prompt = WORD_GUESS_PROMPT.format(lang_name=lang_name, text=heard)
                raw = final_answer(chat_fn(prompt, cancelled=cancelled, max_tokens=100))
                for line in (raw or "").splitlines():
                    cand = re.sub(r"^\s*(?:\d+[.)]\s*|[-•*]\s*)", "", line).strip().strip("\"'״׳")
                    if cand and cand.lower() != heard.lower() and cand not in guesses:
                        guesses.append(cand)
                        if len(guesses) >= 2:
                            break
            except Exception as e:
                logging.debug(f"Close-word guess generation failed: {e!r}")
        return guesses[:2]

    def guess_unclear_command(
        self,
        snapshot: WindowSnapshot,
        raw_instruction: str,
        language: str = LANG_EN,
    ) -> Optional[Tuple[dict, str]]:
        """Best-effort guess for an ambiguous/partial command so the service can ask for explicit
        confirmation before ever executing a guess. Returns ``(action_dict, confirm_question)`` or None."""
        q = (raw_instruction or "").strip()
        if not q:
            return None
        lang = norm_lang(language)
        secs = self.get_sections(snapshot)
        if not secs:
            return None
        low = q.lower()
        # Look for a bare number or ordinal when user omitted 'section' (e.g. "read 2", "summarize 3")
        idx = _parse_index(q)
        if idx is not None and (idx == -1 or 1 <= idx <= len(secs)):
            target_sec = secs[-1] if idx == -1 else secs[idx - 1]
            if _TRANSLATE_CMD_RE.search(q):
                t_lang = LANG_HE if _TO_HEBREW_RE.search(q) else (LANG_EN if _TO_ENGLISH_RE.search(q) else None)
                act = {"action": "translate", "section": target_sec.index, "target_lang": t_lang}
                desc_en = f"translate section {target_sec.index}"
                desc_he = f"לתרגם את סעיף {target_sec.index}"
            elif _SUMMARIZE_RE.search(q):
                act = {"action": "summarize", "section": target_sec.index}
                desc_en = f"summarize section {target_sec.index}"
                desc_he = f"לסכם את סעיף {target_sec.index}"
            elif _IMAGE_RE.search(q):
                act = {"action": "describe_images", "section": target_sec.index}
                desc_en = f"describe the images in section {target_sec.index}"
                desc_he = f"לתאר את התמונות בסעיף {target_sec.index}"
            elif _FOCUS_CMD_RE.search(q):
                act = {"action": "focus", "section": target_sec.index}
                desc_en = f"focus section {target_sec.index}"
                desc_he = f"להתמקד בסעיף {target_sec.index}"
            elif _READ_RE.search(q) or len(low.split()) <= 3:
                act = {"action": "read", "section": target_sec.index}
                desc_en = f"read section {target_sec.index}"
                desc_he = f"להקריא את סעיף {target_sec.index}"
            else:
                return None
            prompt = (
                f"לא בטוח שהבנתי — התכוונת {desc_he}? אמור כן או לא."
                if lang == LANG_HE
                else f"I'm not sure — did you mean to {desc_en}? Say yes or no."
            )
            return act, prompt
        # Bare "summarize" / "translate" without specifying which section
        if _SUMMARIZE_RE.search(q) and len(low.split()) <= 3:
            main_sec = next((s for s in secs if s.kind in ("document", "editor")), secs[0])
            act = {"action": "summarize", "section": main_sec.index}
            prompt = (
                f"לא בטוח איזה סעיף התכוונת — לסכם את סעיף {main_sec.index} ({main_sec.title})? אמור כן או לא."
                if lang == LANG_HE
                else f"I'm not sure which section you meant — summarize section {main_sec.index} ({main_sec.title})? Say yes or no."
            )
            return act, prompt
        return None

    # ------------------------------------------------------------------ Ctrl+Alt+L (read-only)
    def answer_request(
        self,
        snapshot: WindowSnapshot,
        instruction: str,
        language: str = LANG_EN,
        cancelled: Callable[[], bool] = lambda: False,
    ) -> str:
        """Fulfill a read-only spoken request strictly against ``snapshot`` (focused window only)."""
        language = norm_lang(language)
        if not snapshot or not snapshot.has_content():
            return NOTICE_NO_FOCUSED_WINDOW[language]
        raw_q = (instruction or "").strip()
        if not raw_q or is_whisper_hallucination(raw_q):
            return ""
        q = _READ_LEADIN_RE.sub("", raw_q).strip() or raw_q

        # 0. Explicit request to re-describe the whole window -> reuse describe_window
        if _WINDOW_OVERVIEW_Q_RE.search(q):
            return self.describe_window(snapshot, language=language, cancelled=cancelled)

        # 0.5. Direct numbered section commands (read/translate/summarize/describe images)
        sec_cmd = parse_section_command(raw_q)
        if sec_cmd is not None:
            act = sec_cmd["action"]
            sec_num = sec_cmd["section"]
            if act == "read":
                txt, _ok = self.read_section(snapshot, sec_num, language=language)
                return txt
            if act == "translate":
                t_lang = sec_cmd.get("target_lang") or language
                txt, _ok = self.translate_section(snapshot, sec_num, target_lang=t_lang, notice_lang=language)
                return txt
            if act == "summarize":
                txt, _ok = self.summarize_section(snapshot, sec_num, language=language, cancelled=cancelled)
                return txt
            if act == "describe_images":
                txt, _ok = self.describe_section_images(snapshot, sec_num, language=language, cancelled=cancelled)
                return txt

        # 1. Image / picture / diagram description request inside the focused window
        if _IMAGE_RE.search(q) and not _COUNT_RE.search(q):
            img_ans = self._handle_image_request(snapshot, q, language, cancelled)
            if img_ans:
                return img_ans

        # 2. Form, clickable buttons, and clickable links reading requests
        if (_READ_RE.search(q) or _DESCRIBE_RE.search(q) or _FACTUAL_Q_RE.search(q) or _parse_index(q) is not None or _parse_slice(q) is not None) and not _COUNT_RE.search(q):
            if _FORM_RE.search(q) or _BUTTONS_Q_RE.search(q) or _LINKS_Q_RE.search(q):
                form_ans = self._handle_form_or_controls_request(snapshot, q, language)
                if form_ans is not None:
                    return form_ans

        # 3. Direct verbatim sentence reading (e.g. "read the second sentence", "תקריא את המשפט השני")
        if _SENTENCE_RE.search(q) and not _COUNT_RE.search(q):
            sent_ans = self._handle_sentence_request(snapshot, q, language)
            if sent_ans is not None:
                return sent_ans

        # 4. Direct verbatim paragraph reading (e.g. "read the second paragraph", "תקריא את הפסקה הראשונה")
        if _PARAGRAPH_RE.search(q) and not _COUNT_RE.search(q):
            para_ans = self._handle_paragraph_request(snapshot, q, language)
            if para_ans is not None:
                return para_ans

        # 5. Direct "read all text" / "read the text" request (only when not targeting a specific area)
        if (
            _READ_RE.search(q)
            and (_ALL_RE.search(q) or _TEXT_BODY_RE.search(q))
            and snapshot.paragraphs
            and not _matched_kinds(q)
            and not _OPEN_MENU_RE.search(q)
            and not _FORM_RE.search(q)
            and not _BUTTONS_Q_RE.search(q)
            and not _LINKS_Q_RE.search(q)
        ):
            return snapshot.full_text

        # 6. Direct selected-item query (e.g. "which folder is selected?", "איזו תיקייה נבחרה?")
        if _SELECTED_Q_RE.search(q) and snapshot.regions:
            sel_ans = self._handle_selected_request(snapshot, q, language)
            if sel_ans is not None:
                return sel_ans

        # 7. Direct named-area drill-down reading (list of emails, list of files, navigation pane,
        #    folders, open submenu, main menu, tabs, reading pane, status bar).
        #    Semantic summarize/explain/compare questions defer to local Qwen3.5-4B when available.
        if (
            snapshot.regions
            and not (_SUMMARIZE_RE.search(q) and snapshot.screenshot and self._vision_model() is not None)
            and (
                _READ_RE.search(q)
                or _DESCRIBE_RE.search(q)
                or _parse_slice(q) is not None
                or _parse_index(q) is not None
                or _OPEN_MENU_RE.search(q)
            )
        ):
            reg_ans = self._handle_region_request(snapshot, q, language)
            if reg_ans is not None:
                return reg_ans

        # 8. Grounded Q&A via local Qwen3.5-4B (strictly scoped to focused window + previous Ctrl+Alt+D overview)
        model = self._vision_model()
        if model is not None and snapshot.screenshot:
            try:
                img = make_image(snapshot.screenshot, "window")
                if img is not None:
                    gpu = getattr(model, "device", "cpu") == "cuda"
                    edge = 1024 if gpu else 768
                    prep = prepare_for_upload(img, max_edge=edge, upscale_below=0)
                    if prep is not None:
                        ctx = self._qa_context(snapshot)
                        prompt = WINDOW_QA_PROMPT.format(context=ctx, question=raw_q)
                        raw = model.describe_raw(prep[0], prep[1], cancelled=cancelled, prompt=prompt, max_tokens=500)
                        ans = _clean_model_text(raw)
                        if ans:
                            return _localize_english(ans, language, self.translate)
            except Exception as e:
                logging.warning(f"Vision window Q&A failed; falling back to UIA lookup: {e!r}")

        # 9. Pure UIA grounded fallback (counts, region lookup, or request clarification)
        return self._uia_fallback_answer(snapshot, q, language)

    def _qa_context(self, snapshot: WindowSnapshot) -> str:
        parts: List[str] = []
        if self._last_overview is not None and self._last_overview[0] == snapshot.hwnd and self._last_overview[1]:
            parts.append(f"Previous high-level overview given to the user (Ctrl+Alt+D):\n{self._last_overview[1]}")
        parts.append(snapshot.summary_context(4500))
        joined = "\n\n".join(parts)
        if snapshot.paragraphs and len(joined) < 7000:
            full = "\n".join(f"[{i}] {p}" for i, p in enumerate(snapshot.paragraphs, 1))
            extra = full[: 7500 - len(joined)]
            joined = f"{joined}\n\nFull text in focused window:\n{extra}"
        return joined

    def _handle_sentence_request(self, snapshot: WindowSnapshot, q: str, language: str) -> Optional[str]:
        sentences = _split_sentences(snapshot.paragraphs)
        if not sentences:
            if snapshot.screenshot and self._vision_model() is not None:
                return None
            return _localize_english("There are no text sentences in the focused window.", language, self.translate)
        if _ALL_RE.search(q):
            return " ".join(sentences)
        sl = _parse_slice(q)
        if sl is not None:
            direction, count = sl
            chosen = sentences[:count] if direction == "first" else sentences[-count:]
            return " ".join(chosen)
        idx = _parse_index(q)
        if idx is None:
            return sentences[0]
        if idx == -1:
            return sentences[-1]
        if 1 <= idx <= len(sentences):
            return sentences[idx - 1]
        msg = f"There are only {len(sentences)} sentences in the focused window."
        return _localize_english(msg, language, self.translate)

    def _handle_paragraph_request(self, snapshot: WindowSnapshot, q: str, language: str) -> Optional[str]:
        if not snapshot.paragraphs:
            if snapshot.screenshot and self._vision_model() is not None:
                return None  # custom editor (e.g. non-UIA canvas): let vision model read the screenshot
            return _localize_english("There are no text paragraphs in the focused window.", language, self.translate)
        if _ALL_RE.search(q):
            return snapshot.full_text
        sl = _parse_slice(q)
        if sl is not None:
            direction, count = sl
            chosen = snapshot.paragraphs[:count] if direction == "first" else snapshot.paragraphs[-count:]
            return "\n\n".join(chosen)
        idx = _parse_index(q)
        if idx is None:
            return snapshot.paragraphs[0] if len(snapshot.paragraphs) == 1 else snapshot.full_text
        if idx == -1:
            return snapshot.paragraphs[-1]
        if 1 <= idx <= len(snapshot.paragraphs):
            return snapshot.paragraphs[idx - 1]
        msg = f"There are only {len(snapshot.paragraphs)} paragraphs in the focused window."
        return _localize_english(msg, language, self.translate)

    def _handle_selected_request(self, snapshot: WindowSnapshot, q: str, language: str) -> Optional[str]:
        reg = self._pick_region(snapshot, q)
        if reg is not None and reg.selected:
            return _localize_english(
                f"{reg.selected} is selected in the {reg.spoken_label(snapshot.app_name)}.",
                language,
                self.translate,
            )
        selected_notes = [
            f"{r.selected} in the {r.spoken_label(snapshot.app_name)}"
            for r in snapshot.regions
            if r.selected
        ]
        if selected_notes:
            return _localize_english("Selected: " + "; ".join(selected_notes) + ".", language, self.translate)
        return None

    def _handle_form_or_controls_request(self, snapshot: WindowSnapshot, q: str, language: str) -> Optional[str]:
        """Read form fields AND clickable buttons (or list/index buttons and links specifically)."""
        wants_form = bool(_FORM_RE.search(q))
        wants_buttons = bool(_BUTTONS_Q_RE.search(q))
        wants_links = bool(_LINKS_Q_RE.search(q))

        fields = snapshot.form_fields()
        buttons = snapshot.clickable_buttons()
        links = snapshot.clickable_links()

        if wants_form:
            parts: List[str] = []
            if fields:
                field_descs = []
                for f in fields[:20]:
                    desc = f"{f.name or f.kind} ({f.kind})"
                    if f.checked is not None:
                        desc += " checked" if f.checked else " unchecked"
                    elif f.value:
                        desc += f", value {f.value}"
                    field_descs.append(desc)
                parts.append(f"Form fields: {', '.join(field_descs)}.")
            if buttons:
                btn_descs = [f"{b.name}" + (" (disabled)" if not b.enabled else "") for b in buttons[:15]]
                parts.append(f"Clickable buttons: {', '.join(btn_descs)}.")
            if links:
                link_descs = [l.name for l in links[:10]]
                parts.append(f"Clickable links: {', '.join(link_descs)}.")
            if parts:
                return _localize_english(" ".join(parts), language, self.translate)
            return None  # let vision model describe visually if UIA exposed no form controls

        if wants_buttons and not wants_links and buttons:
            names = [f"{b.name}" + (" (disabled)" if not b.enabled else "") for b in buttons]
            return self._slice_or_list("Clickable buttons", names, q, language)

        if wants_links and not wants_buttons and links:
            names = [l.name for l in links]
            return self._slice_or_list("Clickable links", names, q, language)

        return None

    def _slice_or_list(self, heading: str, items: List[str], q: str, language: str) -> str:
        sl = _parse_slice(q)
        if sl is not None:
            direction, count = sl
            chosen = items[:count] if direction == "first" else items[-count:]
            return ", ".join(chosen)
        idx = _parse_index(q)
        if idx is not None and not _ALL_RE.search(q):
            if idx == -1:
                return items[-1]
            if 1 <= idx <= len(items):
                return items[idx - 1]
            return _localize_english(f"There are only {len(items)} {heading.lower()} in the focused window.", language, self.translate)
        body = ", ".join(items[:20])
        if language == LANG_HE:
            return _localize_english(f"{heading}:", language, self.translate) + " " + body
        return f"{heading}: {body}."

    def _pick_region(self, snapshot: WindowSnapshot, q: str) -> Optional[WindowRegion]:
        kinds = _matched_kinds(q)
        positions = _matched_positions(q)
        q_low = q.lower()
        wants_main_menu = bool(_MAIN_MENU_RE.search(q))
        wants_open_menu = bool(_OPEN_MENU_RE.search(q))
        has_popup = any(r.kind == "popup_menu" and r.items for r in snapshot.regions)
        best: Optional[Tuple[int, int, WindowRegion]] = None
        for r in snapshot.regions:
            score = 0
            if r.kind in kinds:
                score += 3
            if any(p in r.position for p in positions):
                score += 2
            spoken = r.spoken_label(snapshot.app_name).lower()
            if r.name and r.name.lower() in q_low:
                score += 4
            elif spoken and spoken in q_low:
                score += 4
            # Domain noun affinity between spoken area label (Ctrl+Alt+D) and follow-up request (Ctrl+Alt+L)
            if "email" in spoken and re.search(r"\be-?mails?\b|\bmessages?\b|מייל|אימייל|הודע", q, re.I):
                score += 4
            elif "file" in spoken and re.search(r"\bfiles?\b|קובץ|קבצים", q, re.I):
                score += 4
            elif "folder" in spoken and re.search(r"\bfolders?\b|\bgroups?\b|תיקיי|קבוצ", q, re.I):
                score += 4
            elif "navigation" in spoken and re.search(r"\bnav(?:igation)?\b|\bside\s*bar\b|ניווט", q, re.I):
                score += 4
            elif "reading" in spoken and re.search(r"\breading\b|חלונית\s+קריאה", q, re.I):
                score += 4
            if r.kind == "popup_menu" and ("popup_menu" in kinds or "menu" in kinds or wants_open_menu) and not wants_main_menu:
                # When a dropdown/context/submenu is open (e.g. Notepad File/Edit menu), prefer it
                # over the top menu bar unless the user explicitly asked for the main menu bar.
                score += 6
            elif r.kind == "menu" and wants_main_menu:
                score += 5
            elif r.kind == "menu" and wants_open_menu and not has_popup:
                # User asked specifically for an opened submenu, not the main bar; do not misread main bar.
                score = 0
            if score > 0:
                if r.items:
                    score += 1
                key = (score, len(r.items))
                if best is None or key > (best[0], best[1]):
                    best = (score, len(r.items), r)
        return best[2] if best is not None else None

    def _handle_region_request(self, snapshot: WindowSnapshot, q: str, language: str) -> Optional[str]:
        reg = self._pick_region(snapshot, q)
        if reg is None:
            return None
        area_name = reg.spoken_label(snapshot.app_name)
        if reg.items:
            sl = _parse_slice(q)
            if sl is not None:
                direction, count = sl
                chosen = reg.items[:count] if direction == "first" else reg.items[-count:]
                return ", ".join(chosen)
            idx = _parse_index(q)
            if idx is not None and not _ALL_RE.search(q):
                if idx == -1:
                    return reg.items[-1]
                if 1 <= idx <= len(reg.items):
                    return reg.items[idx - 1]
                msg = f"There are only {len(reg.items)} visible items in the {area_name}."
                return _localize_english(msg, language, self.translate)
            header = f"{area_name}: "
            if reg.selected:
                header += f"{reg.selected} is selected. "
            body = ", ".join(reg.items[:25])
            return _localize_english(header, language, self.translate) + " " + body if language == LANG_HE else header + body
        if reg.kind in ("editor", "document") and snapshot.paragraphs:
            return snapshot.full_text
        return None

    def _pick_image(self, snapshot: WindowSnapshot, q: str) -> Optional[WindowImage]:
        if not snapshot.images:
            return None
        idx = _parse_index(q)
        if idx == -1:
            return snapshot.images[-1]
        if idx is not None and 1 <= idx <= len(snapshot.images):
            return snapshot.images[idx - 1]
        positions = _matched_positions(q)
        if positions:
            for im in snapshot.images:
                if any(p in im.position for p in positions):
                    return im
        q_low = q.lower()
        for im in snapshot.images:
            if im.name and any(w in im.name.lower() for w in q_low.split() if len(w) > 2):
                return im
        return snapshot.images[0]

    def _handle_image_request(self, snapshot: WindowSnapshot, q: str, language: str,
                              cancelled: Callable[[], bool]) -> Optional[str]:
        target = self._pick_image(snapshot, q)
        if target is not None and self._image_describer is not None and self._screen_capture is not None:
            data = self._screen_capture(target.screen_image)
            if data:
                img = make_image(data, "window", target.name)
                if img is not None:
                    res = self._image_describer.describe(img, allow_engine=True, cancelled=cancelled, language=language)
                    if res and res.text:
                        return res.text
        # Fallback if UIA didn't expose the picture (e.g. empty alt) but we have the window screenshot + vision model
        if snapshot.screenshot and self._vision_model() is not None:
            return None  # let step 8 ask Qwen3.5-4B on the focused window screenshot
        return NOTICE_NO_IMAGES[language]

    def _uia_fallback_answer(self, snapshot: WindowSnapshot, q: str, language: str) -> str:
        if _COUNT_RE.search(q):
            if _PARAGRAPH_RE.search(q):
                return _localize_english(
                    f"There are {len(snapshot.paragraphs)} paragraphs in the focused window.", language, self.translate
                )
            if _SENTENCE_RE.search(q):
                return _localize_english(
                    f"There are {len(_split_sentences(snapshot.paragraphs))} sentences in the focused window.",
                    language,
                    self.translate,
                )
            if _IMAGE_RE.search(q):
                return _localize_english(
                    f"There are {len(snapshot.images)} visible images in the focused window.", language, self.translate
                )
            if _BUTTONS_Q_RE.search(q):
                return _localize_english(
                    f"There are {len(snapshot.clickable_buttons())} clickable buttons in the focused window.",
                    language,
                    self.translate,
                )
            if _LINKS_Q_RE.search(q):
                return _localize_english(
                    f"There are {len(snapshot.clickable_links())} clickable links in the focused window.",
                    language,
                    self.translate,
                )
            reg = self._pick_region(snapshot, q)
            if reg is not None and reg.items:
                return _localize_english(
                    f"There are {len(reg.items)} items in the {reg.spoken_label(snapshot.app_name)}.",
                    language,
                    self.translate,
                )
        reg_ans = self._handle_region_request(snapshot, q, language)
        if reg_ans is not None:
            return reg_ans
        if _OPEN_MENU_RE.search(q) and not any(r.kind == "popup_menu" and r.items for r in snapshot.regions):
            return NOTICE_NO_OPEN_SUBMENU[language]
        if _FACTUAL_Q_RE.search(q):
            return NOTICE_NOT_IN_WINDOW[language]
        return NOTICE_CLARIFY_REQUEST[language]
