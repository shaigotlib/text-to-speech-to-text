"""Per-host copy strategy (mocked; no real keystrokes): a terminal must NEVER receive a bare
Ctrl+C, which interrupts terminal programs such as Claude Code. If nothing can be copied from a
terminal-like window, the app says so."""

import json
import os
import tempfile
import unittest
from unittest import mock

import win32con

from src.read_aloud_service import NOTICE_CANT_READ_SELECTION, ReadAloudService
from src.text_capturer import (
    CAPTURE_ISSUE_NOTHING_COPIED,
    COPY_CTRL_C,
    COPY_CTRL_INSERT,
    COPY_CTRL_SHIFT_C,
    HOST_AGENT_APP,
    HOST_GUI,
    HOST_IDE,
    HOST_TERMINAL,
    HOST_VSCODE,
    TextCapturer,
    classify_host,
    windows_terminal_copy_on_select,
)
from tests.test_clipboard_backup import FakeClipboard, utf16z

CF_UNICODETEXT = win32con.CF_UNICODETEXT


class TestClassifyHost(unittest.TestCase):
    def test_hosts(self):
        cases = [
            ("CASCADIA_HOSTING_WINDOW_CLASS", "WindowsTerminal.exe", HOST_TERMINAL),
            ("ConsoleWindowClass", "conhost.exe", HOST_TERMINAL),
            ("ConsoleWindowClass", "powershell.exe", HOST_TERMINAL),
            ("ConsoleWindowClass", "pwsh.exe", HOST_TERMINAL),
            ("PseudoConsoleWindow", "", HOST_TERMINAL),
            ("mintty", "mintty.exe", HOST_TERMINAL),
            ("VirtualConsoleClass", "ConEmu64.exe", HOST_TERMINAL),
            ("Window Class", "alacritty.exe", HOST_TERMINAL),
            ("Chrome_WidgetWin_1", "Code.exe", HOST_VSCODE),
            ("Chrome_WidgetWin_1", "Cursor.exe", HOST_VSCODE),
            ("SunAwtFrame", "idea64.exe", HOST_IDE),
            ("SunAwtFrame", "pycharm64.exe", HOST_IDE),
            ("Chrome_WidgetWin_1", "Claude.exe", HOST_AGENT_APP),
            ("Chrome_WidgetWin_1", "chrome.exe", HOST_GUI),
            ("Notepad", "Notepad.exe", HOST_GUI),
            ("OpusApp", "WINWORD.EXE", HOST_GUI),
            ("", "", HOST_GUI),
        ]
        for cls, proc, want in cases:
            with self.subTest(cls=cls, proc=proc):
                self.assertEqual(classify_host(cls, proc), want)


def make_capturer(window_class, process, selection, copies_on):
    cb = FakeClipboard({CF_UNICODETEXT: utf16z("previous clipboard")})
    cap = TextCapturer(clipboard_api=cb)
    sent = []

    def send(combo):
        sent.append(combo)
        if selection is not None and combo in copies_on:
            cb.data = {CF_UNICODETEXT: utf16z(selection)}

    cap.send_copy_keys = send
    cap.release_hotkey_keys = lambda: None
    cap.get_foreground_window_info = lambda: (1, window_class, "")
    cap.get_foreground_process_name = lambda hwnd: process
    return cap, cb, sent


