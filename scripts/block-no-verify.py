#!/usr/bin/env python3
"""PreToolUse hook: block `git commit --no-verify` (and its `-n` short form).

Reads the hook payload from stdin. If the Bash command contains a git commit
that skips hooks, emits a "deny" decision so Claude has to fix the underlying
hook failure instead of bypassing it.
"""
import json
import os
import re
import shlex
import sys

SEPARATORS = {"&&", "||", ";", "|", "&", "|&", ";;", "(", ")", "\n"}
SHELLS = {"sh", "bash", "zsh", "dash", "ksh", "fish"}

# git global options that consume the following token
GIT_GLOBAL_WITH_ARG = {"-C", "-c", "--git-dir", "--work-tree", "--namespace",
                       "--exec-path", "--super-prefix", "--config-env"}
# `git commit` short options that take an argument (rest of cluster is the value)
COMMIT_SHORT_WITH_ARG = set("mFcCt")
# `git commit` long options that take a separate argument
COMMIT_LONG_WITH_ARG = {"--message", "--file", "--author", "--date", "--template",
                        "--reuse-message", "--reedit-message", "--fixup", "--squash",
                        "--cleanup", "--trailer", "--pathspec-from-file"}


def tokenize(command: str):
    lexer = shlex.shlex(command.replace("\n", " ; "), posix=True, punctuation_chars=";&|()")
    lexer.whitespace_split = True
    lexer.commenters = ""
    return list(lexer)


def segments(tokens):
    seg = []
    for tok in tokens:
        if tok in SEPARATORS:
            if seg:
                yield seg
            seg = []
        else:
            seg.append(tok)
    if seg:
        yield seg


def is_no_verify_long(arg: str) -> bool:
    # git accepts unambiguous prefixes of long options, e.g. --no-verif
    return len(arg) >= len("--no-v") and "--no-verify".startswith(arg)


def commit_skips_hooks(args) -> bool:
    i = 0
    while i < len(args):
        a = args[i]
        if a == "--":
            return False
        if a.startswith("--"):
            name = a.split("=", 1)[0]
            if is_no_verify_long(name):
                return True
            if "=" not in a and name in COMMIT_LONG_WITH_ARG:
                i += 1
        elif a.startswith("-") and len(a) > 1:
            for j, ch in enumerate(a[1:]):
                if ch == "n":
                    return True
                if ch in COMMIT_SHORT_WITH_ARG:
                    if j == len(a) - 2:  # value is the next token
                        i += 1
                    break
        i += 1
    return False


WRAPPERS = {"sudo", "env", "command", "exec", "time", "nice", "nohup", "xargs", "doas"}
ASSIGNMENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")


def check_segment(seg) -> bool:
    for idx, tok in enumerate(seg):
        base = os.path.basename(tok)
        # Only consider tokens in command position: everything before must be
        # env assignments, wrapper commands, or their flags.
        if any(not (ASSIGNMENT.match(p) or os.path.basename(p) in WRAPPERS or p.startswith("-"))
               for p in seg[:idx]):
            break
        # Recurse into `bash -c "..."` style invocations
        if base in SHELLS and idx + 2 <= len(seg) - 1 and seg[idx + 1] == "-c":
            if check_command(seg[idx + 2]):
                return True
        if base != "git":
            continue
        rest = seg[idx + 1:]
        i = 0
        while i < len(rest) and rest[i].startswith("-"):
            opt = rest[i]
            i += 2 if opt in GIT_GLOBAL_WITH_ARG else 1
        if i < len(rest) and rest[i] == "commit" and commit_skips_hooks(rest[i + 1:]):
            return True
    return False


def check_command(command: str) -> bool:
    try:
        tokens = tokenize(command)
    except ValueError:
        # Unparseable (e.g. unbalanced quotes): fall back to a coarse regex.
        return bool(re.search(r"\bgit\b.*\bcommit\b.*(--no-verify|\s-[a-zA-Z]*n)", command))
    return any(check_segment(seg) for seg in segments(tokens))


def main():
    try:
        payload = json.load(sys.stdin)
    except json.JSONDecodeError:
        return 0
    if payload.get("tool_name") != "Bash":
        return 0
    command = (payload.get("tool_input") or {}).get("command", "")
    if not command or not check_command(command):
        return 0

    json.dump({
        "hookSpecificOutput": {
            "hookEventName": "PreToolUse",
            "permissionDecision": "deny",
            "permissionDecisionReason": (
                "Blocked: `git commit --no-verify` / `-n` skips pre-commit and "
                "commit-msg hooks. Fix whatever the hooks are flagging and commit "
                "normally instead."
            ),
        }
    }, sys.stdout)
    return 0


if __name__ == "__main__":
    sys.exit(main())
