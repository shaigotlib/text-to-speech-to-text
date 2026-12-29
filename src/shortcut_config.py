"""Keyboard shortcut configuration loader and installer-safe migration engine (`spech-to-text.cng`).

Runtime:
- Reads JSON shortcuts from `spech-to-text.cng` (next to `main.pyw` / `%LOCALAPPDATA%\\ReadAloudTTS\\spech-to-text.cng`,
  or the path in `READ_ALOUD_SHORTCUTS_CONFIG`), falling back to built-in defaults for any missing or invalid entry.

Installation / Upgrade (`python -m src.shortcut_config install --target <path>`):
- Fresh install: creates `spech-to-text.cng` with all default shortcuts.
- Re-install over an existing `spech-to-text.cng`:
  1. Preserves all user customizations (never overrides them).
  2. Adds newly introduced shortcuts (reporting a clear conflict message if a new shortcut's
     default collides with a user-customized shortcut).
  3. Applies version shortcut migrations (such as `pause_resume`: `ctrl+alt+space` -> `ctrl+alt+enter`)
     ONLY when the existing config still uses the previous default AND the new default is free,
     presenting a clear note to the user during installation.
  4. If the user already replaced the migrated shortcut with their own custom binding, leaves it
     untouched with no change.
"""

import argparse
import json
import logging
import os
import shutil
import sys
import tempfile
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Tuple

from src.hotkey_manager import (
    MOD_ALT,
    MOD_CONTROL,
    MOD_SHIFT,
    MOD_WIN,
    VK_DOWN,
    VK_LEFT,
    VK_OEM_5,
    VK_OEM_102,
    VK_RETURN,
    VK_RIGHT,
    VK_SPACE,
    VK_UP,
)

SHORTCUTS_FILENAME = "spech-to-text.cng"
SHORTCUTS_ENV = "READ_ALOUD_SHORTCUTS_CONFIG"
CONFIG_VERSION = 2

DEFAULT_SHORTCUTS: Dict[str, str] = {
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
    "toggle_passthrough": "ctrl+alt+\\",
}

SHORTCUT_DESCRIPTIONS: Dict[str, str] = {
    "read": "Read selected text / unselectable element / image aloud (or stop speech)",
    "translate": "Translate and read into keyboard language (or stop speech)",
    "describe_window": "Describe focused window at a high level in numbered sections",
    "voice_listen": "Start / stop continuous offline voice listening and dictation",
    "navigate_links": "Walk and click visible URI links in focused browser",
    "pause_resume": "Pause / resume ongoing speech",
    "speed_up": "Increase speech speed (+1)",
    "speed_down": "Decrease speech speed (-1)",
    "skip_forward": "Skip forward 1 word / next link / browser Go Forward",
    "skip_backward": "Move back 1 word / previous link / browser Go Back",
    "toggle_passthrough": "Toggle shortcut passthrough mode",
}

# Historical default shortcut updates across versions:
# action -> (tuple_of_old_normalized_defaults, new_default)
SHORTCUT_MIGRATIONS: Dict[str, Tuple[Tuple[str, ...], str]] = {
    "pause_resume": (("ctrl+alt+space",), "ctrl+alt+enter"),
}

_MODIFIER_MAP: Dict[str, Tuple[str, int]] = {
    "ctrl": ("ctrl", MOD_CONTROL),
    "control": ("ctrl", MOD_CONTROL),
    "alt": ("alt", MOD_ALT),
    "shift": ("shift", MOD_SHIFT),
    "win": ("win", MOD_WIN),
    "windows": ("win", MOD_WIN),
}

_MODIFIER_ORDER = ("ctrl", "alt", "shift", "win")

_NAMED_KEYS: Dict[str, Tuple[str, Tuple[int, ...]]] = {
    "enter": ("enter", (VK_RETURN,)),
    "return": ("enter", (VK_RETURN,)),
    "space": ("space", (VK_SPACE,)),
    "spacebar": ("space", (VK_SPACE,)),
    "up": ("up", (VK_UP,)),
    "down": ("down", (VK_DOWN,)),
    "left": ("left", (VK_LEFT,)),
    "right": ("right", (VK_RIGHT,)),
    "\\": ("\\", (VK_OEM_5, VK_OEM_102)),
    "backslash": ("\\", (VK_OEM_5, VK_OEM_102)),
    "tab": ("tab", (0x09,)),
    "esc": ("esc", (0x1B,)),
    "escape": ("esc", (0x1B,)),
    "backspace": ("backspace", (0x08,)),
    "delete": ("delete", (0x2E,)),
    "del": ("delete", (0x2E,)),
    "insert": ("insert", (0x2D,)),
    "ins": ("insert", (0x2D,)),
    "home": ("home", (0x24,)),
    "end": ("end", (0x23,)),
    "pageup": ("pageup", (0x21,)),
    "pgup": ("pageup", (0x21,)),
    "pagedown": ("pagedown", (0x22,)),
    "pgdn": ("pagedown", (0x22,)),
    "-": ("-", (0xBD,)),
    "minus": ("-", (0xBD,)),
    "=": ("=", (0xBB,)),
    "equals": ("=", (0xBB,)),
    "[": ("[", (0xDB,)),
    "]": ("]", (0xDD,)),
    ";": (";", (0xBA,)),
    "'": ("'", (0xDE,)),
    ",": (",", (0xBC,)),
    ".": (".", (0xBE,)),
    "/": ("/", (0xBF,)),
    "`": ("`", (0xC0,)),
}
for _fn in range(1, 13):
    _NAMED_KEYS[f"f{_fn}"] = (f"f{_fn}", (0x6F + _fn,))


