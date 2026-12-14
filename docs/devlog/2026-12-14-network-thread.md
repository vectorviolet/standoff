# Network messages are handled on the main loop
<!-- index | refs: #37, #40, PR #39 -->

**Date:** 2026-12-14 · **Area:** Network · **Issues:** [#37](https://github.com/vectorviolet/standoff/issues/37), [#40](https://github.com/vectorviolet/standoff/issues/40) · **ADR:** [0003](../decisions/0003-network-events-on-the-main-loop.md)

## Context

Found while reviewing #36. The network client's thread called `Game.get_data()` and `_on_server_lost()`
directly, so every message changed the game while the main loop updated and drew it. Leaving a match could
land between a handler's `if self.gameplay:` and its next use of it (`AttributeError` on the network thread,
which ends the connection). A lost connection opened the main menu mid-frame, and `START_GAME` built the
whole `GameplayScene` on that thread. A test reproduces the first case: a handler whose scene hook leaves
the match fails on the old code with `'NoneType' object has no attribute 'update_player_angle'`.

## Options

- A lock around `gameplay`: leaves the scene's players, mobs and panels open to the same race.
- Handle the messages on the main loop: chosen. The callbacks queue, the loop drains.

## Decision

- One queue holds messages, status lines and the connection loss, each tagged with its client; the loop
  drains what is queued at the start of each frame, before the scene's update, in the menus, in a match and
  on the pause screen. Events of a replaced client are dropped.
- A `START_GAME` that crosses our Leave Room is dropped (`Game` knows it is waiting for the server's
  answer to the leave). The protocol has no room in `START_GAME`, so this is the only way to tell.
- The offline spawner's extra thread is gone: it called `Room.handle_spawner` once, next to the call the
  scene's `update()` makes every frame, and added zombies from a second thread.

- Review and #40 added three things to the same PR. The player's chosen name and character are kept in
  `Game.profile`, because the server's first `UPDATE_ROOM` replaced them with a blank player and hosting
  through the menus failed every time (`KeyError: Unknown image asset: 'char__gun'`, which now would have
  closed the game); the server holds a default for a blank or unknown one (0.2.1 clients send blanks), and a
  player decoded with an unknown character gets the default character (simpler than dropping back to the
  menu). Every message is shape-checked on both sides and a bad one is dropped and logged (before, one
  `[2, [0, 0]]` from a guest crashed every client). Events of a client we left on purpose are dropped, and
  Esc or Leave Room on the room page leaves the server when the connection is closed.
- A second review found more values a peer can use to close the game (a name with a null character, a base
  number the map lacks, a coordinate of 1e300 or 10**400, a malformed mob or player object, a START_GAME
  without a room, a SPAWN for a mob the scene already has, offline play after hosting using the server's blank
  player). They are one problem, not seven: `net/fields.py` is now the single source of the limits, used by
  the message checks and by the decoders, and ADR 0003 lists every field of every command with its rule. A
  safety net stays for what a shape check can't know: an exception in a message's handler leaves the server
  and shows the main menu with a notice, as `main` ended the connection then. The tests re-raise, so our own
  bugs still fail them, and a seeded fuzz test (`tests/test_fuzz.py`) mutates every command in both directions
  through the real decoder, `get_data` and the server, with the net off.
- The startup connection (`start_client()`) can still be dialing when the player hosts; `connect_to_server()`'s
  `disconnect()` can't stop a connect that has not finished, so the dial closes itself when it finishes and
  finds it was replaced.
- The owner's play-test found the guest's room button always saying JOIN GAME, since join-in-progress merged
  the two actions: the client didn't know whether the match ran. The room now carries `started`, so the button
  is READY / UNREADY before the match and JOIN GAME while it runs. From a 0.2.1 server, which doesn't send it,
  the button stays READY / UNREADY; READY sends `JOIN_GAME`, which also drops into a running match.

## Rejected alternatives

- Merging old position updates: no need at the cost measured (below); it would also reorder against `SHOOT`.
- Bounding the queue: dropping messages would desync the world.

## Result

- Checked with two separate headless processes on loopback, both through the real menu steps (the host's
  `set_player` and `_host_game`, the guest's `set_player` and `_connect_to_server`): both joined, started,
  walked and shot, each saw the other's right name and character, and the guest saw the host move and shoot. When the host quit the
  guest ended in the main menu; when the guest left the match the host stayed in its match with one player
  left. No exception in either process, on any thread.
- Message path: 0.28 microseconds to queue (network thread), 1.6 to check, drain and handle an
  `UPDATE_PLAYER` (main thread; 0.37 without the checks), against 0.38 for the old direct call. At about
  100 messages a second that is 0.2 ms of a 16.7 ms frame. `bench/` has no network benchmark.
- Differences from before: a message waits for the next frame (at most 16 ms at 60 FPS); quitting from
  a message (`DISCONNECT` for us) now really ends the process (the old `sys.exit()` ran on the network
  thread and only ended that thread).

## Revisit if

- A stalled main loop (a dragged window) builds up so many messages that the catch-up frame drops below
  60 FPS: then coalesce position updates per player.