class TestCaptureKeys(unittest.TestCase):
    def test_terminals_get_ctrl_insert_and_never_ctrl_c(self):
        for cls, proc in (("CASCADIA_HOSTING_WINDOW_CLASS", "WindowsTerminal.exe"), ("ConsoleWindowClass", "conhost.exe"),
                          ("mintty", "mintty.exe")):
            with self.subTest(proc=proc):
                cap, cb, sent = make_capturer(cls, proc, "claude code output", {COPY_CTRL_INSERT})
                with mock.patch("src.text_capturer.windows_terminal_copy_on_select", return_value=False):
                    self.assertEqual(cap.get_selected_text(timeout_ms=200), "claude code output")
                self.assertEqual(sent, [COPY_CTRL_INSERT])
                self.assertEqual(cb.data, {CF_UNICODETEXT: utf16z("previous clipboard")})  # restored

    def test_no_non_gui_host_ever_receives_ctrl_c_even_when_copy_fails(self):
        for cls, proc in (("CASCADIA_HOSTING_WINDOW_CLASS", "WindowsTerminal.exe"), ("ConsoleWindowClass", "conhost.exe"),
                          ("Chrome_WidgetWin_1", "Code.exe"), ("SunAwtFrame", "idea64.exe"), ("Chrome_WidgetWin_1", "Claude.exe")):
            with self.subTest(proc=proc):
                cap, cb, sent = make_capturer(cls, proc, None, set())
                with mock.patch("src.text_capturer.windows_terminal_copy_on_select", return_value=False):
                    self.assertEqual(cap.get_selected_text(timeout_ms=120), "")
                self.assertNotIn(COPY_CTRL_C, sent)
                self.assertEqual(cap.last_capture_issue, CAPTURE_ISSUE_NOTHING_COPIED)

    def test_vscode_tries_ctrl_insert_then_terminal_copy(self):
        cap, _, sent = make_capturer("Chrome_WidgetWin_1", "Code.exe", "integrated terminal text", {COPY_CTRL_SHIFT_C})
        self.assertEqual(cap.get_selected_text(timeout_ms=300), "integrated terminal text")
        self.assertEqual(sent, [COPY_CTRL_INSERT, COPY_CTRL_SHIFT_C])

    def test_vscode_editor_copies_with_ctrl_insert_only(self):
        cap, _, sent = make_capturer("Chrome_WidgetWin_1", "Code.exe", "editor text", {COPY_CTRL_INSERT})
        self.assertEqual(cap.get_selected_text(timeout_ms=300), "editor text")
        self.assertEqual(sent, [COPY_CTRL_INSERT])  # Ctrl+Shift+C (new external terminal) never sent

    def test_jetbrains_never_gets_ctrl_shift_c(self):
        cap, _, sent = make_capturer("SunAwtFrame", "idea64.exe", None, set())
        cap.get_selected_text(timeout_ms=120)
        self.assertEqual(sent, [COPY_CTRL_INSERT])

    def test_windows_terminal_direct_uia_selection_reads_powershell_without_keys(self):
        cb = FakeClipboard({CF_UNICODETEXT: utf16z("previous clipboard")})
        sent = []
        cap = TextCapturer(clipboard_api=cb, uia_selection_fn=lambda hwnd: "Get-Process | Select-Object Name")
        cap.send_copy_keys = lambda combo: sent.append(combo)
        cap.release_hotkey_keys = lambda: None
        cap.get_foreground_window_info = lambda: (777, "CASCADIA_HOSTING_WINDOW_CLASS", "Windows PowerShell")
        cap.get_foreground_process_name = lambda hwnd: "WindowsTerminal.exe"
        self.assertEqual(cap.get_selected_text(timeout_ms=200), "Get-Process | Select-Object Name")
        self.assertEqual(sent, [])  # zero keystrokes sent when UIA selection succeeds
        self.assertEqual(cb.data, {CF_UNICODETEXT: utf16z("previous clipboard")})

    def test_windows_terminal_falls_back_to_ctrl_shift_c_when_ctrl_insert_fails(self):
        cap, _, sent = make_capturer(
            "CASCADIA_HOSTING_WINDOW_CLASS", "WindowsTerminal.exe", "powershell output line", {COPY_CTRL_SHIFT_C}
        )
        with mock.patch("src.text_capturer.windows_terminal_copy_on_select", return_value=False):
            self.assertEqual(cap.get_selected_text(timeout_ms=250), "powershell output line")
        self.assertEqual(sent, [COPY_CTRL_INSERT, COPY_CTRL_SHIFT_C])
        self.assertNotIn(COPY_CTRL_C, sent)

    def test_claude_code_osc52_fresh_terminal_clipboard_selection_is_read(self):
        from src.clipboard_watch import ClipboardImageWatcher

        seq, now, fg = [10], [1000.0], [500]
        watcher = ClipboardImageWatcher(
            sequence=lambda: seq[0],
            has_image=lambda: False,
            has_text=lambda: True,
            foreground_hwnd=lambda: fg[0],
            clock=lambda: now[0],
        )
        watcher.poll()  # baseline before user selects anything

        # 1) Claude Code running in Windows Terminal (hwnd=500) pushes drag-selection via OSC 52
        cb = FakeClipboard({CF_UNICODETEXT: utf16z("Claude Code selected answer")})
        seq[0] += 1  # clipboard changed while hwnd=500 was foreground!
        cap = TextCapturer(clipboard_api=cb, uia_selection_fn=lambda h: "")
        cap.clipboard_watcher = watcher
        cap.send_copy_keys = lambda combo: None  # native Ctrl+Insert/Ctrl+Shift+C copy nothing in TUI
        cap.release_hotkey_keys = lambda: None
        cap.get_foreground_window_info = lambda: (500, "CASCADIA_HOSTING_WINDOW_CLASS", "✳ Claude Code")
        cap.get_foreground_process_name = lambda hwnd: "WindowsTerminal.exe"
        with mock.patch("src.text_capturer.windows_terminal_copy_on_select", return_value=False):
            self.assertEqual(cap.get_selected_text(timeout_ms=100), "Claude Code selected answer")
        self.assertIsNone(cap.last_capture_issue)

        # 2) Clipboard text that came from a DIFFERENT window (Chrome, hwnd=999) is NOT read in terminal
        fg[0] = 999
        seq[0] += 1
        cb.data = {CF_UNICODETEXT: utf16z("stale chrome copy")}
        watcher.poll()
        with mock.patch("src.text_capturer.windows_terminal_copy_on_select", return_value=False):
            self.assertEqual(cap.get_selected_text(timeout_ms=100), "")
        self.assertEqual(cap.last_capture_issue, CAPTURE_ISSUE_NOTHING_COPIED)

    def test_normal_apps_keep_ctrl_c(self):
        cap, _, sent = make_capturer("Notepad", "Notepad.exe", "notepad text", {COPY_CTRL_C})
        self.assertEqual(cap.get_selected_text(timeout_ms=200), "notepad text")
        self.assertEqual(sent, [COPY_CTRL_C])
        cap, _, _ = make_capturer("Notepad", "Notepad.exe", None, set())
        self.assertEqual(cap.get_selected_text(timeout_ms=100), "")
        self.assertIsNone(cap.last_capture_issue)  # nothing selected in a normal app: just a chime

    def test_windows_terminal_copy_on_select_uses_the_existing_selection(self):
        cap, _, sent = make_capturer("CASCADIA_HOSTING_WINDOW_CLASS", "WindowsTerminal.exe", None, set())
        with mock.patch("src.text_capturer.windows_terminal_copy_on_select", return_value=True):
            self.assertEqual(cap.get_selected_text(timeout_ms=100), "previous clipboard")
        self.assertIsNone(cap.last_capture_issue)

    def test_stale_clipboard_is_not_read_without_copy_on_select(self):
        cap, _, _ = make_capturer("ConsoleWindowClass", "conhost.exe", None, set())
        with mock.patch("src.text_capturer.windows_terminal_copy_on_select", return_value=True):
            self.assertEqual(cap.get_selected_text(timeout_ms=100), "")  # conhost has no copyOnSelect

    def test_copy_on_select_setting_is_read_from_windows_terminal_settings(self):
        d = tempfile.mkdtemp()
        on, off, broken = (os.path.join(d, n) for n in ("on.json", "off.json", "broken.json"))
        with open(on, "w", encoding="utf-8") as f:
            f.write('// comment\n{\n  "copyOnSelect": true,\n  // another\n  "profiles": {}\n}')
        with open(off, "w", encoding="utf-8") as f:
            json.dump({"copyOnSelect": False}, f)
        with open(broken, "w", encoding="utf-8") as f:
            f.write('{ "copyOnSelect": true, trailing, }')
        self.assertTrue(windows_terminal_copy_on_select([on]))
        self.assertFalse(windows_terminal_copy_on_select([off]))
        self.assertTrue(windows_terminal_copy_on_select([broken]))
        self.assertFalse(windows_terminal_copy_on_select([os.path.join(d, "missing.json")]))


