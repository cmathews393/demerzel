#!/usr/bin/env python3
"""Demerzel mode handling: Guided, Pair and Ask.

Mode resolution, highest priority first:
  1. Per-session override set with `/demerzel:mode <name>`
     (stored at $CLAUDE_PLUGIN_DATA/sessions/<session_id>).
  2. The plugin's `mode` user config option ($CLAUDE_PLUGIN_OPTION_MODE, set via /config).
  3. DEFAULT_MODE.

Subcommands:
  session-start          SessionStart hook: inject the active mode's guidelines.
  prompt                 UserPromptSubmit hook: inject a one-line mode reminder.
  guard                  PreToolUse hook: deny file edits in Ask mode.
  set <mode> [session]   Set the session override and print the new guidelines.
  show [session]         Print the active mode's guidelines.

Hook subcommands read the hook payload (JSON) from stdin.
"""
import json
import os
import re
import sys
import time
from pathlib import Path

MODES = ("guided", "pair", "ask")
DEFAULT_MODE = "guided"
ALIASES = {"guide": "guided"}
STALE_SECONDS = 30 * 24 * 3600

PLUGIN_ROOT = Path(os.environ.get("CLAUDE_PLUGIN_ROOT") or Path(__file__).resolve().parent.parent)
MODES_DIR = PLUGIN_ROOT / "modes"
DATA_DIR = Path(os.environ.get("CLAUDE_PLUGIN_DATA") or Path.home() / ".claude" / "plugins" / "data" / "demerzel")
SESSIONS_DIR = DATA_DIR / "sessions"

# Tools that write files directly. Bash can't be reliably classified, so Ask
# mode relies on the injected guidelines for it.
EDIT_TOOLS = {"Edit", "MultiEdit", "Write", "NotebookEdit"}


def normalize(name):
    name = (name or "").strip().lower()
    name = ALIASES.get(name, name)
    return name if name in MODES else None


def safe_session_id(session_id):
    # Session ids become file names; reject anything path-like.
    if session_id and re.fullmatch(r"[A-Za-z0-9_-]{1,128}", session_id):
        return session_id
    return None


def session_file(session_id):
    sid = safe_session_id(session_id)
    return SESSIONS_DIR / sid if sid else None


def resolve(session_id):
    """Return (mode, source)."""
    path = session_file(session_id)
    if path and path.is_file():
        mode = normalize(path.read_text())
        if mode:
            return mode, "session"
    mode = normalize(os.environ.get("CLAUDE_PLUGIN_OPTION_MODE"))
    if mode:
        return mode, "config"
    return DEFAULT_MODE, "default"


def guidelines(mode):
    text = (MODES_DIR / f"{mode}.md").read_text()
    # Drop YAML frontmatter; it's metadata for humans and tooling, not Claude.
    if text.startswith("---\n"):
        end = text.find("\n---\n", 4)
        if end != -1:
            text = text[end + 5:]
    return text.strip()


def describe(mode, source):
    others = ", ".join(m for m in MODES if m != mode)
    origin = {
        "session": "set for this session with /demerzel:mode",
        "config": "the plugin's configured default",
        "default": "the built-in default",
    }[source]
    return (
        f"<demerzel-mode name=\"{mode}\">\n"
        f"The active demerzel mode is **{mode}** ({origin}). Follow these guidelines for "
        f"all work in this session until the mode changes. The user can switch with "
        f"`/demerzel:mode <{'|'.join(MODES)}>` (other modes: {others}).\n\n"
        f"{guidelines(mode)}\n"
        f"</demerzel-mode>"
    )


def read_payload():
    try:
        return json.load(sys.stdin)
    except (json.JSONDecodeError, ValueError):
        return {}


def prune_stale():
    if not SESSIONS_DIR.is_dir():
        return
    cutoff = time.time() - STALE_SECONDS
    for f in SESSIONS_DIR.iterdir():
        try:
            if f.is_file() and f.stat().st_mtime < cutoff:
                f.unlink()
        except OSError:
            pass


def emit_context(event, text):
    json.dump({"hookSpecificOutput": {"hookEventName": event, "additionalContext": text}}, sys.stdout)


def cmd_session_start():
    payload = read_payload()
    prune_stale()
    mode, source = resolve(payload.get("session_id"))
    emit_context("SessionStart", describe(mode, source))


def cmd_prompt():
    payload = read_payload()
    mode, _ = resolve(payload.get("session_id"))
    emit_context("UserPromptSubmit", f"[demerzel mode: {mode}]")


def cmd_guard():
    payload = read_payload()
    if payload.get("tool_name") not in EDIT_TOOLS:
        return
    mode, _ = resolve(payload.get("session_id"))
    if mode != "ask":
        return
    json.dump({
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": (
                "demerzel is in Ask mode, which is reference-only and never edits files. "
                "Describe the change instead, or ask the user to switch modes with "
                "`/demerzel:mode pair` or `/demerzel:mode guided`."
            ),
        }
    }, sys.stdout)


def cmd_set(args):
    if not args:
        print(f"Usage: mode.py set <{'|'.join(MODES)}> [session_id]", file=sys.stderr)
        return 1
    mode = normalize(args[0])
    if not mode:
        print(f"Unknown mode '{args[0]}'. Choose one of: {', '.join(MODES)}.", file=sys.stderr)
        return 1
    path = session_file(args[1] if len(args) > 1 else None)
    if not path:
        print("No valid session id; cannot store a per-session mode.", file=sys.stderr)
        return 1
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(mode + "\n")
    print(describe(mode, "session"))
    return 0


def cmd_show(args):
    mode, source = resolve(args[0] if args else None)
    print(describe(mode, source))
    return 0


def main(argv):
    if not argv:
        print(__doc__, file=sys.stderr)
        return 1
    cmd, args = argv[0], argv[1:]
    hooks = {"session-start": cmd_session_start, "prompt": cmd_prompt, "guard": cmd_guard}
    if cmd in hooks:
        try:
            hooks[cmd]()
        except Exception as exc:  # A broken hook must never wedge the session.
            print(f"demerzel mode hook error: {exc}", file=sys.stderr)
        return 0
    if cmd == "set":
        return cmd_set(args)
    if cmd == "show":
        return cmd_show(args)
    print(f"Unknown subcommand '{cmd}'.\n{__doc__}", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