def parse_shortcut(combo: str) -> Optional[Tuple[int, Tuple[int, ...]]]:
    """Parse a shortcut string like ``'ctrl+alt+enter'`` or ``'alt+ctrl+\\'`` into
    ``(modifiers_bitmask, (vk_code, ...))``. Returns ``None`` if invalid."""
    if not isinstance(combo, str) or not combo.strip():
        return None
    parts = [p.strip().lower() for p in combo.split("+") if p.strip()]
    if not parts:
        return None
    mods = 0
    key_token: Optional[str] = None
    for tok in parts:
        if tok in _MODIFIER_MAP:
            mods |= _MODIFIER_MAP[tok][1]
        elif key_token is None:
            key_token = tok
        else:
            return None  # more than one non-modifier key
    if not key_token:
        return None
    if key_token in _NAMED_KEYS:
        return mods, _NAMED_KEYS[key_token][1]
    if len(key_token) == 1 and ("a" <= key_token <= "z" or "0" <= key_token <= "9"):
        return mods, (ord(key_token.upper()),)
    return None


def normalize_shortcut(combo: str) -> str:
    """Return canonical lowercase shortcut string (e.g., ``'Alt + Ctrl + Return'`` -> ``'ctrl+alt+enter'``),
    or ``''`` if ``combo`` is not a valid shortcut."""
    if not isinstance(combo, str) or not combo.strip():
        return ""
    parts = [p.strip().lower() for p in combo.split("+") if p.strip()]
    if not parts:
        return ""
    mods_present = set()
    key_norm: Optional[str] = None
    for tok in parts:
        if tok in _MODIFIER_MAP:
            mods_present.add(_MODIFIER_MAP[tok][0])
        elif key_norm is None:
            if tok in _NAMED_KEYS:
                key_norm = _NAMED_KEYS[tok][0]
            elif len(tok) == 1 and ("a" <= tok <= "z" or "0" <= tok <= "9"):
                key_norm = tok
            else:
                return ""
        else:
            return ""
    if not key_norm:
        return ""
    ordered_mods = [m for m in _MODIFIER_ORDER if m in mods_present]
    return "+".join(ordered_mods + [key_norm])


def format_shortcut_display(combo: str) -> str:
    """Format a normalized shortcut like ``'ctrl+alt+enter'`` into ``'Ctrl+Alt+Enter'``."""
    norm = normalize_shortcut(combo) or (combo or "").strip()
    if not norm:
        return ""
    labels = {
        "ctrl": "Ctrl",
        "alt": "Alt",
        "shift": "Shift",
        "win": "Win",
        "enter": "Enter",
        "space": "Space",
        "up": "Up",
        "down": "Down",
        "left": "Left",
        "right": "Right",
        "esc": "Esc",
        "tab": "Tab",
        "backspace": "Backspace",
        "delete": "Delete",
        "insert": "Insert",
        "home": "Home",
        "end": "End",
        "pageup": "PageUp",
        "pagedown": "PageDown",
        "\\": "\\",
    }
    out = []
    for p in norm.split("+"):
        out.append(labels.get(p, p.upper() if len(p) == 1 or p.startswith("f") else p.capitalize()))
    return "+".join(out)


def default_config_payload(shortcuts: Optional[Dict[str, str]] = None) -> dict:
    return {
        "version": CONFIG_VERSION,
        "shortcuts": dict(shortcuts if shortcuts is not None else DEFAULT_SHORTCUTS),
    }


