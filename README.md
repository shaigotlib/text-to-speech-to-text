# Text To Speech To Text

A lightweight, **100% offline** Windows background utility combining **Read Aloud (Text-to-Speech)** and **Voice Control & Dictation (Speech-to-Text)** in English and Hebrew — designed for effortless hands-free reading, navigation, form filling, and writing across all your desktop and web applications.

- **Text-to-Speech (Read Aloud & Screen Understanding):** Press **`Ctrl + Alt + R`** to read aloud selected text (and inline images) in any app, **`Ctrl + Alt + T`** to translate between Hebrew and English and hear the translation, or **`Ctrl + Alt + D`** to hear a numbered high-level overview (`Section 1`, `Section 2`, …) of the focused window. With nothing selected, hovering over an **unselectable UI element** (buttons, dropdowns, tabs, menu items, dialog labels, `user-select: none` controls), a **multi-line preview box** (such as Antigravity's *Implementation Plan* card), or a **picture / diagram** reads or describes it directly in English or Hebrew.
- **Speech-to-Text (Voice Control, Dictation & Hands-Free Editing):** Press **`Ctrl + Alt + L`** for continuous offline English & Hebrew voice control powered by Whisper — dictate text directly into editors, forms, chat prompt boxes, and terminals (with smart spacing, `new line`, `delete`, literal `write <command>`, and 3-option confirmation for unclear words), edit selected text verbally (`translate`, `spelling correction`, `improve wording` with safe confirmation), jump across form fields (`next to edit`), scroll windows and inner frames, read/translate/summarize numbered window sections, control playback by voice, ask for interactive spoken help (`help please` / `help with <topic>`), or press **`Ctrl + Alt + N`** to walk and click browser links.

Everything runs **100% locally on your computer**: the running app makes **no network calls**, and all keyboard shortcuts are customizable in **`spech-to-text.cng`**.

---

## Documentation Map

| Guide | What it covers |
| :--- | :--- |
| **This README** | Feature overview, quick install, full usage guide, privacy, settings, limitations, troubleshooting, and licenses |
| **[INSTALLATION_GUIDE.md](INSTALLATION_GUIDE.md)** | Detailed installation reference: requirements, all 7 optional components, upgrade/repair, unattended installs, verification, and clean uninstall |
| **[wher-and-how-to-get-it-eng.md](wher-and-how-to-get-it-eng.md)** | Concise 1-page English quick-start & shortcut cheat sheet |
| **[wher-and-how-to-get-it-heb.md](wher-and-how-to-get-it-heb.md)** | מדריך התחלה מהירה בעברית (Concise 1-page Hebrew quick-start & shortcut cheat sheet) |

---

## 🛠️ Quick Installation

### ⚡ Super Fast (Single PowerShell Command)

Copy and paste this into **PowerShell** (no Git or Python needed beforehand; works on a brand-new Windows 10/11 PC even under the default `Restricted` script policy):

```powershell
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12; $d = "$env:TEMP\ReadAloudTTS-setup"; Invoke-WebRequest https://github.com/shaigotlib/text-to-speech-to-text/archive/refs/heads/master.zip -OutFile "$d.zip" -UseBasicParsing; Expand-Archive "$d.zip" $d -Force; & "$d\text-to-speech-to-text-master\install.bat"
```

### Other Install Options

- **Download ZIP & Double-Click:** Download [master.zip](https://github.com/shaigotlib/text-to-speech-to-text/archive/refs/heads/master.zip), extract it, and double-click **`install.bat`** (if Windows SmartScreen prompts, choose **More info → Run anyway**).
- **From a Git Clone / PowerShell:** Run `.\install.ps1` (or `powershell -ExecutionPolicy Bypass -File .\install.ps1`).

The installer checks Python 3.10+ (offering a per-user install of Python 3.12.10 if missing, with no administrator rights needed), verifies `pywin32` and Windows SAPI5 voices, offers each optional offline component with its size and license, deploys the app to `%LOCALAPPDATA%\ReadAloudTTS`, creates a single Startup-folder shortcut (`shell:startup`), and launches the utility silently in the background.

For the full component table, unattended flags (`-NonInteractive`, `-Components`, `-Repair`, `-UpdateDependencies`), disk-space/resume details, and uninstall verification, see **[INSTALLATION_GUIDE.md](INSTALLATION_GUIDE.md)**.

---

## 🎧 Shortcuts & How to Use

| Shortcut | Action |
| :--- | :--- |
| **`Ctrl + Alt + R`** | **Read aloud** selected text (and inline images) / **Stop** ongoing speech. With nothing selected: describes the picture under the mouse pointer, reads an **unselectable UI element** under the pointer as selected text, reads a `Win + Shift + S` screenshot from the last minute, or re-reads the previous text. |
| **`Ctrl + Alt + T`** | **Translate and read** selected text (or an unselectable UI element / picture under the pointer) into your **current keyboard language**. If the selected text is inside an **editable field/editor**, reads the translation aloud and then asks *"Replace the text with the translated text?"* / *"להחליף את הטקסט בתרגום?"* and listens for **2 seconds** (confirm with **"yes"** / **"כן"** or **`y` / `Y` / `כ`**). Pressing again while speaking or preparing **stops** it. |
| **`Ctrl + Alt + D`** | **Describe focused window** at a high level in your **current keyboard language** using **numbered sections** starting with **`Section 1`** (*"סעיף 1"* in Hebrew) — covering menus, open submenus, toolbars, tabs, navigation/folder trees, email/file lists, main articles/editors, form fields, clickable buttons/links, and visible images — and remembers each section number so you can act on any section directly in `Ctrl + Alt + L`. Press again while speaking to stop. |
| **`Ctrl + Alt + L`** | **Continuous offline voice control, reading, navigation & dictation** (says *"Listening."* / *"מקשיב."* on start). Supports **numbered section commands** (*read/translate/translate to Hebrew or English/summarize/focus/describe images in/edit in section N*), **playback controls** while reading (*forward/backward* xN, *faster/slower*, *continue*, *describe the focused window*), **context-aware scrolling** (*scroll up/down/left/right* in any app or inner scrollable frame), **form navigation** (*next to edit* / *הבא לערוך*), **dictation & editing** (*write* / *כתוב* with smart pre-caret spacing, *write in Hebrew/English*, *new line* / *שורה חדשה*, *delete* / *מחק*, literal *write &lt;command&gt;* / *כתוב &lt;פקודה&gt;*, *stop write* / *הפסק לכתוב*, low-confidence 3-option word chooser), **selected-text commands** (*read*, *translate* with 2 s confirm, *spelling correction*, *improve wording*), **interactive voice help** (*help please* / *עזרה בבקשה*, *help with &lt;topic&gt;* / *עזרה עם &lt;נושא&gt;* including *help with shortcuts*), and **browser voice controls** (*back/forward*, *select text*). Press `Ctrl + Alt + Enter` anytime while talking to pause (press again to resume, or speak a command/question while paused). Press `Ctrl + Alt + L` again or stay silent 30 s to stop (*"Stop listening."* / *"מפסיק להקשיב."*). |
| **`Ctrl + Alt + N`** | **Walk & click browser links** in the focused web browser window (requires `voice-commands`). If text is selected, walks **only the clickable URI links inside the selected text**; if pointing at a link with nothing selected, suggests **that pointed link**; otherwise walks all visible URI links in the page. Reads each link followed by *"Do you want me to click it?"* (Hebrew keyboard: *"אתה רוצה שאקליק על הקישור?"*) and listens for **1 second** — press **`y` / `Y` / `כ`** (recommended, instant) or say **"yes"** (Hebrew keyboard: **"כן"**) to stop reading and click that link; use **`Ctrl + Alt + Left` / `Right`** to re-read the previous link or jump to the next link. Press `Ctrl + Alt + N` again anytime to stop. |
| **`Ctrl + Alt + Enter`** | **Pause / Resume** speech right where it left off. |
| **`Ctrl + Alt + Up` / `Down`** | **Increase / Decrease** speech speed (`+1` / `-1`, range `-10` to `+10`). |
| **`Ctrl + Alt + Right` / `Left`** | **While reading:** skip forward / move back one word (rapid clicks accumulate, works in Hebrew, English, and translated speech). **During `Ctrl + Alt + N`:** jump to the next / previous link. **In a focused browser with nothing selected (not reading):** click browser **Go Forward** (`Right`) / **Go Back** (`Left`). Automatically released in IDEs and other apps when not reading. |
| **`Ctrl + Alt + \`** | **Toggle Passthrough Mode** — releases all tool shortcuts to the focused application (descending tone = passthrough ON; ascending tone = passthrough OFF). |

### Reading Selected Text (`Ctrl + Alt + R`)

1. **Highlight text** in any Windows application (browsers, Outlook, Word, Excel, PowerPoint, Teams, Slack, Notepad/Notepad++, VS Code, JetBrains IDEs, Claude desktop, Windows Terminal / PowerShell / CMD).
2. **Press `Ctrl + Alt + R`** to start reading immediately; press it again at any time to stop.
3. **Bilingual & fluent speech:** Pure English uses the native Windows SAPI5 voice directly. Hebrew and mixed Hebrew/English text is split into natural sentence/clause chunks and language runs so English terms and shortcuts (such as `Ctrl + Alt + R`) use the English voice while Hebrew uses the local neural **Piper "shaul"** voice + **renikud** pronunciation model (or Windows **Asaf** if `hebrew-voice` is not installed).
4. **Word navigation without app interference:** `Ctrl + Alt + Left/Right` are hooked only while reading (and automatically clear the cached text and release navigation keys 1 second after speech finishes so the tool is ready for new instructions, or anytime via **Release Navigation Keys** in the tray menu).
5. **Terminal & clipboard safety:** In Windows Terminal, PowerShell, and classic consoles, highlighted text is read directly via Windows UI Automation `TextPattern` (no keystrokes, no clipboard churn), with safe `Ctrl + Insert` and `Ctrl + Shift + C` fallbacks, plus automatic recognition of fresh OSC 52 copy-on-select clipboard text from fullscreen TUI apps such as **Claude Code** — bare `Ctrl + C` is **never** sent to terminals or terminal-hosting IDEs so running programs are never interrupted. Hebrew visual-order reversal from Windows consoles is corrected automatically, and your existing clipboard (text, images, HTML, RTF, files) is backed up and restored after every capture.
6. **Sleep & wake resilience:** Hotkeys listen for Windows power (`WM_POWERBROADCAST`) and session lock/unlock (`WM_WTSSESSION_CHANGE`) events and automatically re-register after sleep, lid close, or screen unlock.

### Reading Unselectable UI Elements & Preview Boxes Under the Pointer

Many modern desktop and web apps display text inside controls or preview cards that cannot be highlighted with the mouse — buttons, dropdown headers (for example `"4 files changed +253 -24"`), tabs, menu items, tree/list rows, dialog labels, CSS `user-select: none` badges, and **multi-line preview/plan boxes** (such as Antigravity's **"Implementation Plan"** box).

- Simply **hover the mouse pointer** over the unselectable control or anywhere inside the preview box (with no text selected) and press **`Ctrl + Alt + R`** to read its full content aloud, or **`Ctrl + Alt + T`** to translate and read it.
- Multi-line preview boxes read headings, summary paragraphs, and bullet list items cleanly in order (skipping standalone action buttons like *Open* / *Proceed* and stopping before outer scrollable feeds).
- The text is treated identically to a normal text selection (enabling word navigation, Hebrew/English voice selection, and translation).
- Selectable areas (normal paragraphs showing the I-beam cursor, text inputs, editors, toolbars, and empty window space) are intentionally ignored so existing no-selection behavior is preserved.

### Focused-Window Numbered Sections, Voice Control & Dictation (`Ctrl + Alt + D`, `Ctrl + Alt + L`)

Designed to make reading, navigating forms, and writing intuitive and fully hands-free for blind and low-vision users (100% offline via Whisper `large-v3-turbo` int8 + Windows UI Automation + optional local `Qwen3.5-4B`):

- **Numbered high-level window overview (`Ctrl + Alt + D` or say *"describe the focused window"* / *"תאר את החלון שבפוקוס"*):**
  - Always begins with **`Section 1:`** (Hebrew: **`סעיף 1:`**) and assigns a clear number to every major section of the focused window (menus, open submenus, toolbars, tabs, left navigation/folder trees, email/file lists, main articles/editors, forms with field names and clickable buttons/links, and visible images).
  - Remembers the exact mapping of each section number (`Section 1`, `Section 2`, …) to its UI area, text, editable fields, and images for follow-up `Ctrl + Alt + L` commands.
- **Numbered section commands during `Ctrl + Alt + L` (English & Hebrew: `section` / `part` / `area` / `סעיף` / `חלק` / `אזור`):**
  - **`Read section N`** (*"קרא סעיף N"* / *"תקריא חלק N"*): Reads the exact text/items of Section `N` just like selected text (full word navigation, pause/resume, and speed controls).
  - **`Translate section N`** (*"תרגם סעיף N"*): Translates Section `N` into your **current keyboard language** and reads it aloud.
  - **`Translate to Hebrew section N`** (*"תרגם לעברית סעיף N"*): Translates Section `N` into **Hebrew** regardless of keyboard layout.
  - **`Translate to English section N`** (*"תרגם לאנגלית סעיף N"*): Translates Section `N` into **English** regardless of keyboard layout.
  - **`Summarize section N`** (*"סכם סעיף N"*): Gives a richer, more detailed spoken summary of Section `N` than the high-level `Ctrl + Alt + D` overview.
  - **`Describe the images / photos / diagrams in section N`** (*"תאר את התמונות / הצילומים / התרשימים בסעיף N"*): Describes every image, photo, or diagram inside Section `N` in order.
  - **`Focus section N`** (*"התמקד בסעיף N"* / *"עבור לסעיף N"*): Moves focus into Section `N` and makes it the active context for scrolling and follow-up commands.
  - **`Go to the first editable area in section N`** (*"עבור לשדה העריכה הראשון בסעיף N"*): Moves the caret into the first (or Nth) editable box inside Section `N` and reads its purpose aloud.
  - **Best-guess confirmation:** If a command is unclear or incomplete (e.g., *"read 2"*), the utility proposes its best guess and asks for explicit confirmation (**"yes"** / **"כן"**) before executing anything.
- **Verbal playback & reading controls during `Ctrl + Alt + L`:**
  - **`"Describe the focused window"` / `"תאר את החלון שבפוקוס"`**: Runs the numbered `Ctrl + Alt + D` description while staying in listening mode.
  - **`"Forward"` / `"קדימה"`** while actively reading/paused: Skips 1 word forward — repeating it in sequence (e.g., *"forward forward forward"* or *"קדימה קדימה"* or *"forward 3"*) jumps that many words in one shot.
  - **`"Backward"` / `"Back"` / `"אחורה"`** while actively reading/paused: Moves 1 word backward — repeating it in sequence (e.g., *"back back back"*) jumps that many words backward in one shot.
  - **`"Faster"` / `"Fast"` / `"מהר יותר"`** and **`"Slower"` / `"Slow"` / `"לאט יותר"`**: Increases or decreases speech speed immediately (repeating e.g. *"fast fast fast"* steps multiple levels at once) and resumes reading from your current position.
  - **`"Continue"` / `"Resume"` / `"המשך"`**: Resumes paused reading right where you interrupted it (if a voice barge-in wasn't understood, the tool clearly tells you and suggests repeating or saying *"continue"* / *"המשך"*).
  - **Drill-down Q&A & open submenus:** Also supports asking by area name, item number, sentence/paragraph number, forms & clickable buttons, open submenus (Windows 11 Notepad WinUI 3, Notepad++ Win32, etc.), and grounded questions strictly about the focused window.
- **Context-aware scrolling in ANY focused window during `Ctrl + Alt + L`:**
  - Say **`"scroll down"`** / **`"גלול למטה"`**, **`"scroll up"`** / **`"גלול למעלה"`**, **`"scroll left"`** / **`"גלול שמאלה"`**, **`"scroll right"`** / **`"גלול ימינה"`** (plus *"a little"* / *"a lot"* / *"קצת"* / *"הרבה"*, *"scroll to top"* / *"לראש העמוד"*, *"scroll to bottom"* / *"לתחתית העמוד"*).
  - Automatically detects whether keyboard focus is inside a **scrollable inner frame/pane** (e.g., an inner iframe, Outlook email list vs. reading pane, File Explorer tree vs. file list, or focused section) and scrolls that exact inner container cleanly.
- **Form navigation, voice dictation & text editing during `Ctrl + Alt + L` (pure keyboard-focus / caret based):**
  - **Jump between form fields:** Say **`"next to edit"`** / **`"הבא לערוך"`** (or **`"previous to edit"`** / **`"הקודם לערוך"`**) to move the caret to the next/previous editable input in the window/form and immediately hear the edit box's **purpose** (label/help text and current value if any).
  - **Explicit dictation toggle (`write` / `stop write`) & editing commands:**
    - Say **`"write"`** / **`"start to write"`** / **`"כתוב"`** (while keyboard focus is inside an editable field/editor — including Notepad, Word, Outlook, rich web/Electron prompt boxes like Claude/ChatGPT, and terminal prompts) to start dictating in your **current keyboard language**.
    - **Smart spacing:** Automatically inspects the character before the caret — writes directly at the start of an empty box, start of a new line, or after a space (`' '`), and prepends a single space whenever the previous character is a letter, digit, or punctuation sign (no stray trailing spaces).
    - **New line (`"new line"` / `"next line"` / `"שורה חדשה"` / `"שורה הבאה"` / `"רד שורה"`):** Moves the caret to a new line (using `Shift + Enter` in chat prompt boxes like Claude/Teams/Slack so it never submits the message, and `Enter` in standard editors like Notepad/Word).
    - **Delete (`"delete"` / `"delete last word"` / `"מחק"` / `"תמחק"` / `"מחיקה"`):** Deletes the last punctuation sign or the last word before the caret (asks confirmation first if text is selected).
    - **Literal command escape while writing (`"write <command>"` / `"כתוב <פקודה>"`):** While in writing mode, prefixing a command with **`"write"`** / **`"כתוב"`** writes it literally instead of executing it (e.g., `"write new line"` types `new line`, `"write delete"` types `delete`, `"כתוב שורה חדשה"` types `שורה חדשה`).
    - Say **`"write in Hebrew"`** / **`"תכתוב בעברית"`** or **`"write in English"`** / **`"תכתוב באנגלית"`** to switch dictation language without typing the command.
    - Say **`"stop write"`** / **`"stop writing"`** / **`"הפסק לכתוב"`** to stop typing while **staying in listening mode** so you can continue giving verbal commands.
    - Silence for **30 seconds** (or saying *"stop listening"* / *"תפסיק להקשיב"* or pressing `Ctrl + Alt + L` again) exits listening mode completely and announces *"Stop listening."* / *"מפסיק להקשיב."*.
  - **Interactive voice help & pause-to-command (`"help please"` / `"help with <topic>"`):**
    - Say **`"help please"`** / **`"עזרה בבקשה"`** to hear a spoken guide of all supported voice commands.
    - While the tool is talking (during help or any answer), press **`Ctrl + Alt + Enter`** to pause: press **`Ctrl + Alt + Enter`** again to continue from that exact spot, **or** speak any question or voice command while paused.
    - Say **`"help with <topic>"`** / **`"עזרה עם <נושא>"`** / **`"עזרה ב<נושא>"`** (anytime or right after pausing `"help please"`), such as **`"help with write"`**, **`"help with delete"`**, **`"help with scroll"`**, **`"help with shortcuts"`**, or **`"help with keyboard shortcuts"`** (`"עזרה עם כתיבה"`, `"עזרה עם מחיקה"`, `"עזרה עם גלילה"`, `"עזרה עם קיצורי מקשים"`), to hear all commands or keyboard shortcuts for that topic.
  - **Unclear / low-confidence word confirmation:** If offline Whisper is not sure about a dictated word/phrase, the tool will **not** type it blindly — it offers **Option 1** (write what it heard anyway) plus **two close options** (Options 2 & 3) and lets you say `1`, `2`, `3`, repeat the word, or `cancel` (`בטל`).
  - **Command vs. text disambiguation:** While writing, if an utterance could be either a command or text you want to write (e.g., *"scroll down"* or *"read section 1"*), the tool asks *"Should I run that as a command, or write it as text? Say command, write, or cancel."* (*"האם לבצע את זה כפקודה או לכתוב את זה כטקסט? אמור פקודה, כתוב, או בטל."*).
  - **Selected-text commands & safe confirmation (English & Hebrew — selected text is NEVER replaced without your confirmation):**
    - **Read (`"read"` / `"read this"` / `"קרא"` / `"תקריא"`):** Reads the selected text aloud with full word navigation.
    - **Translate (`"translate"` / `"תרגם"`, or explicit `"translate to Hebrew"` / `"translate to English"` / `"תרגם לעברית"` / `"תרגם לאנגלית"` — matching `Ctrl + Alt + T`):** `"translate"` / `"תרגם"` translates into your **current keyboard language** (or reads as-is if already in that language); specifying a target language translates into that language regardless of keyboard layout. Reads the translation aloud, and when the caret is in an edit box or edit window, asks **`"Replace the text with the translated text?"`** / **`"להחליף את הטקסט בתרגום?"`** and listens for **2 seconds** — replacing only if you answer **"yes"** / **"כן"** (or press **`y` / `Y` / `כ`**).
    - **Spelling correction (`"spelling correction"` / `"correct spelling errors"` / `"תיקון שגיאות כתיב"` / `"תקן שגיאות כתיב"`):** Corrects spelling errors in the **selected text's own language** (independent of keyboard layout; requires local `diagram-reading` LLM), reads the corrected text aloud, and asks for confirmation before replacing.
    - **Improve wording / text (`"improve wording"` / `"improve text"` / `"שפר ניסוח"` / `"שפר את הטקסט"`):** Improves phrasing and clarity in the **selected text's own language** (independent of keyboard layout; requires local `diagram-reading` LLM), reads the improved text aloud, and asks for confirmation before replacing.
    - **Writing over selection & unclear commands:** If you dictate while text is selected, the tool never overwrites it blindly — it asks for confirmation first; if an utterance while text is selected is ambiguous, it guesses the closest command and asks to confirm before acting.
- **Browser history, text selection & link walker:**
  - **Browser history (`back` / `forward`):** When a web browser is focused during `Ctrl + Alt + L` and **not** actively reading, saying **"back"** / **"אחורה"** or **"forward"** / **"קדימה"** clicks browser **Go Back / Go Forward**. Outside listening mode (not reading, nothing selected), **`Ctrl + Alt + Left`** clicks **Go Back** and **`Ctrl + Alt + Right`** clicks **Go Forward**.
  - **Browser text selection:** During `Ctrl + Alt + L` in a browser, highlight text by instruction — e.g., *"select the text in the main window"*, *"select all"*, *"select the first paragraph"*, *"select paragraphs 2 to 4"*, *"select the second sentence"*, *"select the paragraph about security"*, *"clear selection"* (Hebrew: *"בחר את הטקסט בחלון הראשי"*, *"סמן את הפסקה הראשונה"*, *"בחר הכל"*, *"בטל בחירה"*).
  - **Browser link walker & clicker (`Ctrl + Alt + N`, requires `voice-commands`):** Walks visible URI-backed clickable links in the focused browser — scoped to **selected text** when highlighted, to **the pointed link** when hovering a link, or to the entire visible page otherwise. Asks *"Do you want me to click it?"* / *"אתה רוצה שאקליק על הקישור?"* and listens 1 s — press **`y` / `Y` / `כ`** (recommended, instant) or say **"yes"** / **"כן"** to click; **`Ctrl + Alt + Left` / `Right`** jumps to the previous / next link.
- **Keyboard controls, barge-in & thinking beep:** All playback shortcuts (`Ctrl + Alt + Enter`, `Ctrl + Alt + Up/Down`, `Ctrl + Alt + Left/Right`, `Ctrl + Alt + R`) remain active during `Ctrl + Alt + L`, voice barge-in interrupts ongoing answers, and the soft processing beep plays **only while thinking**.

<a id="translate-and-read-ctrl--alt--t"></a>
### 🌐 Translate and Read (`Ctrl + Alt + T`)

1. Switch your Windows keyboard layout to the language you want to **hear** (Hebrew layout → Hebrew; any other layout → English).
2. Select text (or hover over an unselectable UI element or picture with nothing selected) and press **`Ctrl + Alt + T`**.
3. Text already in the keyboard language is read as-is; otherwise it is translated sentence by sentence so audio begins quickly (about 1 s with **Opus-MT**, or ~3–6 s with optional **TranslateGemma-4B** for more fluent English → Hebrew). Hebrew → English always uses Opus-MT.
4. On read-only text, translation is audio-only and supports pause, speed, and word navigation. When the selected text is inside an **editable text box or editor**, after reading the translation aloud the utility asks **"Replace the text with the translated text?"** (*"להחליף את הטקסט בתרגום?"*) and listens for **2 seconds**, replacing the selection in-place only if you confirm (**"yes"** / **"כן"** or **`y` / `Y` / `כ`**). Pressing **`Ctrl + Alt + T`** again while anything is speaking or preparing immediately stops it without starting a new translation.
5. Pictures in the selection (or under the pointer) are described in the keyboard language, and text-heavy images are translated while keeping dates, times, numbers, phone numbers, e-mail addresses, and links exact.

> **Tip:** Microsoft Word uses `Ctrl + Alt + T` for `™` and JetBrains IDEs use it for *Surround with*. Press `Ctrl + Alt + \` (Passthrough Mode) first whenever you want those apps to receive the shortcut.

<a id="images-and-diagrams"></a>
### 🖼️ Images and Diagrams (`Ctrl + Alt + R`, `Ctrl + Alt + T`)

- **How pictures are captured:**
  - **In a selection (inline, in reading order):** Works in **Word and classic Outlook** (from the clipboard copy) and on **Chrome/Edge web pages** (including Gmail and Outlook on the web), **new Outlook**, **Teams**, and **Edge's PDF viewer** (captured from the visible window pixels via Windows UI Automation — nothing is downloaded).
  - **Single-image selection:** Selecting a standalone image tab (e.g., `Ctrl + A` on a `.png` URL in Chrome/Edge) or dragging across a single image captures and describes it even when there is no surrounding text.
  - **Nothing selected (pointer or screenshot):** Hover over a picture in Chrome, Edge, Windows Photos, PDF viewers, or Word and press `Ctrl + Alt + R` / `Ctrl + Alt + T` — including web images with empty `alt=""` attributes and tall/partially-scrolled diagrams (the visible portion is captured cleanly). Alternatively, press **`Win + Shift + S`**, snip any screen area (including File Explorer thumbnails or Adobe Acrobat), and press `Ctrl + Alt + R` / `Ctrl + Alt + T` within 60 seconds.
- **With `diagram-reading` installed (local Qwen3.5-4B + Tesseract OCR):** Every picture is classified into one of three modes:
  - **Text-heavy images** (HR flyers, announcements, posters, chat/e-mail screenshots, tables): announces *"Image with text."* and reads **all text in reading order** (RTL for Hebrew, title first, table rows line by line) in each line's own language with exact dates, times, numbers, phone numbers, e-mail addresses, and links, followed by a brief visual note if relevant. `Ctrl + Alt + T` translates the text into the keyboard language.
  - **Diagrams** (flowcharts, context diagrams, radial/spoke charts, architectures): announces *"Diagram."*, gives a 1–3 sentence summary (title, structure, main groups), and reads every connection (*"Connections: Start leads to Read user input. Input valid? leads to Show error, labeled No."*), keeping block labels as written. On NVIDIA GPUs, high-resolution diagrams (`> 768 px`) are analyzed at `1024 px` for sharper small labels.
  - **Photos & other pictures:** announces *"Image."* (or *"Small image."* for upscaled low-resolution thumbnails) and a 1–2 sentence description.
- **Description language:** For `Ctrl + Alt + R` on a selection, each picture uses the language of the text immediately around it (Hebrew descriptions use the local translator with labels/numbers protected). For `Ctrl + Alt + T` or pointer/screenshot captures with nothing selected, the keyboard language is used.
- **Without `diagram-reading` (OCR labels only):** With `image-labels` installed, Tesseract OCR reads printed Hebrew and English labels (*"Image with labels: A, B, C."*) in ~0.3–0.6 s.
- **Waiting & timeouts:** Descriptions prefetch in the background in document order. If reading reaches a picture before it is ready, you hear *"Describing image..."*, a distinct two-tone waiting pulse every 1.5 s, and *"Still working on the image."* every 10 s (up to 45 s per diagram, or 75–150 s for text-heavy images on CPU, before skipping).
- **Limits & performance:** Up to 5 pictures per selection; tiny icons (`< 64x64 px`) are skipped (hovering a tiny icon inside a button falls through to reading the button's text). Expect **2–6 s per picture** with an NVIDIA GPU (`diagram-reading-cuda`, verified automatically; Vulkan/integrated GPUs are never used), or **8–20 s per diagram / 50–80 s per text image** on CPU. The model unloads after 5 idle minutes (~4 GB RAM while active).

---

## ⚙️ System Tray, Scripts & Settings

Right-click the **Text To Speech To Text** icon in the Windows system tray (near the clock) to:
- **Disable / Enable Hotkeys (Passthrough Mode)** (same as `Ctrl + Alt + \`)
- **Test Speech**
- **Speech Speed** (Slower `-3`, Normal `0`, Faster `+3`)
- **Release Navigation Keys** (immediately unhooks `Ctrl + Alt + Left/Right`)
- **Exit**

Manual management scripts in `%LOCALAPPDATA%\ReadAloudTTS` (or your clone folder):
- **`start.bat`** — start the background utility silently (`pythonw main.pyw`)
- **`stop.bat`** / **`stop.ps1`** — stop the running instance without removing auto-start
- **`uninstall.bat`** / **`uninstall.ps1`** — cleanly remove everything the installer added (see [INSTALLATION_GUIDE.md](INSTALLATION_GUIDE.md#6-uninstall))

### Keyboard Shortcuts Configuration (`spech-to-text.cng`)

All keyboard shortcuts used by the utility are defined in the JSON configuration file **`spech-to-text.cng`** (located in `%LOCALAPPDATA%\ReadAloudTTS\spech-to-text.cng`, or in the repository root when running directly from source; overrideable via the `READ_ALOUD_SHORTCUTS_CONFIG` environment variable):

```json
{
  "version": 2,
  "shortcuts": {
    "read": "ctrl+alt+r",
    "translate": "ctrl+alt+t",
    "describe_window": "ctrl+alt+d",
    "voice_listen": "ctrl+alt+l",
    "navigate_links": "ctrl+alt+n",
    "pause_resume": "ctrl+alt+enter",
    "speed_up": "ctrl+alt+up",
    "speed_down": "ctrl+alt+down",
    "skip_forward": "ctrl+alt+right",
    "skip_backward": "ctrl+alt+left",
    "toggle_passthrough": "ctrl+alt+\\"
  }
}
```

- **Customizing shortcuts:** Edit any value (supported modifiers: `ctrl`, `alt`, `shift`, `win`; keys: `a`–`z`, `0`–`9`, `f1`–`f12`, `enter`, `space`, `up`, `down`, `left`, `right`, `escape`, `tab`, `\`, and standard punctuation) and restart the app (`stop.bat`, then `start.bat`).
- **Safe re-install & upgrades:**
  - Re-installing over an existing `spech-to-text.cng` **never overwrites your custom shortcuts** — it only adds newly introduced actions when needed.
  - When a new version updates a default shortcut (such as replacing `ctrl+alt+space` with `ctrl+alt+enter` for `pause_resume`), the installer updates it **only if you were still using the old default** and prints a clear **`[NOTE]`** during installation. If you had already customized that shortcut yourself, **no change** is made.
  - If a newly added or updated default collides with a shortcut you already assigned to another action, the installer **preserves your customization** and displays a prominent **conflict warning** during installation so you can resolve it manually in `spech-to-text.cng`.

### Optional Settings (`%LOCALAPPDATA%\TextToSpeech\settings.json`)

Create this JSON file to override any defaults (all keys optional; restart the app after editing; full defaults live in `src/settings.py`):

```json
{
  "translation_idle_unload_minutes": 10,
  "translation_gemma_enabled": true,
  "image_description": { "engine": "local" },
  "diagram_device": "auto",
  "diagram_idle_unload_minutes": 5
}
```

- `"image_description": {"engine": "off"}` switches to OCR labels only (`"local"` is the default).
- `"diagram_device": "cpu"` forces CPU even when CUDA is installed (`"auto"` is the default).
- `"translation_gemma_enabled": false` uses Opus-MT for both directions even if TranslateGemma is installed.
- Thread & timeout overrides: `diagram_threads`, `translation_gemma_threads`, `translation_gemma_start_timeout_seconds`, `translation_gemma_sentence_timeout_seconds`.
- Voice command overrides: `voice_silence_timeout_seconds` (`30`), `voice_device` (`"auto"` by default — uses CUDA for ~0.3 s transcription when NVIDIA GPU + CUDA runtime are installed, otherwise CPU; set `"cpu"` to force CPU), `voice_idle_unload_minutes` (`5`).

---

<a id="privacy--internet-use"></a>
## 🔒 Privacy & Internet Use

- **Zero runtime network calls:** Reading, translating, OCR, and diagram descriptions all execute locally. Model libraries are forced offline at startup and verified by an automated network-blocking test suite.
- **Downloads happen only during installation, with your consent:** Every file comes from a pinned Hugging Face commit or GitHub release and is verified by SHA-256 before activation.
- **Loopback-only local helpers:** The optional `TranslateGemma` and `diagram-reading` components run `llama-server` bound exclusively to `127.0.0.1` on a random port with `--offline` and a random per-launch API key, and are terminated automatically on idle timeout or exit.
- **No remote image fetching or disk storage:** Screen pictures are captured strictly from already-rendered window pixels (URLs and network shares are never opened). Translation and image caches live in memory only. When a picture cannot be read, `read_aloud.log` logs only process name, window class, capture path, and reason code — never text, titles, URLs, or image bytes.

---

<a id="known-limitations"></a>
## ⚠️ Known Limitations

- **Voice quality & Hebrew vowels:** The local Piper Hebrew voice is a single male voice (flatter than cloud neural voices); without it, Windows **Asaf** is older and robotic. Because Hebrew is usually unvocalized, renikud occasionally misguesses ambiguous words.
- **Translation quality:** Hebrew → English (Opus-MT) is strong. English → Hebrew with Opus-MT can sound stiff on technical terms; optional TranslateGemma-4B is much more fluent but needs ~4.6 GB RAM and ~3–6 s to start.
- **Keyboard language:** Only Hebrew layouts produce Hebrew; all other layouts count as English. Elevated (Administrator) windows may not expose their layout, in which case English is assumed.
- **Word navigation timing:** Hebrew and translated speech use estimated word timings, so word skips can occasionally land one word early or late.
- **Terminals:** If a terminal program captures the mouse, hold **Shift** while dragging to select. Recognized terminals (`Windows Terminal`, `conhost`, `mintty`, `ConEmu`, `WezTerm`, `Alacritty`, `Tabby`, `Hyper`, etc.) copy safely with `Ctrl + Insert`; unrecognized terminal emulators receive `Ctrl + C`.
- **Screen images & e-mail:** Pictures in web/Teams/PDF selections must be visible on screen when captured (and zoom in for very small print). In Outlook/webmail, click *"Show images"* / *"Download pictures"* first and open attachments before reading. Selecting a whole long message with `Ctrl + A` may leave Chromium's blue selection tint over pictures (select only the visible portion, or point at the picture directly). For File Explorer thumbnails or Adobe Acrobat desktop, use `Win + Shift + S` followed by `Ctrl + Alt + R`. EMF/WMF vector-only drawings are announced as *"Image."*
- **Local AI diagram & OCR accuracy:** Small print, hand-drawn sketches, dense UML, long diagonal arrows, or busy backgrounds can still cause occasional misread labels or arrow directions (~3% character error on realistic flyers/screenshots; similar Hebrew letters such as `ב/כ` or `ו/י` can be confused). Always verify critical numbers or dates against the original.
- **Short verbal `"yes"` / `"כן"` confirmation in `Ctrl + Alt + N`:** During the 1-second confirmation window after *"Do you want me to click it?"*, a single brief spoken **"yes"** (or **"כן"**) may occasionally be missed by offline Whisper STT and require repeating. Pressing **`y`** / **`Y`** (English keyboard) or **`כ`** (Hebrew keyboard) works immediately and reliably every time.

---

## 🔧 Troubleshooting

- **Hotkeys stop responding (e.g., after hibernation):** Run `stop.bat`, then `start.bat` (or reboot).
- **Shortcuts pass straight to the active app:** Passthrough Mode is active — press **`Ctrl + Alt + \`** or right-click the tray icon → **Enable Hotkeys**.
- **`Ctrl + Alt + N` does not register a single spoken `"yes"` / `"כן"`:** Press **`y`** / **`Y`** (English) or **`כ`** (Hebrew) instead for instant, 100% reliable link clicking, or use **`Ctrl + Alt + Left`** to re-read the previous link if it moved on before confirming.
- **Spoken notice says a component is not installed** (*"Translation is not installed."*, *"Diagram reading is not installed."*, *"Image label reading is not installed."*, *"Voice commands are not installed."*): Re-run `install.bat` and approve that component.
- **Robotic Hebrew voice or *"No Hebrew voice is installed."*:** Install `hebrew-voice` via `install.bat`, or add the Windows Hebrew voice in **Settings → Time & language → Speech → Add voices → Hebrew**.
- ***"Image description failed."* or slow GPU descriptions:** Check `%LOCALAPPDATA%\ReadAloudTTS\read_aloud.log` and `%LOCALAPPDATA%\TextToSpeech\diagram\llama_server_*.log` for memory or NVIDIA driver details.

---

<a id="how-to-uninstall"></a>
## 🗑️ Uninstall

Double-click **`uninstall.bat`** in `%LOCALAPPDATA%\ReadAloudTTS` (or in the folder you installed from). It uses `%LOCALAPPDATA%\TextToSpeech\install-state.json` to remove the app, all downloaded models, settings, autostart shortcut, installer-added pip packages, optional VC++ runtime (asks first), and setup temp files — while **never removing Python** or your pre-existing pip packages. See [INSTALLATION_GUIDE.md](INSTALLATION_GUIDE.md#6-uninstall) for full details and verification scripts.

---

## ⚖️ License & Third-Party Models

This project is licensed under a **Free Non-Commercial License** (see [LICENSE](LICENSE)): free to use, modify, and share for personal and educational non-commercial purposes; commercial use or sale is prohibited; provided **"AS IS" WITHOUT WARRANTY OF ANY KIND**.

Optional models are downloaded from their original publishers during installation under their respective licenses:

| Component | License |
| :--- | :--- |
| Piper Hebrew voice `"shaul"` (Phonikud TTS checkpoints, trained on **SASPEECH**) | **Non-commercial use only**, subject to **IPBC terms (no political or broadcast use)** |
| `renikud` Hebrew pronunciation model | CC-BY-4.0 |
| Opus-MT `tc-big` Hebrew → English (Helsinki-NLP) | CC-BY-4.0 |
| Opus-MT English → Hebrew (Helsinki-NLP) | Apache-2.0 |
| TranslateGemma-4B (Google; GGUF by mradermacher) | Gemma Terms of Use |
| `llama.cpp` runtime (TranslateGemma & diagram reading) | MIT |
| Qwen3.5-4B (Alibaba Qwen; GGUF by Unsloth) | Apache-2.0 |
| Whisper `large-v3-turbo` (`voice-commands`; OpenAI; CTranslate2 int8 by Zoont) | MIT |
| Tesseract OCR engine & `tessdata_best` (`heb`, `eng`) via `tesserocr` | Apache-2.0 (`tesserocr` binding: MIT) |
| NVIDIA CUDA runtime (`cudart`, `cuBLAS`) | NVIDIA CUDA Toolkit EULA (redistributable components) |
| `comtypes` / Pillow / `hebrew-num2words` | MIT / MIT-CMU (HPND) / Apache-2.0 |
| Vendored G2P & Piper inference (`src/vendor/renikud_onnx.py`, `src/piper_voice.py`) | MIT (see `src/vendor/licenses/`) |