class TestRawKeyEvents(unittest.TestCase):
    """The actual key events: terminal copy is Ctrl+Insert (extended key), never C with Ctrl."""

    def events(self, combo):
        cap = TextCapturer(clipboard_api=FakeClipboard())
        rec = mock.MagicMock()
        cap._user32 = rec
        cap.send_copy_keys(combo)
        return [(c.args[0], c.args[2]) for c in rec.keybd_event.call_args_list]

    def test_ctrl_insert_events(self):
        ev = self.events(COPY_CTRL_INSERT)
        self.assertEqual([vk for vk, _ in ev], [0x11, 0x2D, 0x2D, 0x11])
        self.assertTrue(ev[1][1] & 0x1)  # Insert sent as an extended key
        self.assertNotIn(0x43, [vk for vk, _ in ev])

    def test_simulate_copy_for_terminals_never_sends_c(self):
        cap = TextCapturer(clipboard_api=FakeClipboard())
        rec = mock.MagicMock()
        cap._user32 = rec
        cap.simulate_copy(is_terminal=True)
        downs = [c.args[0] for c in rec.keybd_event.call_args_list if not c.args[2] & 0x2]
        self.assertNotIn(0x43, downs)
        ups = [c.args[0] for c in rec.keybd_event.call_args_list if c.args[2] & 0x2]
        self.assertIn(0x54, ups)  # releases the T of Ctrl+Alt+T too

    def test_release_hotkey_keys_releases_only_held_modifiers_in_safe_order(self):
        cap = TextCapturer(clipboard_api=FakeClipboard())
        rec = mock.MagicMock()
        # Simulate Left Ctrl (0xA2) and Left Alt (0xA4) physically held, nothing else
        rec.GetAsyncKeyState.side_effect = lambda vk: 0x8000 if vk in (0xA2, 0xA4) else 0
        cap._user32 = rec
        cap.release_hotkey_keys()
        ups = [c.args[0] for c in rec.keybd_event.call_args_list if c.args[2] & 0x2]
        # Only LAlt then LCtrl released — never spurious RAlt/VK_MENU/R/T
        self.assertEqual(ups, [0xA4, 0xA2])

    def test_insert_and_replace_text_preserves_clipboard_and_sends_ctrl_v(self):
        cb = FakeClipboard({CF_UNICODETEXT: utf16z("original clipboard")})
        cap = TextCapturer(clipboard_api=cb)
        pasted = []
        cap.release_hotkey_keys = lambda: None

        def fake_paste():
            pasted.append(cap.get_clipboard_text())

        cap.send_paste_keys = fake_paste
        ok = cap.replace_selected_text("שלום עולם")
        self.assertTrue(ok)
        self.assertEqual(pasted, ["שלום עולם"])
        self.assertEqual(cb.data, {CF_UNICODETEXT: utf16z("original clipboard")})


class TestSpokenNotice(unittest.TestCase):
    def make(self, issue):
        engine = mock.MagicMock()
        engine.is_speaking.return_value = False
        capturer = mock.MagicMock()
        capturer.get_selected_text.return_value = ""
        capturer.last_capture_issue = issue
        svc = ReadAloudService(engine=engine, capturer=capturer, hotkey_mgr=mock.MagicMock(), feedback_beeps=False,
                               keyboard_language_fn=lambda: "en")
        return svc, engine

    def test_terminal_failure_is_announced_for_read_and_translate(self):
        for press in ("on_hotkey_pressed", "on_translate_pressed"):
            with self.subTest(press=press):
                svc, engine = self.make(CAPTURE_ISSUE_NOTHING_COPIED)
                getattr(svc, press)()
                engine.say_notice.assert_called_once_with(NOTICE_CANT_READ_SELECTION)
                engine.speak.assert_not_called()

    def test_empty_selection_in_normal_app_is_not_announced(self):
        svc, engine = self.make(None)
        svc.on_hotkey_pressed()
        engine.say_notice.assert_not_called()


if __name__ == "__main__":
    unittest.main()
