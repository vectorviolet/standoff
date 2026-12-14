# Network messages are handled on the main loop
<!-- index | refs: #37 -->

**Date:** 2026-12-14 · **Area:** Network · **Issue:** [#37](https://github.com/vectorviolet/standoff/issues/37) · **ADR:** [0003](../decisions/0003-network-events-on-the-main-loop.md)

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

## Rejected alternatives

- Merging old position updates: no need at the cost measured (below); it would also reorder against `SHOOT`.
- Bounding the queue: dropping messages would desync the world.

## Result

- Checked with two separate headless processes on loopback (a host with the embedded server and a guest):
  both joined, started, walked and shot, and the guest saw the host move and shoot. When the host quit the
  guest ended in the main menu; when the guest left the match the host stayed in its match with one player
  left. No exception in either process, on any thread.
- Message path: 0.25 microseconds to queue (network thread), 0.37 to drain and handle an `UPDATE_PLAYER`
  (main thread), against 0.38 for the old direct call. `bench/` has no network benchmark.
- Differences from before: a message waits for the next frame (at most 16 ms at 60 FPS); quitting from
  a message (`DISCONNECT` for us) now really ends the process (the old `sys.exit()` ran on the network
  thread and only ended that thread).

## Revisit if

- A stalled main loop (a dragged window) builds up so many messages that the catch-up frame drops below
  60 FPS: then coalesce position updates per player.
