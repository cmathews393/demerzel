---
name: mode
description: Show or switch the demerzel mode (guided, pair or ask) for the current session.
argument-hint: "[guided|pair|ask]"
disable-model-invocation: true
---

# Switch demerzel mode

The user ran `/demerzel:mode` with the argument: `$ARGUMENTS`

- **If the argument is empty**, show the current mode by running:

  ```sh
  python3 "${CLAUDE_PLUGIN_ROOT}/scripts/mode.py" show "${CLAUDE_SESSION_ID}"
  ```

- **Otherwise**, switch modes by running:

  ```sh
  python3 "${CLAUDE_PLUGIN_ROOT}/scripts/mode.py" set "<argument>" "${CLAUDE_SESSION_ID}"
  ```

  Replace `<argument>` with the user's argument, unchanged. The script validates it.

Run exactly one of these commands, and only this command, even in Ask mode. It writes only the plugin's own per-session state file.

From then on, follow the `<demerzel-mode>` guidelines it prints, in place of any earlier mode guidelines in this conversation. Confirm to the user in one sentence which mode is now active and what that means for how you'll work. If the script reports an error, relay it and list the valid modes: guided, pair, ask.

To change the default mode for every session, the user can set **Default mode** for the demerzel plugin in `/config`.
