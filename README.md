# demerzel
Claude focused plugin created to assist with various tasks and coding workflows.

It bundles slash commands, subagents, skills and hooks for Claude Code. The current contents are placeholder examples (`/demerzel:hello`, the `reviewer` agent, the `demerzel-example` skill) meant to be replaced with real tooling.

## Layout

```
.claude-plugin/
  plugin.json         # plugin manifest
  marketplace.json    # lets this repo be added as a marketplace
commands/             # slash commands (/demerzel:<name>)
agents/               # subagents
skills/               # skills (one directory per skill, with SKILL.md)
modes/                # guidelines for the guided, pair and ask modes
hooks/hooks.json      # hook configuration
scripts/              # scripts invoked by hooks
```

## Modes

demerzel works in one of three modes:

- **guided**: Claude leads. It plans and builds whole tasks, and asks only about intended behavior and risk.
- **pair**: you lead. Claude makes the smallest change that does what you asked and offers recommendations.
- **ask**: reference only. Claude explains and researches but never edits files.

Set the default mode under **Default mode** for demerzel in `/config` (it starts as guided). Switch the current session with `/demerzel:mode <guided|pair|ask>`, or run `/demerzel:mode` alone to see the active mode. Each mode's guidelines are in `modes/<name>.md`.

## Local development

```sh
claude --plugin-dir /path/to/demerzel
```

## Install

```
/plugin marketplace add <path-or-git-url>
/plugin install demerzel@demerzel
```