def shortcuts_config_path() -> str:
    """Resolve the active `spech-to-text.cng` path."""
    override = os.environ.get(SHORTCUTS_ENV)
    if override:
        return override
    # Next to main.pyw (deployed %LOCALAPPDATA%\ReadAloudTTS or source repo root)
    app_root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    candidate = os.path.join(app_root, SHORTCUTS_FILENAME)
    if os.path.isfile(candidate):
        return candidate
    base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
    installed_candidate = os.path.join(base, "ReadAloudTTS", SHORTCUTS_FILENAME)
    if os.path.isfile(installed_candidate):
        return installed_candidate
    return candidate


def load_shortcuts_config(path: str = "") -> Dict[str, str]:
    """Load configured shortcuts from `spech-to-text.cng`, falling back to built-in defaults
    for any missing or invalid shortcut entries."""
    merged = dict(DEFAULT_SHORTCUTS)
    cfg_path = path or shortcuts_config_path()
    try:
        with open(cfg_path, encoding="utf-8") as f:
            raw = json.load(f)
    except FileNotFoundError:
        return merged
    except Exception as e:
        logging.warning(f"Ignoring unreadable shortcuts config {cfg_path}: {e!r}")
        return merged

    if not isinstance(raw, dict):
        logging.warning(f"Ignoring shortcuts config {cfg_path}: expected a JSON object.")
        return merged

    block = raw.get("shortcuts") if isinstance(raw.get("shortcuts"), dict) else raw
    for action, default_combo in DEFAULT_SHORTCUTS.items():
        if action not in block:
            continue
        val = block[action]
        if isinstance(val, str) and parse_shortcut(val) is not None:
            merged[action] = normalize_shortcut(val)
        else:
            logging.warning(
                f"Invalid shortcut {val!r} for '{action}' in {cfg_path}; using default '{default_combo}'."
            )
    return merged


@dataclass
class MergeReport:
    target_path: str
    created: bool = False
    updated: bool = False
    added: List[Tuple[str, str]] = field(default_factory=list)
    migrated: List[Tuple[str, str, str]] = field(default_factory=list)
    preserved_custom: List[Tuple[str, str]] = field(default_factory=list)
    conflicts: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)


def _atomic_write_json(path: str, payload: dict) -> None:
    parent = os.path.dirname(os.path.abspath(path))
    os.makedirs(parent, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix="shortcuts_", suffix=".tmp", dir=parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2, ensure_ascii=False)
            f.write("\n")
        os.replace(tmp, path)
    except Exception:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


