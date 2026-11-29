"""Optional personal settings: API keys and a contact address, set once with `refmark setup`.

They are kept only on this computer, in a file only the current user can read, and are never printed, logged or
written into a report. Environment variables (OPENALEX_API_KEY, SEMANTIC_SCHOLAR_API_KEY, REFMARK_MAILTO) take
precedence over the file.
"""
from __future__ import annotations

import json
import os
import re
import sys
from pathlib import Path

SETTINGS = {
    "openalex_key": ("OPENALEX_API_KEY", "OpenAlex API key",
                     "free; gives you your own daily budget: https://help.openalex.org/api/authentication/"),
    "s2_key": ("SEMANTIC_SCHOLAR_API_KEY", "Semantic Scholar API key",
               "free; adds Semantic Scholar as a source: https://www.semanticscholar.org/product/api"),
    "mailto": ("REFMARK_MAILTO", "Contact e-mail for Crossref",
               "optional; sent to Crossref with each request, for their faster 'polite pool'"),
}


def config_path() -> Path:
    if sys.platform == "win32" and os.environ.get("APPDATA"):
        base = Path(os.environ["APPDATA"])
    else:
        base = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    return base / "refmark" / "config.json"


def _read_file() -> dict:
    try:
        data = json.loads(config_path().read_text("utf-8"))
    except FileNotFoundError:
        return {}
    except (OSError, ValueError):
        print(f"refmark: note: {config_path()} could not be read; saved keys are not used "
              "(run 'refmark setup' to write it again)", file=sys.stderr)
        return {}
    return {k: v for k, v in data.items() if k in SETTINGS and isinstance(v, str)} if isinstance(data, dict) else {}


def load() -> dict:
    """The settings in effect: environment first, then the file."""
    stored = _read_file()
    out = {}
    for k, (env, label, _) in SETTINGS.items():
        value = (os.environ.get(env) or stored.get(k) or "").strip()
        if value and not valid(k, value):
            print(f"refmark: note: the {label} is not valid (spaces or line breaks?); it is not used", file=sys.stderr)
            value = ""
        out[k] = value or None
    return out


def valid(name: str, value: str) -> bool:
    if name == "mailto":
        return re.fullmatch(r"[^@\s<>\"']{1,64}@[A-Za-z0-9.-]{1,190}\.[A-Za-z]{2,24}", value) is not None
    return re.fullmatch(r"[A-Za-z0-9._~+/=-]{8,200}", value) is not None  # no spaces or control characters


def save(values: dict) -> Path:
    """Write the settings readable by this user only (0600 in a 0700 folder), replacing the file atomically."""
    path = config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.is_file() and not path.is_symlink():
        try:
            json.loads(path.read_text("utf-8"))
        except (OSError, ValueError):
            os.replace(path, path.with_name("config.json.bad"))  # keep what could not be read, for the user
    try:
        os.chmod(path.parent, 0o700)
    except OSError:
        pass
    tmp = path.with_name(f".config.{os.getpid()}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | getattr(os, "O_NOFOLLOW", 0), 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        json.dump({k: v for k, v in values.items() if v}, f, indent=2)
    os.replace(tmp, path)
    return path


def setup(ask=input, ask_secret=None) -> int:
    """Interactive: ask for each setting. Enter keeps the current value, '-' removes it. Keys are typed hidden."""
    import getpass
    ask_secret = ask_secret or getpass.getpass
    stored = _read_file()
    print("refmark setup: every setting is optional; refmark works without any of them.")
    print(f"They are saved only on this computer, readable by you alone: {config_path()}")
    print("Press Enter to keep the current value, or type - to remove it.\n")
    for name, (env, label, why) in SETTINGS.items():
        state = "set" if stored.get(name) else "not set"
        print(f"{label} ({why}). Currently: {state}.")
        if os.environ.get(env):
            print(f"  note: {env} is set in your environment and takes precedence over this file.")
        while True:
            try:
                value = (ask_secret if name != "mailto" else ask)(f"  {label}: ").strip()
            except (EOFError, KeyboardInterrupt):
                print("\nrefmark setup: cancelled, nothing changed.")
                return 130
            if value == "":
                break
            if value == "-":
                stored.pop(name, None)
                break
            if valid(name, value):
                stored[name] = value
                break
            print("  that is not an e-mail address; try again, or press Enter to skip." if name == "mailto" else
                  "  a key is 8 to 200 letters, digits or -_.~+/= with no spaces; try again, or press Enter to skip.")
        print()
    path = save(stored)
    print(f"saved: {path}")
    for name, (_, label, _) in SETTINGS.items():
        print(f"  {label}: {'set' if stored.get(name) else 'not set'}")
    return 0
