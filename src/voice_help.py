"""Offline bilingual (English & Hebrew) voice help catalog for Ctrl+Alt+L.

Powers:
- "help please" / "עזרה בבקשה": reads all supported voice commands cleanly.
- "help with <topic>" / "עזרה עם <נושא>" / "עזרה ב<נושא>": focuses on the requested topic
  (including "help with write", "help with delete", "help with scroll", "help with shortcuts",
  "help with keyboard shortcuts", etc.), using fast keyword matching first and optional local
  LLM grounding over this catalog for free-form phrasing.
"""

import logging
import re
from typing import Callable, Dict, List, Optional, Tuple

from src.image_language import LANG_EN, LANG_HE, norm_lang

# Ordered structured help sections (key, keywords, en_text, he_text)
HELP_SECTIONS: Tuple[dict, ...] = (
    {
        "key": "listening",
        "keywords": (
            "listen", "listening", "start", "stop", "activate", "pause", "resume", "help",
            "האזנה", "להקשיב", "הקשבה", "התחל", "עצור", "עזרה", "השהיה",
        ),
        "en": (
            "Listening and control: Press Control Alt L to start or stop listening. "
            "Say stop listening to exit, or stay silent for 30 seconds. "
            "Say stop to stop the current speech while staying in listening mode. "
            "Press Control Alt Enter while the tool is talking to pause, press it again to resume from the exact spot, "
            "or speak a new command or question while paused. "
            "Say help please for all voice commands, or help with a topic such as help with write, help with delete, "
            "help with scroll, or help with shortcuts."
        ),
        "he": (
            "האזנה ושליטה: לחץ קונטרול אלט אל כדי להתחיל או להפסיק האזנה. "
            "אמור הפסק להקשיב כדי לצאת, או המתן 30 שניות בשקט. "
            "אמור עצור כדי להפסיק את ההקראה הנוכחית ולהמשיך להקשיב. "
            "לחץ קונטרול אלט אנטר בזמן שהכלי מדבר כדי להשהות, לחץ שוב כדי להמשיך מאותה נקודה, "
            "או שאל שאלה ואמור פקודה קולית בזמן ההשהיה. "
            "אמור עזרה בבקשה לכל הפקודות הקוליות, או עזרה עם נושא כמו עזרה עם כתיבה, עזרה עם מחיקה, עזרה עם גלילה, או עזרה עם קיצורי מקשים."
        ),
    },
    {
        "key": "write",
        "keywords": (
            "write", "writing", "dictate", "dictation", "type", "typing", "text box", "literal", "space", "spacing",
            "כתיבה", "כתוב", "לכתוב", "הכתבה", "תכתוב", "להכתיב", "רווח",
        ),
        "en": (
            "Writing and dictation: Place the caret in any editable box or editor and say write or start to write. "
            "The tool writes what you say in your current keyboard language, automatically adding a space after a letter "
            "and starting directly at the beginning of a line or after a space. "
            "Say write in Hebrew or write in English to switch dictation language without typing the command. "
            "While in writing mode, say write followed by any command, such as write new line or write delete, "
            "to type that phrase literally instead of running the command. "
            "If a word is unclear, the tool suggests Option 1 to write it anyway plus two close options. "
            "Say stop write or stop writing to stop typing while staying in listening mode."
        ),
        "he": (
            "כתיבה והכתבה: מקם את הסמן בכל תיבת עריכה או עורך ואמור כתוב או התחל לכתוב. "
            "הכלי כותב את מה שאתה אומר בשפת המקלדת הנוכחית, מוסיף רווח אוטומטית אחרי אות ומתחיל ישירות בתחילת שורה או אחרי רווח. "
            "אמור תכתוב בעברית או תכתוב באנגלית כדי להחליף שפת כתיבה בלי לכתוב את הפקודה. "
            "בזמן מצב כתיבה, אמור כתוב ואחריו פקודה, למשל כתוב שורה חדשה או כתוב מחק, כדי לכתוב את המילים עצמן במקום לבצע את הפקודה. "
            "אם מילה לא ברורה, הכלי מציע אפשרות 1 לכתוב אותה בכל זאת ועוד שתי אפשרויות קרובות. "
            "אמור הפסק לכתוב כדי להפסיק לכתוב ולהמשיך להאזין לפקודות."
        ),
    },
    {
        "key": "newline",
        "keywords": (
            "new line", "next line", "newline", "enter", "line break", "line",
            "שורה חדשה", "שורה הבאה", "שורה", "ירידת שורה", "רד שורה",
        ),
        "en": (
            "New line: Say new line or next line to move the caret to a new line. "
            "In chat boxes like Claude, it safely inserts a line break without sending the message. "
            "To literally type the words new line while writing, say write new line."
        ),
        "he": (
            "שורה חדשה: אמור שורה חדשה, שורה הבאה, או רד שורה כדי להעביר את הסמן לשורה חדשה. "
            "בתיבות צ'אט כמו קלוד, הפקודה יורדת שורה בלי לשלוח את ההודעה. "
            "כדי לכתוב ממש את המילים שורה חדשה בזמן כתיבה, אמור כתוב שורה חדשה."
        ),
    },
    {
        "key": "delete",
        "keywords": (
            "delete", "erase", "remove", "backspace", "undo", "word", "sign",
            "מחיקה", "מחק", "תמחק", "למחוק", "הסר", "ביטול",
        ),
        "en": (
            "Delete: Say delete or delete last word to erase the last word or punctuation sign before the caret. "
            "To literally type the word delete while writing, say write delete."
        ),
        "he": (
            "מחיקה: אמור מחק, תמחק, או מחק מילה כדי למחוק את המילה האחרונה או הסימן האחרון לפני הסמן. "
            "כדי לכתוב ממש את המילה מחק בזמן כתיבה, אמור כתוב מחק."
        ),
    },
    {
        "key": "translate",
        "keywords": (
            "translate", "translation", "hebrew", "english", "language", "replace",
            "תרגום", "תרגם", "תתרגם", "לתרגם", "עברית", "אנגלית", "שפה",
        ),
        "en": (
            "Translation: Select text and say translate to translate it into your current keyboard language, "
            "or say translate to Hebrew or translate to English to choose the language explicitly. "
            "Inside an editable box, after reading the translation aloud, the tool asks Replace the text with the translated text "
            "and listens for 2 seconds: say yes or press Y to replace. "
            "You can also say translate section N, translate to Hebrew section N, or translate to English section N. "
            "The keyboard shortcut is Control Alt T."
        ),
        "he": (
            "תרגום: סמן טקסט ואמור תרגם כדי לתרגם לשפת המקלדת הנוכחית, "
            "או אמור תרגם לעברית או תרגם לאנגלית כדי לבחור שפה במפורש. "
            "בתוך תיבת עריכה, אחרי הקראת התרגום הכלי שואל להחליף את הטקסט בתרגום ומאזין לשתי שניות: אמור כן או לחץ כ להחלפה. "
            "ניתן גם לומר תרגם סעיף N, תרגם לעברית סעיף N, או תרגם לאנגלית סעיף N. "
            "קיצור המקשים הוא קונטרול אלט טי."
        ),
    },
    {
        "key": "editing",
        "keywords": (
            "spell", "spelling", "correct", "errors", "typo", "improve", "wording", "rephrase", "rewrite", "edit",
            "שגיאות", "כתיב", "איות", "תיקון", "שפר", "ניסוח", "עריכה",
        ),
        "en": (
            "Selected text editing: With text selected in an editable box, say spelling correction or correct spelling errors "
            "to fix typos in the text's own language, or say improve wording or improve text to improve phrasing. "
            "The tool always reads the result aloud and asks for your confirmation before replacing the selected text."
        ),
        "he": (
            "עריכת טקסט מסומן: כאשר טקסט מסומן בתוך תיבת עריכה, אמור תיקון שגיאות כתיב או תקן שגיאות כתיב לתיקון שגיאות בשפת הטקסט, "
            "או אמור שפר ניסוח או שפר את הטקסט לשיפור הניסוח. "
            "הכלי תמיד מקריא את התוצאה ומבקש אישור לפני החלפת הטקסט המסומן."
        ),
    },
    {
        "key": "read",
        "keywords": (
            "read", "reading", "playback", "forward", "backward", "back", "faster", "fast", "slower", "slow", "speed", "continue", "resume",
            "קריאה", "הקראה", "קרא", "תקריא", "קדימה", "אחורה", "מהר", "לאט", "מהירות", "המשך",
        ),
        "en": (
            "Reading and playback: Select text and say read, or press Control Alt R. "
            "While reading, you can interrupt by voice and say forward or backward, repeating them like back back back to jump multiple words. "
            "Say faster, fast fast, slower, or slow slow to change reading speed, or say continue to resume paused reading. "
            "Keyboard shortcuts: Control Alt R reads or stops, Control Alt Enter pauses or resumes, "
            "Control Alt Up and Down change speed, and Control Alt Left and Right step word by word."
        ),
        "he": (
            "הקראה ושליטה בקריאה: סמן טקסט ואמור קרא או לחץ קונטרול אלט אר. "
            "בזמן הקראה ניתן לקטוע בקול ולומר קדימה או אחורה, ואף לחזור עליהן כמו אחורה אחורה כדי לדלג מספר מילים. "
            "אמור מהר יותר, לאט יותר, או המשך כדי לשנות מהירות או להמשיך מהמקום שנעצר. "
            "קיצורי מקשים: קונטרול אלט אר מקריא או עוצר, קונטרול אלט אנטר משהה או ממשיך, "
            "קונטרול אלט למעלה ולמטה משנים מהירות, וקונטרול אלט שמאלה וימינה מדלגים מילה."
        ),
    },
    {
        "key": "sections",
        "keywords": (
            "section", "sections", "window", "describe", "summarize", "summary", "image", "images", "photo", "diagram", "focus",
            "סעיף", "סעיפים", "חלון", "תאר", "תיאור", "סכם", "סיכום", "תמונה", "תמונות", "תרשים", "התמקד",
        ),
        "en": (
            "Window overview and numbered sections: Press Control Alt D or say describe the focused window to hear numbered sections starting at Section 1. "
            "Then say read section N, translate section N, summarize section N, describe the images or diagrams in section N, "
            "focus section N, or go to the first editable area in section N."
        ),
        "he": (
            "תיאור חלון וסעיפים ממוספרים: לחץ קונטרול אלט די או אמור תאר את החלון שבפוקוס כדי לשמוע סעיפים ממוספרים החל מסעיף 1. "
            "לאחר מכן אמור קרא סעיף N, תרגם סעיף N, סכם סעיף N, תאר את התמונות או התרשימים בסעיף N, "
            "התמקד בסעיף N, או עבור לשדה העריכה הראשון בסעיף N."
        ),
    },
    {
        "key": "forms",
        "keywords": (
            "form", "forms", "field", "fields", "next to edit", "previous to edit", "editable", "input",
            "טופס", "טפסים", "שדה", "שדות", "הבא לערוך", "הקודם לערוך",
        ),
        "en": (
            "Form navigation: Say next to edit or previous to edit to move the caret to the next or previous editable field "
            "and hear its purpose and current value. You can also say go to the first editable area in section N."
        ),
        "he": (
            "ניווט בטפסים: אמור הבא לערוך או הקודם לערוך כדי להעביר את הסמן לשדה העריכה הבא או הקודם ולשמוע את ייעודו. "
            "ניתן גם לומר עבור לשדה העריכה הראשון בסעיף N."
        ),
    },
    {
        "key": "scroll",
        "keywords": (
            "scroll", "scrolling", "up", "down", "top", "bottom", "frame", "page",
            "גלילה", "גלול", "למעלה", "למטה", "שמאלה", "ימינה", "ראש העמוד", "תחתית העמוד",
        ),
        "en": (
            "Scrolling: Say scroll down, scroll up, scroll left, or scroll right, optionally adding a little or a lot. "
            "Say scroll to top or scroll to bottom to jump to the top or bottom. "
            "Works in any window and automatically scrolls inner scrollable frames or your focused section."
        ),
        "he": (
            "גלילה: אמור גלול למטה, גלול למעלה, גלול שמאלה, או גלול ימינה, ואפשר להוסיף קצת או הרבה. "
            "אמור לראש העמוד או לתחתית העמוד כדי לקפוץ להתחלה או לסוף. "
            "עובד בכל חלון וגולל אוטומטית מסגרת נגללת פנימית או את הסעיף שבפוקוס."
        ),
    },
    {
        "key": "browser",
        "keywords": (
            "browser", "link", "links", "click", "select", "selection", "paragraph", "history", "back", "forward",
            "דפדפן", "קישור", "קישורים", "לחץ", "בחר", "בחירה", "פסקה", "היסטוריה",
        ),
        "en": (
            "Browser voice controls and links: Say back or forward when not reading to go back or forward in browser history, "
            "or use Control Alt Left and Right when nothing is selected. "
            "Say select the text in the main window, select the first paragraph, select all, or clear selection to highlight page text. "
            "Press Control Alt N to walk clickable browser links and press Y or say yes to click a link."
        ),
        "he": (
            "שליטה בדפדפן וקישורים: אמור אחורה או קדימה כשלא מתבצעת הקראה כדי לנווט בהיסטוריית הדפדפן, "
            "או השתמש בקונטרול אלט שמאלה וימינה כשאין טקסט מסומן. "
            "אמור בחר את הטקסט בחלון הראשי, סמן את הפסקה הראשונה, בחר הכל, או בטל בחירה לסימון טקסט בדף. "
            "לחץ קונטרול אלט אן למעבר על קישורים בדפדפן ולחץ כ או אמור כן להקלקה."
        ),
    },
    {
        "key": "shortcuts",
        "keywords": (
            "shortcut", "shortcuts", "keyboard", "hotkey", "hotkeys", "key", "keys", "passthrough",
            "קיצור", "קיצורים", "קיצורי מקשים", "מקשים", "מקש", "מקלדת",
        ),
        "en": (
            "Keyboard shortcuts: "
            "Control Alt R reads selected text, an unselectable UI element or box under the pointer, or a picture under the pointer, and stops speech if already reading. "
            "Control Alt T translates and reads into your keyboard language, and asks to replace if in an editable box. "
            "Control Alt D describes the focused window in numbered sections. "
            "Control Alt L starts or stops continuous voice listening. "
            "Control Alt N walks clickable links in a focused browser, with Y or yes to click. "
            "Control Alt Enter pauses or resumes speech. "
            "Control Alt Up and Down increase or decrease speech speed. "
            "Control Alt Left and Right jump backward or forward by one word while reading, jump links during Control Alt N, "
            "or navigate browser Back and Forward when nothing is selected. "
            "Control Alt Backslash toggles passthrough mode so shortcuts go directly to the focused app."
        ),
        "he": (
            "קיצורי מקשים: "
            "קונטרול אלט אר מקריא טקסט מסומן, רכיב או תיבה שלא ניתן לסמן מתחת לעכבר, או תמונה, ועוצר הקראה פעילה. "
            "קונטרול אלט טי מתרגם ומקריא לשפת המקלדת, ושואל האם להחליף בשדה עריכה. "
            "קונטרול אלט די מתאר את החלון הפעיל בסעיפים ממוספרים. "
            "קונטרול אלט אל מפעיל או עוצר האזנה קולית רציפה. "
            "קונטרול אלט אן עובר על קישורים לחיצים בדפדפן, עם כ או כן להקלקה. "
            "קונטרול אלט אנטר משהה או ממשיך הקראה. "
            "קונטרול אלט למעלה ולמטה מגבירים או מאטים את מהירות הדיבור. "
            "קונטרול אלט שמאלה וימינה מדלגים מילה אחורה או קדימה בזמן הקראה, עוברים בין קישורים ב-קונטרול אלט אן, "
            "או חוזרים ומתקדמים בהיסטוריית הדפדפן כשאין טקסט מסומן. "
            "קונטרול אלט לוכסן הפוך מפעיל או מכבה מצב העברת קיצורים לתוכנה הפעילה."
        ),
    },
)


