# Text To Speech To Text — Quick-Start Guide (English)

A lightweight, **100% offline** Windows background utility combining **Read Aloud (Text-to-Speech)** and **Voice Control & Dictation (Speech-to-Text)** in English and Hebrew: reads aloud selected text (and inline images) with **`Ctrl + Alt + R`**, translates Hebrew ↔ English and speaks it with **`Ctrl + Alt + T`**, describes the focused window in numbered sections with **`Ctrl + Alt + D`**, listens for offline voice commands, dictation, form navigation, scrolling, and text editing with **`Ctrl + Alt + L`**, walks and clicks browser links with **`Ctrl + Alt + N`**, and reads **unselectable UI elements**, **preview boxes**, or **pictures & diagrams** directly under your mouse pointer. Everything runs **100% locally** with no network calls at runtime.

- **Full documentation & troubleshooting:** [README.md](README.md)
- **Detailed installation, repair & uninstall guide:** [INSTALLATION_GUIDE.md](INSTALLATION_GUIDE.md)
- **Repository:** [https://github.com/shaigotlib/text-to-speech-to-text](https://github.com/shaigotlib/text-to-speech-to-text)
- **Direct ZIP download:** [https://github.com/shaigotlib/text-to-speech-to-text/archive/refs/heads/master.zip](https://github.com/shaigotlib/text-to-speech-to-text/archive/refs/heads/master.zip)

---

## ⚡ 1-Line PowerShell Install (No Git or Python Needed)

Open **PowerShell** (`Win + X` → **Terminal** or **PowerShell**) and paste:

```powershell
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12; $d = "$env:TEMP\ReadAloudTTS-setup"; Invoke-WebRequest https://github.com/shaigotlib/text-to-speech-to-text/archive/refs/heads/master.zip -OutFile "$d.zip" -UseBasicParsing; Expand-Archive "$d.zip" $d -Force; & "$d\text-to-speech-to-text-master\install.bat"
```

### Manual Install Options

- **ZIP (no Git):** Download and extract [master.zip](https://github.com/shaigotlib/text-to-speech-to-text/archive/refs/heads/master.zip), then double-click **`install.bat`**.
- **Git:**
  ```powershell
  git clone https://github.com/shaigotlib/text-to-speech-to-text.git
  cd text-to-speech-to-text
  .\install.ps1
  ```

### What the Installer Offers

After verifying Python 3.10+ (installing Python 3.12.10 per-user without admin rights if needed) and `pywin32`, the installer asks before downloading any optional offline component:

1. **Natural Hebrew voice (`hebrew-voice`)** — Piper `"shaul"` + `renikud` (84 MB download; default **Yes**). Without it, Hebrew uses Windows Asaf.
2. **Offline translation (`translation`)** — Opus-MT Hebrew ↔ English for `Ctrl + Alt + T` (798 MB download, 331 MB on disk; default **Yes**).
3. **Higher-quality English → Hebrew (`translation-gemma`)** — TranslateGemma-4B (2.5 GB download, ~4.6 GB RAM while translating, ~3–6 s start; default **No**).
4. **Image label reading & screen lookup (`image-labels`)** — Offline Hebrew & English Tesseract OCR + UI Automation screen capture (~45 MB; default **Yes**).
5. **Diagram & image reading (`diagram-reading`)** — Local Qwen3.5-4B AI model describing diagrams, photos, and text-heavy flyers/screenshots in English or Hebrew (3.5 GB download, ~4 GB RAM while describing; default **No**).
6. **NVIDIA GPU acceleration (`diagram-reading-cuda`)** — Cuts diagram time from ~8–80 s (CPU) to ~2–6 s (0.8 GB download / 1.4 GB on disk; offered only after choosing `diagram-reading` on eligible NVIDIA GPUs with ≥ 6 GB VRAM and CUDA 12.4+).
7. **Offline voice commands (`voice-commands`)** — Whisper `large-v3-turbo` int8 for `Ctrl + Alt + L` verbal requests about the focused window in English and Hebrew (0.8 GB download, ~1.2 GB RAM while listening; default **No**).

It then deploys to `%LOCALAPPDATA%\ReadAloudTTS`, configures auto-start on login (one Startup shortcut), and starts silently in the system tray. Re-run `install.bat` anytime to add components or resume interrupted downloads.

---

## 🎧 Shortcuts Cheat Sheet

| Shortcut | Action |
| :--- | :--- |
| **`Ctrl + Alt + R`** | **Read aloud** selected text (and inline images) / **Stop** ongoing speech. With nothing selected: reads a **picture**, an **unselectable UI element** (button, dropdown, tab, label), or a **multi-line preview box** (such as Antigravity's *Implementation Plan* card) under the mouse pointer, or a `Win + Shift + S` screenshot from the last minute. |
| **`Ctrl + Alt + T`** | **Translate and read** selected text (or an unselectable UI element / picture under the pointer) into your **current keyboard language** / **Stop** ongoing speech. Inside an **editable field/editor**, also asks *"Replace the text with the translated text?"* / *"להחליף את הטקסט בתרגום?"* and listens 2 s (`y`/`כ` or *"yes"*/*"כן"*). |
| **`Ctrl + Alt + D`** | **Describe focused window** at a high level in your keyboard language with **numbered sections** starting at **`Section 1`** (*"סעיף 1"*) so you can reference any section by number in `Ctrl + Alt + L`. |
| **`Ctrl + Alt + L`** | **Continuous offline voice control, reading & dictation** (*"Listening."* / *"מקשיב."*). Supports **numbered sections** (*read / translate / translate to Hebrew or English / summarize / focus / describe images in / edit in section N*), **playback** while reading (*forward/backward* xN, *faster/slower*, *describe the focused window*), **context-aware scrolling** (*scroll up/down/left/right* in any app or inner frame), **form navigation** (*next to edit* / *הבא לערוך*), **dictation** (*write* / *write in Hebrew or English* / *stop writing*, low-confidence word guesses, command-vs-text prompts), **text editing** (*spelling correction*, *improve wording*, *translate* with replace prompt), and **browser controls** (*back/forward*, *select text*). Press again or 30 s silence stops (*"Stop listening."* / *"מפסיק להקשיב."*). |
| **`Ctrl + Alt + N`** | **Walk & click browser links** (focused web browser only, requires `voice-commands`): walks **only the URI links inside selected text**, **the single link under the mouse pointer** when hovering over a link, or all visible URI links on the page otherwise; asks *"Do you want me to click it?"* / *"אתה רוצה שאקליק על הקישור?"* and listens 1 s — press **`y` / `Y` / `כ`** (recommended, instant) or say **"yes"** / **"כן"** to click the last read link; **`Ctrl + Alt + Left` / `Right`** jumps to the previous / next link. Press again to stop. |
| **`Ctrl + Alt + Enter`** | **Pause / Resume** speech. |
| **`Ctrl + Alt + Up` / `Down`** | **Speed up / Slow down** speech rate (`+1` / `-1`). |
| **`Ctrl + Alt + Right` / `Left`** | **While reading:** skip forward / move back one word (rapid clicks accumulate). **In `Ctrl + Alt + N`:** next / previous link. **In a focused browser with nothing selected:** Go Forward / Go Back. |
| **`Ctrl + Alt + \`** | **Toggle Passthrough Mode** — releases shortcuts to the focused app (useful for `Ctrl + Alt + T` in Word or JetBrains IDEs). |

---

## 🏃 Quick Tips & Management

- **Translate (`Ctrl + Alt + T`):** Switch your keyboard to the language you want to **hear** (Hebrew layout → Hebrew; any other layout → English). Text already in that language is read as-is; press `Ctrl + Alt + T` again to stop.
- **Unselectable UI elements & preview boxes:** Hover over buttons, dropdowns, tabs, `user-select: none` badges, or multi-line preview/plan boxes (like Antigravity's *Implementation Plan* box) with nothing selected and press `Ctrl + Alt + R` (read) or `Ctrl + Alt + T` (translate).
- **Images & diagrams:** Works inline in Word, Outlook, Chrome, Edge, Teams, and PDFs; point at any visible image (including tall diagrams or standalone `.png` tabs), or use `Win + Shift + S` and press `Ctrl + Alt + R` / `Ctrl + Alt + T` within 60 seconds.
- **Numbered sections, verbal playback, dictation & interactive help (`Ctrl + Alt + D`, `Ctrl + Alt + L`):** Press `Ctrl + Alt + D` (or say *"describe the focused window"* / *"תאר את החלון שבפוקוס"*) to hear **`Section 1`**, **`Section 2`**, … Then in `Ctrl + Alt + L` say *"read section 2"*, *"translate to Hebrew section 2"*, *"summarize section 2"*, *"describe the diagrams in section 3"*, *"focus section 2"*, or *"first editable area in section 3"*. While reading, say *"forward"* (or repeat *"forward forward"*), *"backward"*, *"faster"*, *"slower"*, or *"continue"*. For forms/editors (Notepad, Word, Claude prompt boxes, terminals), say **"next to edit"** (*"הבא לערוך"*) to jump fields and hear each field's purpose, **"write"** (*"write in Hebrew"* / *"write in English"*) to dictate with smart pre-caret spacing and 3-option confirmation on uncertain words, **"new line"** / **"next line"** (*"שורה חדשה"* / *"שורה הבאה"*), **"delete"** (*"מחק"*) for the last word or sign, **"write &lt;command&gt;"** (e.g. *"write delete"*, *"write new line"*) to type a command literally while writing, **"stop write"** (*"הפסק לכתוב"*) to stay listening without typing, and **"translate"** / **"תרגם"** (follows keyboard language like `Ctrl + Alt + T` with a 2-second replace prompt, or specify *"to Hebrew/English"* explicitly), **"spelling correction"**, or **"improve wording"** on selected text. Say **"help please"** (*"עזרה בבקשה"*) for all voice commands, press **`Ctrl + Alt + Enter`** anytime to pause (press again to resume, or speak a command), and say **"help with &lt;topic&gt;"** (*"help with write"*, *"help with delete"*, *"help with scroll"*, *"help with shortcuts"* / *"help with keyboard shortcuts"*). Say **"scroll up/down/left/right"** in any window or inner scrollable frame.
- **Browser voice controls & links (`Ctrl + Alt + L`, `Ctrl + Alt + N`, `Ctrl + Alt + Left/Right`):** In Chrome/Edge/Firefox during `Ctrl + Alt + L`, say **"back"** / **"forward"** (**"אחורה"** / **"קדימה"**), **"scroll down/up/left/right"** (**"גלול למטה/למעלה/שמאלה/ימינה"**), or **select text** (*"select the text in the main window"*, *"select the first paragraph"*, *"בחר את הטקסט בחלון הראשי"*). Hover a link or select text and press `Ctrl + Alt + N` to walk URI links and click on **`y` / `Y` / `כ`** (recommended — single spoken *"yes"* / *"כן"* can occasionally need repeating) or voice confirmation. With nothing selected in a browser (and not reading), `Ctrl + Alt + Left` goes **Back** and `Ctrl + Alt + Right` goes **Forward**.
- **Customizing shortcuts (`spech-to-text.cng`):** All keyboard shortcuts are stored in JSON in `%LOCALAPPDATA%\ReadAloudTTS\spech-to-text.cng`. Re-installing preserves your custom shortcuts, adds only new defaults, prints a note if an unchanged default was migrated (e.g., `Ctrl + Alt + Space` → `Ctrl + Alt + Enter`), and alerts you on any conflict.
- **Start / Stop / Uninstall:** Use **`start.bat`**, **`stop.bat`**, or **`uninstall.bat`** in `%LOCALAPPDATA%\ReadAloudTTS`. Uninstall cleanly removes everything the installer added (models, settings, autostart shortcut, added pip packages) and never removes Python.

---

## 🔒 Privacy & License

- **100% local & private:** No text or image ever leaves your computer. Only the installer downloads approved, SHA-256-verified files. Optional local AI helpers (`llama-server`) bind strictly to `127.0.0.1` with `--offline`.
- **Non-commercial license:** Free for personal and educational non-commercial use only, provided **"AS IS" without warranty** (see [LICENSE](LICENSE)). Optional models carry their own licenses — notably Piper Hebrew `"shaul"` is **non-commercial only under IPBC terms (no political or broadcast use)**; Opus-MT, Qwen3.5-4B, Whisper `large-v3-turbo` (MIT), Tesseract OCR, renikud, llama.cpp, TranslateGemma (Gemma Terms of Use), and NVIDIA CUDA runtime (CUDA Toolkit EULA) are detailed in [README.md](README.md).
