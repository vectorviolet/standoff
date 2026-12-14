# 0003. Network events are handled on the main loop
<!-- index | refs: #37, #40, PR #39 -->

- **Status:** Accepted
- **Date:** 2026-12-14
- **Issues / PRs:** [#37](https://github.com/vectorviolet/standoff/issues/37), [#40](https://github.com/vectorviolet/standoff/issues/40), [PR #39](https://github.com/vectorviolet/standoff/pull/39)

## Context

`BaseClient` calls its callbacks on its own receive thread. `Game` gave it `get_data`, `_on_server_lost`
and `debug_log`, so every message changed the game from that thread while the main loop updated and drew
it. The main thread can leave a match (`leave_match()` sets `gameplay` to `None`) between a handler's
`if self.gameplay:` and its next use of `self.gameplay`, which raised `AttributeError` on the network thread
and dropped the connection. `_on_server_lost` ran `leave_match()` and opened a menu panel in the middle of a
frame, `_on_start_game` built a whole `GameplayScene` on that thread, and `_on_disconnect_message` called
`exit()` there (the `sys.exit()` it ends with only stops a non-main thread). The offline spawner also added
zombies from a thread of its own.

## Decision

- The client's three callbacks only append a `_NetworkEvent(client, kind, payload)` to one
  `queue.SimpleQueue` on `Game`: `kind` is `"message"`, `"status"` or `"lost"`. Messages and the connection
  loss share the queue, so their order is kept.
- `Game.update()` calls `_handle_network_events()` first, then the scene's `update()`. `Game.update()` runs
  every frame in the menus, in a match and while the pause screen is up, so movement lags at most one frame.
- A frame handles the `qsize()` events that were queued when it began; later ones wait for the next frame.
  Nothing is merged or skipped: a pile of old position updates is replayed in order.
- Only events of `Game._listening` (the client made by the last `_connect()`) count. One of a client we
  replaced (the SERVER menu reconnected, hosting replaced the startup client) or left on purpose
  (`disconnect_from_server()` stops listening), queued or not, is dropped, so it can't open room pages after
  the player went back. `_on_server_lost()` no longer needs the client argument or the "are we hosting"
  check: `exit()` never returns to the loop. A dial still pending when its client is replaced is closed when
  it finishes (`Game._dial`), or it would join the new server as a ghost player.
- Every message is shape-checked at the boundary (`net/validate.py`): the server before it uses or relays what
  a client sent (`GameServer._on_message`), the client in `Game.get_data`. Values must have the right
  shape and finite numbers, and a player id in `UPDATE_PLAYER` or `SHOOT` must be the sender's own. A bad
  message is logged and dropped. The fourth `UPDATE_PLAYER` value (alive) stays optional for 0.2.1.
  Handlers are not wrapped in a catch-all.
- The player's chosen name and character live in `Game.profile`, set by `LobbyScene.set_player` and announced
  on every new connection; the server's first `UPDATE_ROOM` replaces `player_info` and used to blank them
  (#40). The server never holds a blank name or an unknown character (`Player <id>`, the first of
  `CHARACTER_LIST`), and a `PlayerInfo` decoded with an unknown character gets the default one.
- Handlers run on the main thread, so a message for a match that is over finds `gameplay` set to `None` and
  does nothing.
- A `START_GAME` carries no room, so the client can't check it against the room. `Game` remembers instead
  that it asked to leave (`request_leave_room()`, from the Leave Room button and `leave_match()`) until the
  server's `LEAVE_ROOM` answer arrives, and drops a `START_GAME` that comes in between: the server sent it
  before it saw us leave. A new connection clears the flag.
- `GameplayScene` no longer starts a thread for the offline spawner. It ran `Room.handle_spawner` once,
  from its own thread, next to `Room.update` in the scene's `update()` on the main thread; only the second
  call is kept.

## Consequences

- All game state (`gameplay`, `active_scene`, the panels, `exit()`) changes on the main thread only. A new
  message handler needs no locking; it must stay cheap, as it runs inside a frame.
- A message is handled up to one frame (16 ms at 60 FPS) after it arrives, and a long frame handles a
  burst of old messages at once. The cost per message is about 0.4 microseconds to handle and 0.25 to queue.
- An exception in a handler is no longer confined to the receive thread, which used to end the connection:
  it now propagates out of the frame like any bug in the scene's `update()`. That is why the shape checks
  above exist: a malformed message from a peer is dropped before a handler sees it, while a real bug in a
  handler still shows. Checking costs about 1.2 microseconds per message.
- The queue is unbounded. Nothing is dropped when the main loop stalls; it is caught up on the next frames.
- `host_server()` still waits for the embedded server on the main thread (`server.is_running`, set by the
  server's own thread); nothing waits on the result of a message handler.
- `GameServer(on_status=self.debug_log)` still writes `Game._debug_text` from the server's threads, one
  string assignment for the F1 panel. The embedded server is out of scope here.
- Tests: `tests/test_game_app.py` (callbacks only queue, order, replaced client, bursts, the lost
  connection, `START_GAME` after a leave, a deliberate disconnect), `tests/test_validate.py` (the checks and
  what each side does with a bad message), `tests/test_e2e.py` (hosting through the lobby's steps) and
  `tests/test_gameplay_scene.py` (no spawner thread).

## Alternatives considered

- **A lock around `gameplay` in every handler.** Doesn't cover the scene's own state (players, mobs,
  panels) that handlers change while it is drawn, and the scene build and `exit()` would still run on the
  network thread.
- **`pygame.event.post` with a custom event.** Goes through SDL's event queue, which is size-limited and
  drops events when full, and needs a second route for the client tag.
- **Merging the position updates of a burst (keeping the newest per player).** Not needed at the measured
  cost, and it would change what `SHOOT` and `KILL_MOB` see in between. Revisit if a stall is measured.
- **Catching handler exceptions per event.** Hides real bugs; the scene's `update()` is not guarded either.
  The shapes are checked explicitly instead.