def build_full_voice_help(language: str = LANG_EN) -> str:
    """Build a complete, clear spoken guide of all voice commands for 'help please' / 'עזרה בבקשה'."""
    lang = norm_lang(language)
    intro = (
        "מדריך הפקודות הקוליות. ניתן ללחוץ קונטרול אלט אנטר בכל רגע כדי להשהות, ללחוץ שוב להמשך, או לומר עזרה עם נושא מסוים כמו עזרה עם כתיבה או עזרה עם קיצורי מקשים. "
        if lang == LANG_HE
        else "Voice commands help. Press Control Alt Enter anytime to pause, press it again to continue, or say help with a topic such as help with write, help with delete, help with scroll, or help with shortcuts. "
    )
    # Include all voice-command sections (shortcuts can be asked via "help with shortcuts" or at the end)
    body = " ".join(sec[lang] for sec in HELP_SECTIONS if sec["key"] != "shortcuts")
    return intro + body


def _match_help_sections(topic: str) -> List[dict]:
    """Score and return matching HELP_SECTIONS for a requested help topic."""
    cleaned = re.sub(r"[\u0591-\u05c7.,!?;:\"'״׳\-]+", " ", (topic or "").lower())
    cleaned = " ".join(cleaned.split()).strip()
    if not cleaned:
        return []
    tokens = set(cleaned.split())
    scored: List[Tuple[int, dict]] = []
    for sec in HELP_SECTIONS:
        score = 0
        for kw in sec["keywords"]:
            kw_low = kw.lower()
            if " " in kw_low:
                if kw_low in cleaned:
                    score += 4
            elif kw_low in tokens:
                score += 3
            elif len(kw_low) >= 3 and any(kw_low in tok or tok in kw_low for tok in tokens if len(tok) >= 3):
                score += 1
        if score > 0:
            scored.append((score, sec))
    if not scored:
        return []
    scored.sort(key=lambda pair: pair[0], reverse=True)
    top_score = scored[0][0]
    # Return top match (and any close secondary match, max 2 sections so speech stays focused & concise)
    chosen = [sec for sc, sec in scored if sc >= max(2, top_score - 1)][:2]
    return chosen or [scored[0][1]]


