# Session logs and a Logs button
<!-- index | refs: #72, PR #73 | area: Tooling, UI -->

**Date:** 2026-12-27 · **Area:** Tooling, UI · **Issue:** [#72](https://github.com/vectorviolet/standoff/issues/72) · **PR:** [#73](https://github.com/vectorviolet/standoff/pull/73)

## Context

After play-testing with a friend there was nothing to read: the installed game has no console, so a game that
closed left no trace. The owner asked for logs in every pygamine game, a button in Settings that opens the folder,
and a message right after a crash. pygamine 2.1.0 has the module for it (`pygamine.app.logs`, pygamine's
ADR 0015); this entry is how Standoff uses it.

## What it does

![The Settings page with the LOGS button](img/72-settings-logs.png)

- Every entry point (`__main__.py`, `main.py` for Android, `server.py`) starts the log first and runs through
  `logs.run_guarded`. The game's imports happen inside it, so one that fails is logged too.
- **LOGS** sits between RESET TO DEFAULT and BACK. Where there is no folder to show (Android) it is hidden and
  BACK takes its place.
- `Game.debug_log` still feeds the F1 panel and now writes to the log as well. A connection's status lines are
  logged on the client's own thread, with the server's address: the main loop drops the events of a client that
  was replaced, and a failed connect is exactly what a bug report needs.
- Logged: connect, failure, disconnect, hosting start and stop, room join and leave, match start and end with the
  wave, and on the server admits, disconnects, rooms and matches.

## Decisions (chosen by Claude, for the owner to review)

- **The dedicated server is `standoff-server`.** Its `server-*.log` files are replaced by the session log, so
  there is one place that writes logs. From source, when both are started in the project folder, the client and
  `server.py` share `logs/`, so the crash notice and the 10-file limit cover both (packaged builds keep separate
  folders). Accepted for now; see [vectorviolet/pygamine#134](https://github.com/vectorviolet/pygamine/issues/134).
- **Errors in the server window's buttons are logged** (Tk catches them before the crash handler sees them).
- **Android logs "unknown version"**: the APK has no `pyproject.toml`, which is also why the menus there show no
  version label.

## Result

A forced crash in a source run wrote the traceback to the log and showed the message box; the button opened the
folder.
