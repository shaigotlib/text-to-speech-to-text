import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from unittest import mock

from src.hotkey_manager import (
    MOD_ALT,
    MOD_CONTROL,
    MOD_SHIFT,
    VK_OEM_5,
    VK_OEM_102,
    VK_RETURN,
    VK_SPACE,
    vk_to_key_str,
)
from src.read_aloud_service import HOTKEY_ID_PAUSE, HOTKEY_ID_READ, ReadAloudService
from src.shortcut_config import (
    CONFIG_VERSION,
    DEFAULT_SHORTCUTS,
    SHORTCUTS_FILENAME,
    _cli,
    format_shortcut_display,
    load_shortcuts_config,
    merge_shortcuts_for_install,
    normalize_shortcut,
    parse_shortcut,
)


class TestShortcutConfig(unittest.TestCase):
    def test_parse_normalize_and_display(self):
        self.assertEqual(vk_to_key_str(VK_RETURN), "enter")
        self.assertEqual(normalize_shortcut("Alt + Ctrl + Enter"), "ctrl+alt+enter")
        self.assertEqual(normalize_shortcut("Control+Alt+Return"), "ctrl+alt+enter")
        self.assertEqual(format_shortcut_display("alt+ctrl+enter"), "Ctrl+Alt+Enter")
        self.assertEqual(parse_shortcut("ctrl+alt+enter"), (MOD_CONTROL | MOD_ALT, (VK_RETURN,)))
        self.assertEqual(parse_shortcut("ctrl+alt+space"), (MOD_CONTROL | MOD_ALT, (VK_SPACE,)))
        self.assertEqual(parse_shortcut("ctrl+alt+\\"), (MOD_CONTROL | MOD_ALT, (VK_OEM_5, VK_OEM_102)))
        self.assertEqual(parse_shortcut("ctrl+shift+r"), (MOD_CONTROL | MOD_SHIFT, (ord("R"),)))
        self.assertIsNone(parse_shortcut("ctrl+alt+notakey"))
        self.assertIsNone(parse_shortcut(""))

    def test_repo_default_file_matches_defaults(self):
        repo_cfg = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), SHORTCUTS_FILENAME)
        self.assertTrue(os.path.isfile(repo_cfg))
        with open(repo_cfg, encoding="utf-8") as f:
            data = json.load(f)
        self.assertEqual(data["version"], CONFIG_VERSION)
        self.assertEqual(data["shortcuts"], DEFAULT_SHORTCUTS)
        self.assertEqual(data["shortcuts"]["pause_resume"], "ctrl+alt+enter")

    def test_fresh_install_creates_config_with_ctrl_alt_enter(self):
        with tempfile.TemporaryDirectory() as td:
            target = os.path.join(td, SHORTCUTS_FILENAME)
            rep = merge_shortcuts_for_install(target)
            self.assertTrue(rep.created)
            self.assertTrue(rep.updated)
            self.assertEqual(rep.conflicts, [])
            self.assertTrue(os.path.isfile(target))
            loaded = load_shortcuts_config(target)
            self.assertEqual(loaded["pause_resume"], "ctrl+alt+enter")
            self.assertEqual(loaded, DEFAULT_SHORTCUTS)

    def test_reinstall_preserves_user_changes_and_only_adds_new_shortcuts(self):
        with tempfile.TemporaryDirectory() as td:
            target = os.path.join(td, SHORTCUTS_FILENAME)
            # Existing install: user customized 'read', and is missing newly added 'navigate_links'
            existing = {
                "version": 1,
                "shortcuts": {k: v for k, v in DEFAULT_SHORTCUTS.items() if k != "navigate_links"},
            }
            existing["shortcuts"]["read"] = "ctrl+alt+q"
            with open(target, "w", encoding="utf-8") as f:
                json.dump(existing, f)

            rep = merge_shortcuts_for_install(target)
            self.assertFalse(rep.created)
            self.assertTrue(rep.updated)
            self.assertEqual(rep.conflicts, [])
            self.assertEqual(rep.added, [("navigate_links", "ctrl+alt+n")])

            loaded = load_shortcuts_config(target)
            self.assertEqual(loaded["read"], "ctrl+alt+q")  # preserved!
            self.assertEqual(loaded["navigate_links"], "ctrl+alt+n")  # newly added!

    def test_reinstall_migrates_old_space_default_to_enter_with_note(self):
        with tempfile.TemporaryDirectory() as td:
            target = os.path.join(td, SHORTCUTS_FILENAME)
            existing = {"version": 1, "shortcuts": dict(DEFAULT_SHORTCUTS)}
            existing["shortcuts"]["pause_resume"] = "ctrl+alt+space"
            with open(target, "w", encoding="utf-8") as f:
                json.dump(existing, f)

            rep = merge_shortcuts_for_install(target)
            self.assertFalse(rep.created)
            self.assertTrue(rep.updated)
            self.assertEqual(rep.conflicts, [])
            self.assertEqual(rep.migrated, [("pause_resume", "ctrl+alt+space", "ctrl+alt+enter")])
            self.assertEqual(load_shortcuts_config(target)["pause_resume"], "ctrl+alt+enter")

    def test_reinstall_keeps_custom_pause_shortcut_unchanged(self):
        with tempfile.TemporaryDirectory() as td:
            target = os.path.join(td, SHORTCUTS_FILENAME)
            existing = {"version": 1, "shortcuts": dict(DEFAULT_SHORTCUTS)}
            existing["shortcuts"]["pause_resume"] = "ctrl+alt+p"
            with open(target, "w", encoding="utf-8") as f:
                json.dump(existing, f)

            rep = merge_shortcuts_for_install(target)
            self.assertEqual(rep.migrated, [])
            self.assertEqual(rep.conflicts, [])
            self.assertEqual(rep.preserved_custom, [("pause_resume", "ctrl+alt+p")])
            self.assertEqual(load_shortcuts_config(target)["pause_resume"], "ctrl+alt+p")

    def test_reinstall_reports_conflict_when_migrated_shortcut_taken_by_user(self):
        with tempfile.TemporaryDirectory() as td:
            target = os.path.join(td, SHORTCUTS_FILENAME)
            existing = {"version": 1, "shortcuts": dict(DEFAULT_SHORTCUTS)}
            existing["shortcuts"]["pause_resume"] = "ctrl+alt+space"
            existing["shortcuts"]["read"] = "alt+ctrl+enter"  # user took ctrl+alt+enter!
            with open(target, "w", encoding="utf-8") as f:
                json.dump(existing, f)

            rep = merge_shortcuts_for_install(target)
            self.assertEqual(rep.migrated, [])
            self.assertEqual(len(rep.conflicts), 1)
            self.assertIn("pause_resume", rep.conflicts[0])
            self.assertIn("read", rep.conflicts[0])
            # Neither user shortcut was overwritten
            loaded = load_shortcuts_config(target)
            self.assertEqual(loaded["read"], "ctrl+alt+enter")
            self.assertEqual(loaded["pause_resume"], "ctrl+alt+space")

    def test_reinstall_reports_conflict_when_new_shortcut_collides_with_user_custom(self):
        with tempfile.TemporaryDirectory() as td:
            target = os.path.join(td, SHORTCUTS_FILENAME)
            existing = {
                "version": 1,
                "shortcuts": {k: v for k, v in DEFAULT_SHORTCUTS.items() if k != "navigate_links"},
            }
            existing["shortcuts"]["read"] = "ctrl+alt+n"  # collides with new shortcut 'navigate_links'!
            with open(target, "w", encoding="utf-8") as f:
                json.dump(existing, f)

            rep = merge_shortcuts_for_install(target)
            self.assertEqual(rep.added, [])
            self.assertEqual(len(rep.conflicts), 1)
            self.assertIn("navigate_links", rep.conflicts[0])
            self.assertIn("read", rep.conflicts[0])
            with open(target, encoding="utf-8") as f:
                raw = json.load(f)
            self.assertEqual(raw["shortcuts"]["read"], "ctrl+alt+n")
            self.assertNotIn("navigate_links", raw["shortcuts"])

    def test_service_registers_default_enter_and_custom_config_shortcuts(self):
        hk_default = mock.MagicMock()
        svc_default = ReadAloudService(
            engine=mock.MagicMock(),
            capturer=mock.MagicMock(),
            hotkey_mgr=hk_default,
            feedback_beeps=False,
        )
        svc_default._register_base_hotkeys()
        pause_calls = [c for c in hk_default.add_hotkey.call_args_list if c.kwargs["hotkey_id"] == HOTKEY_ID_PAUSE]
        self.assertEqual(len(pause_calls), 1)
        self.assertEqual(pause_calls[0].kwargs["modifiers"], MOD_CONTROL | MOD_ALT)
        self.assertEqual(pause_calls[0].kwargs["vk_code"], VK_RETURN)

        # Custom spech-to-text.cng overrides read & pause_resume
        with tempfile.TemporaryDirectory() as td:
            cfg_path = os.path.join(td, SHORTCUTS_FILENAME)
            custom = {"version": 2, "shortcuts": dict(DEFAULT_SHORTCUTS)}
            custom["shortcuts"]["read"] = "ctrl+shift+r"
            custom["shortcuts"]["pause_resume"] = "ctrl+alt+p"
            with open(cfg_path, "w", encoding="utf-8") as f:
                json.dump(custom, f)

            hk_custom = mock.MagicMock()
            svc_custom = ReadAloudService(
                engine=mock.MagicMock(),
                capturer=mock.MagicMock(),
                hotkey_mgr=hk_custom,
                feedback_beeps=False,
                shortcuts_path=cfg_path,
            )
            svc_custom._register_base_hotkeys()
            read_call = next(c for c in hk_custom.add_hotkey.call_args_list if c.kwargs["hotkey_id"] == HOTKEY_ID_READ)
            pause_call = next(c for c in hk_custom.add_hotkey.call_args_list if c.kwargs["hotkey_id"] == HOTKEY_ID_PAUSE)
            self.assertEqual(read_call.kwargs["modifiers"], MOD_CONTROL | MOD_SHIFT)
            self.assertEqual(read_call.kwargs["vk_code"], ord("R"))
            self.assertEqual(pause_call.kwargs["modifiers"], MOD_CONTROL | MOD_ALT)
            self.assertEqual(pause_call.kwargs["vk_code"], ord("P"))

    def test_cli_reports_notes_and_conflicts(self):
        with tempfile.TemporaryDirectory() as td:
            target = os.path.join(td, SHORTCUTS_FILENAME)
            existing = {"version": 1, "shortcuts": dict(DEFAULT_SHORTCUTS)}
            existing["shortcuts"]["pause_resume"] = "ctrl+alt+space"
            with open(target, "w", encoding="utf-8") as f:
                json.dump(existing, f)
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = _cli(["install", "--target", target])
            self.assertEqual(rc, 0)
            out = buf.getvalue()
            self.assertIn("[NOTE]", out)
            self.assertIn("Ctrl+Alt+Space", out)
            self.assertIn("Ctrl+Alt+Enter", out)


if __name__ == "__main__":
    unittest.main()