def answer_help_with(
    topic: str,
    language: str = LANG_EN,
    local_model_getter: Optional[Callable[[], object]] = None,
    cancelled: Callable[[], bool] = lambda: False,
) -> str:
    """Answer a focused 'help with <topic>' / 'עזרה עם <נושא>' request by reading all voice
    commands or keyboard shortcuts relevant to ``topic``."""
    lang = norm_lang(language)
    t = (topic or "").strip()
    if not t:
        return build_full_voice_help(lang)

    matched = _match_help_sections(t)
    if matched:
        return " ".join(sec[lang] for sec in matched)

    # Free-form fallback: use local LLM grounded strictly on HELP_SECTIONS so it never invents commands.
    if callable(local_model_getter):
        try:
            model = local_model_getter()
            chat_fn = getattr(model, "chat_text", None) if model is not None else None
            if callable(chat_fn) and not cancelled():
                from src.diagram_model import final_answer

                catalog = "\n".join(f"- {s['key']}: {s[lang]}" for s in HELP_SECTIONS)
                lang_name = "Hebrew" if lang == LANG_HE else "English"
                prompt = (
                    f"You are the offline help assistant for Text To Speech To Text (Read Aloud & Speech-to-Text utility).\n"
                    f"Using ONLY the reference catalog below, answer the user's request for help about: {t!r}.\n"
                    f"Reply concisely in {lang_name}, plain spoken sentences (no markdown or bullets), listing only the relevant voice commands or keyboard shortcuts from the catalog.\n\n"
                    f"CATALOG:\n{catalog}\n\n"
                    f"Answer:"
                )
                raw = final_answer(chat_fn(prompt, cancelled=cancelled, max_tokens=220))
                if raw and raw.strip():
                    return raw.strip()
        except Exception as e:
            logging.debug(f"Focused voice help LLM fallback failed: {e!r}")

    if lang == LANG_HE:
        return (
            f"לא מצאתי נושא עזרה ספציפי עבור {t}. "
            "אפשר לבקש עזרה עם כתיבה, שורה חדשה, מחיקה, תרגום, עריכה, הקראה, סעיפים, טפסים, גלילה, דפדפן, או קיצורי מקשים."
        )
    return (
        f"I did not find a specific help topic for {t}. "
        "You can ask for help with write, new line, delete, translate, editing, reading, sections, forms, scroll, browser, or keyboard shortcuts."
    )