def merge_shortcuts_for_install(
    target_path: str,
    defaults: Optional[Dict[str, str]] = None,
    migrations: Optional[Dict[str, Tuple[Tuple[str, ...], str]]] = None,
) -> MergeReport:
    """Create or safely merge `spech-to-text.cng` during installation/upgrade:
    - Creates defaults if file does not exist.
    - Never overrides user-customized shortcuts.
    - Migrates version-updated default shortcuts ONLY if the user still had the previous default
      AND the new default is not already taken by another shortcut (otherwise reports a conflict).
    - Adds newly added shortcuts (reporting a conflict without overwriting if the new shortcut's
      default collides with a user-customized shortcut).
    - Reports any duplicate shortcut conflicts across the resulting configuration."""
    defs = dict(DEFAULT_SHORTCUTS if defaults is None else defaults)
    migs = dict(SHORTCUT_MIGRATIONS if migrations is None else migrations)
    report = MergeReport(target_path=target_path)

    if not os.path.isfile(target_path):
        _atomic_write_json(target_path, default_config_payload(defs))
        report.created = True
        report.updated = True
        return report

    try:
        with open(target_path, encoding="utf-8") as f:
            raw = json.load(f)
        if not isinstance(raw, dict):
            raise ValueError("top-level JSON must be an object")
    except Exception as e:
        backup = target_path + ".bak"
        try:
            shutil.copy2(target_path, backup)
        except Exception:
            pass
        report.warnings.append(
            f"Existing {SHORTCUTS_FILENAME} was unreadable ({e}); backed up to {backup} and wrote defaults."
        )
        _atomic_write_json(target_path, default_config_payload(defs))
        report.created = True
        report.updated = True
        return report

    if isinstance(raw.get("shortcuts"), dict):
        payload = dict(raw)
        shortcuts: Dict[str, str] = dict(raw["shortcuts"])
    else:
        payload = {"version": raw.get("version", 1)}
        shortcuts = {k: v for k, v in raw.items() if k != "version" and isinstance(v, str)}

    def _owner_of(combo_norm: str, exclude_action: str = "") -> Optional[str]:
        if not combo_norm:
            return None
        for act, val in shortcuts.items():
            if act == exclude_action:
                continue
            if normalize_shortcut(val) == combo_norm:
                return act
        return None

    # 1. Apply version shortcut migrations (e.g., pause_resume: ctrl+alt+space -> ctrl+alt+enter)
    for action, (old_defaults, new_default) in migs.items():
        if action not in shortcuts:
            continue
        cur_raw = shortcuts[action]
        cur_norm = normalize_shortcut(cur_raw)
        old_norms = {normalize_shortcut(o) for o in old_defaults if normalize_shortcut(o)}
        new_norm = normalize_shortcut(new_default)
        if cur_norm in old_norms:
            conflict_owner = _owner_of(new_norm, exclude_action=action)
            if conflict_owner is not None:
                report.conflicts.append(
                    f"Shortcut update conflict for '{action}': this version updates the default from "
                    f"'{format_shortcut_display(cur_raw)}' to '{format_shortcut_display(new_default)}', "
                    f"but '{format_shortcut_display(new_default)}' is already assigned to '{conflict_owner}'. "
                    f"Kept your existing configuration; please resolve in {target_path}."
                )
            else:
                shortcuts[action] = new_default
                report.migrated.append((action, cur_raw, new_default))
                report.updated = True
        elif cur_norm != new_norm:
            # User already replaced the updated shortcut with a custom value -> leave untouched!
            report.preserved_custom.append((action, cur_raw))

    # 2. Add any new shortcuts missing from the existing file
    for action, default_combo in defs.items():
        if action in shortcuts:
            continue
        def_norm = normalize_shortcut(default_combo)
        conflict_owner = _owner_of(def_norm)
        if conflict_owner is not None:
            report.conflicts.append(
                f"New shortcut conflict for '{action}': default '{format_shortcut_display(default_combo)}' "
                f"conflicts with your customized shortcut for '{conflict_owner}'. "
                f"Your shortcut for '{conflict_owner}' was preserved; please assign a free shortcut for "
                f"'{action}' in {target_path}."
            )
            continue
        shortcuts[action] = default_combo
        report.added.append((action, default_combo))
        report.updated = True

    # 3. Detect any duplicate shortcuts already present in the file
    seen_combos: Dict[str, str] = {}
    for action, val in shortcuts.items():
        cnorm = normalize_shortcut(val)
        if not cnorm:
            report.warnings.append(
                f"Shortcut '{action}' has an invalid value {val!r} in {target_path}; runtime will use default."
            )
            continue
        if cnorm in seen_combos:
            other = seen_combos[cnorm]
            report.conflicts.append(
                f"Duplicate shortcut conflict: both '{other}' and '{action}' are assigned to "
                f"'{format_shortcut_display(val)}' in {target_path}. Please assign unique shortcuts."
            )
        else:
            seen_combos[cnorm] = action

    if report.updated or payload.get("version") != CONFIG_VERSION:
        payload["version"] = CONFIG_VERSION
        payload["shortcuts"] = shortcuts
        _atomic_write_json(target_path, payload)
        report.updated = True

    return report


def _cli(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Manage spech-to-text.cng keyboard shortcuts.")
    sub = parser.add_subparsers(dest="cmd", required=True)
    p_inst = sub.add_parser("install", help="Create or safely merge spech-to-text.cng during installation.")
    p_inst.add_argument("--target", required=True, help="Destination path for spech-to-text.cng")
    p_inst.add_argument("--json", action="store_true", help="Emit machine-readable JSON report")
    args = parser.parse_args(argv)

    if args.cmd == "install":
        rep = merge_shortcuts_for_install(args.target)
        if args.json:
            print(
                json.dumps(
                    {
                        "target_path": rep.target_path,
                        "created": rep.created,
                        "updated": rep.updated,
                        "added": rep.added,
                        "migrated": rep.migrated,
                        "preserved_custom": rep.preserved_custom,
                        "conflicts": rep.conflicts,
                        "warnings": rep.warnings,
                    },
                    ensure_ascii=False,
                )
            )
            return 0
        if rep.created:
            print(f"[OK] Created keyboard shortcuts config: {rep.target_path}")
        else:
            print(f"[OK] Existing keyboard shortcuts config preserved: {rep.target_path}")
        for action, old_c, new_c in rep.migrated:
            print(
                f"[NOTE] Shortcut updated in this version: '{action}' changed from "
                f"'{format_shortcut_display(old_c)}' to '{format_shortcut_display(new_c)}'."
            )
        for action, user_c in rep.preserved_custom:
            print(
                f"[NOTE] Custom shortcut preserved: '{action}' kept as your custom setting "
                f"'{format_shortcut_display(user_c)}' (not changed to new default)."
            )
        for action, new_c in rep.added:
            print(
                f"[NOTE] Added new shortcut: '{action}' = '{format_shortcut_display(new_c)}'."
            )
        for w in rep.warnings:
            print(f"[WARNING] {w}")
        for c in rep.conflicts:
            print(f"[CONFLICT] {c}")
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(_cli())
