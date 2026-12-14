# 0003. Network events are handled on the main loop
<!-- index | refs: #37 -->

- **Status:** Accepted
- **Date:** 2026-12-14
- **Issues / PRs:** [#37](https://github.com/vectorviolet/standoff/issues/37)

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
- An event whose `client` is not `Game.client` any more (the SERVER menu reconnected) is dropped.
  `_on_server_lost()` no longer needs the client argument or the "are we hosting" check: `exit()` never
  returns to the loop, and the loss our own `disconnect_from_server()` causes only logs in the lobby.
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
  it now propagates out of the frame like any bug in the scene's `update()`. A malformed payload from a
  server can crash the client; payloads are shape-checked when decoded (`net/player_info.py`).
- The queue is unbounded. Nothing is dropped when the main loop stalls; it is caught up on the next frames.
- `host_server()` still waits for the embedded server on the main thread (`server.is_running`, set by the
  server's own thread); nothing waits on the result of a message handler.
- `GameServer(on_status=self.debug_log)` still writes `Game._debug_text` from the server's threads, one
  string assignment for the F1 panel. The embedded server is out of scope here.
- Tests: `tests/test_game_app.py` (callbacks only queue, order, replaced client, bursts, the lost
  connection, `START_GAME` after a leave) and `tests/test_gameplay_scene.py` (no spawner thread).

## Alternatives considered

- **A lock around `gameplay` in every handler.** Doesn't cover the scene's own state (players, mobs,
  panels) that handlers change while it is drawn, and the scene build and `exit()` would still run on the
  network thread.
- **`pygame.event.post` with a custom event.** Goes through SDL's event queue, which is size-limited and
  drops events when full, and needs a second route for the client tag.
- **Merging the position updates of a burst (keeping the newest per player).** Not needed at the measured
  cost, and it would change what `SHOOT` and `KILL_MOB` see in between. Revisit if a stall is measured.
- **Catching handler exceptions per event.** Hides real bugs; the scene's `update()` is not guarded either.
