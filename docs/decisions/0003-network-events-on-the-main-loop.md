# 0003. Network events are handled on the main loop
<!-- index | refs: #26, #37, #40, #47, #48, #52, PR #39, PR #50, PR #51, PR #55, PR #59 -->

- **Status:** Accepted
- **Date:** 2026-12-14
- **Issues / PRs:** [#26](https://github.com/vectorviolet/standoff/issues/26), [#37](https://github.com/vectorviolet/standoff/issues/37), [#40](https://github.com/vectorviolet/standoff/issues/40), [#47](https://github.com/vectorviolet/standoff/issues/47), [#48](https://github.com/vectorviolet/standoff/issues/48), [#52](https://github.com/vectorviolet/standoff/issues/52), [PR #39](https://github.com/vectorviolet/standoff/pull/39), [PR #50](https://github.com/vectorviolet/standoff/pull/50), [PR #51](https://github.com/vectorviolet/standoff/pull/51), [PR #55](https://github.com/vectorviolet/standoff/pull/55), [PR #59](https://github.com/vectorviolet/standoff/pull/59)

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
- Every message is checked at the boundary by one set of rules: `net/fields.py` holds the limits and
  primitives (`MAX_COORD` 100000 px for any coordinate, `MAX_ANGLE`, ids up to 2^31-1, hp up to 1,000,000,
  sizes 1 to 64, names of at most 32 characters, map names of letters, digits, `_` and `-`), `net/validate.py`
  checks each command (the server before it uses or relays what a client sent, in `GameServer._on_message`;
  the client in `Game.get_data`), and the `from_dict` decoders of `PlayerInfo`, `MobInfo` and `Room` use the
  same primitives for every field the game later uses. A range check comes before anything that can overflow
  (`10**400` is just out of range, NaN fails every comparison). A player id in `UPDATE_PLAYER` or `SHOOT` must
  be the sender's own, and the fourth `UPDATE_PLAYER` value (alive) stays optional for 0.2.1. A bad message is
  logged and dropped.
- Names are cleaned on the server (SET_PLAYER) and when decoded: control and format characters (nulls,
  newlines, bidi marks) removed, trimmed, cut to 32 characters; an empty result becomes `Player <id>`. The
  name field itself has no limit, so a name longer than 32 characters is cut now.
- `CREATE_ROOM` takes its base numbers and base points from the map's own objects (`load_map_bases`): a
  number the map doesn't have refuses the room like a bad map name (`UPDATE_ROOM` false). A match looks its
  spawn point up by base number, so a made-up number used to end every client that started it.
- A decode error surfaces on the receive thread: a `from_dict` that raises `ValueError` makes
  `Protocol.recv` raise `ProtocolError`, which ends that connection (the game sees a lost connection and
  goes to the menu). pygamine's codec raises `TypeError` for an unhashable `__type__`, which ends the same
  thread the same way. Neither reaches the main loop.
- Safety net: an exception in a message's handler (only there, in `_handle_network_events`) is logged with
  its traceback, the client leaves the server and shows the main menu with "Connection closed: bad data from
  the server". On `main` such an exception ended only the connection, and closing the game was a step back.
  `Game.reraise_handler_errors` (set by the test suite's `our_own_errors_fail_tests` fixture) lets the
  tests see our own bugs. `GameServer` does the same around a command handler and around each tick of a
  room's simulation (`handle_room`), so one bad message or one failing tick doesn't end a connection or
  freeze a room's mobs.
- The player's chosen name and character live in `Game.profile`, set by `LobbyScene.set_player` and announced
  on every new connection; the server's first `UPDATE_ROOM` replaces `player_info` and used to blank them
  (#40). The server never holds a blank name or an unknown character (`Player <id>`, the first of
  `CHARACTER_LIST`), and a `PlayerInfo` decoded with an unknown character gets the default one.
- A connection is not a player until it says so (#67): `GameServer._on_connect` only makes it pending, and its 
  first message must be a valid `SET_PLAYER`, which counts it (`players`, `SET_PLAYER_COUNT`) and sends it its 
  `UPDATE_ROOM`. Anything else first, undecodable data, or 5 seconds of silence closes it; a pending connection 
  that drops is forgotten without a broadcast. Every client already announces itself first (the lobby's poll), 
  so 0.2.1 clients keep working. The lobby waits 10 seconds for a connect and on timeout cancels the attempt 
  (`disconnect_from_server`, which makes `Game._dial` drop a late success).
- Handlers run on the main thread, so a message for a match that is over finds `gameplay` set to `None` and
  does nothing.
- The wave loop (#47) is the server's: `Room` holds the match's `WaveClock` and `Economy`, `handle_room`
  advances them every tick, and a client only shows what `WAVE`, `COINS`, `UPGRADES` and `PURCHASE_RESULT`
  say (a purchase is a `BUY` request, never a client-side change). A kill and a purchase run on a
  connection thread, so `Economy` and the base's repair take a lock of their own.
- The zombie types (#48) are the server's choice: `Room` picks each wave's mix and `MobInfo.kind` travels in
  `SPAWN`; the client derives the sprite, hit box and damage from the name, and a kill's coins come from the
  server's own table (`ZOMBIE_KINDS`), never from the client.
- The zombies' attack state (#52) is the server's: `GameServer._simulate_mobs` runs `gameplay.attack.Attack`
  for every zombie (chase, wind-up, hit, cooldown), takes the hit on the base off itself and, after each
  `UPDATE_MOBS`, sends `MOB_ATTACKS`: `(mob id, code, player id)` for the zombies that are winding up (on the base or on a
  player) or cooling down; a chasing zombie is not listed. A client shows the lunge from the code and applies a
  hit to the player the message names (the id of the player the zombie chases, -1 for the base) when a wind-up
  on a player turns into a cooldown, with no reach check on its own smoothed positions, so the hit on a player
  is still applied on the clients, now at the server's moment and on the server's player. It is a message of its own, not a fourth field of `UPDATE_MOBS`,
  because a 0.2.1 client drops a mob update that does not have exactly three values. A server that sends none
  (an older one) leaves `GameplayScene.server_attacks` false and the client decides its hits on players from
  its own view; the first `MOB_ATTACKS` switches that off.
- The barricades (#49) are the server's: `PLACE_BARRICADE` carries the tile (column, row) a client has just finished
  building in build mode (#62; the queue and the walk to each tile are the client's, `gameplay.building`), and the
  server takes it only when it is within `PLACEMENT_REACH` (3) tiles of the player's last known position and not that
  tile itself (else `far`: its copy of the position lags a moving client's, and the builder stands beside the tile),
  then checks the tile, takes `BUILD_PRICE` coins from the purse (else `coins`) and answers the builder with
  `PLACE_RESULT` and `COINS`. The room hears the whole list in `BARRICADES` after every
  change (placed, hit by a zombie, broken, the match ended) and a late joiner is sent it on `JOIN_GAME`; sending
  the whole list (at most 10 entries) instead of deltas means a lost or reordered message can never leave a
  screen with a different set. Compatibility with older peers: the message keeps its name and shape, but #62 changed
  what it means (a built tile paid with coins, not a carried barricade placed) and removed the barricade from
  `SHOP_ITEMS`, so `UPGRADES` has one count fewer (six). Those builds (barricades first appeared in an unreleased
  0.3.0 development state) are not compatible with each other: an older client's `UPGRADES` fails the new shape check
  and the reverse, and an older server answers a new client's request with `none` (no barricade carried). No
  released version is affected.
- The weapons (#26) are the server's too: what a player holds is `Economy.weapon`, set by a purchase of a gun (bought
  once, equipped at once) or by `SET_WEAPON` when the player owns it. The server answers with `WEAPON` to the room
  (and to the sender alone when it refused), and a late joiner is sent every player's. `HIT_MOB` damage is cut to
  `gameplay.economy.bullet_damage(counts, weapon, character)`: the weapon in hand, the shop's upgrades and the
  character's perk. The guns are the sixth and seventh purchase count in `UPGRADES` (0 or 1).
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
  handler still shows in the tests. Checking costs about 1.2 microseconds per message.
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
- **Only the safety net, no checks.** Every bad message would close the connection; the checks keep
  one bad value from ending anything and tell the player nothing is wrong.
- **Wrapping the whole frame.** Hides our own bugs; the net is around a message's handler only.

## What each field is used for, and its rule

Every field of every message, against what the code does with it. "Net" means the value is a game-data
question (not a shape one) that only the safety net covers.

| Command | Direction | Field | Used for | Rule |
|---|---|---|---|---|
| `SET_PLAYER` | to server | name | shown in room slots, the roster, over the player | text of at most 256 characters; then cleaned to 32 characters without control characters |
| | | character | asset lookup `char_<name>_gun` | text; unknown or blank becomes the first character |
| `JOIN_ROOM` | to server | room id | `room_list` lookup | integer 0 to 2^31-1 |
| `CREATE_ROOM` | to server | map name | file path, asset path on clients | letters, digits, `_`, `-`, at most 32; a missing map is refused |
| | | base table | `Room.base_points`, spawn point lookup | 1 to 32 entries, numbers the map has (the map's own points are used), public flag a bool |
| `SHOOT` | both | player id | player lookup (client) | integer; from a client it must be the sender's id |
| `UPDATE_PLAYER` | both | id | player lookup | integer; from a client the sender's id |
| | | position | Rect (client), squared in the mob simulation (server) | two numbers within +-100000 |
| | | angle | `rotate()` | number within +-100000 |
| | | alive | targeting, death state | optional bool (0.2.1 omits it) |
| `HIT_MOB` | to server | mob id, damage | `mobs` lookup, hp subtraction | integer; number above 0 and at most 1,000,000. Only the shooter's own client sends it, so the sender is who a kill pays; a mob of another room is ignored, and the damage is cut to what the sender's weapon, purchases and character's perk allow (`gameplay.economy.bullet_damage`) |
| `BUY` | to server | item | `Room.buy`: the item's price and effect | text of 1 to 32 characters; a name that is not a shop item is answered with a refusal, not dropped |
| `SET_WEAPON` | to server | weapon | `Economy.equip`: the weapon in hand | text of 1 to 32 characters; a name that is not a weapon the sender owns changes nothing and is answered with `WEAPON` to the sender, not dropped |
| `PLACE_BARRICADE` | to server | tile (column, row) | `within_reach` of the position the server knows, then `Room.place_barricade` (checks the tile, takes the price, builds) | two integers from -1 to 1000 (not bools); a tile more than 3 tiles from the sender's, or its own, is refused with `far`; answered with `PLACE_RESULT` |
| `SET_WAVE_READY` | to server | ready | `WaveClock.set_ready`: the sender's flag for the break's skip | a bool (not 0 or 1); ignored outside a break, from a dead player, and before the match starts; the server alone decides when the break ends |
| `LIST_ROOMS`, `LEAVE_ROOM`, `GET_READY`, `GET_UNREADY`, `JOIN_GAME`, `START_GAME`, `DISCONNECT` | to server | none | | the value is ignored |
| `SET_PLAYER_COUNT` | to client | count | `str()` on a label | integer |
| `LIST_ROOMS` | to client | rooms | label text, `full` comparison, auto-join by id | at most 1000 dicts with integer id, players, size and a bool `started` |
| `UPDATE_ROOM` | to client | player | `player_info`, room page, roster, match build | a `PlayerInfo` or `False`; id integer, name cleaned, character known, sizes 1 to 64, points inside the world, room a `Room` |
| | | room | map load (`AssetPath`), roster, base lookup | `Room`: integer id, plain map name, at most 32 integer-numbered base points inside the world, list of players, optional bool `started` (0.2.1 omits it). A base number the client's own map lacks is a game-data question: net |
| `SPAWN` | to client | mob | mob sprite, lookup by id | `MobInfo`: integer id, point position and target base, size 1 to 64, hp within 0 to 1,000,000, optional `max_hp` above 0 and within 1,000,000 (0.2.1 omits it: the base HP), optional `kind`, one of the names in `ZOMBIE_KINDS` (`normal`, `runner`, `tank`, `boss`; an older server omits it: a normal zombie; any other value drops the message); a known id refreshes the mob. Size, damage and the tint come from the kind, not the wire |
| `UPDATE_MOBS` | to client | (id, position, hp) | mob lookup, target position, hp | at most 10000 entries, integer id, point, hp within 0 to 1,000,000 |
| `MOB_ATTACKS` | to client | (id, code, target id) | the lunge, the moment of a hit on a player and who it lands on | at most 10000 entries, integer id, code an integer 0 to 4 (1 wind-up on the base, 2 wind-up on a player, 3 cooldown after a hit, 4 wind-up on a barricade), target id an integer from -1 (-1: the base) up to the id limit (a player's id, or a barricade's for code 4); sent after every `UPDATE_MOBS`, an older server sends none |
| `KILL_MOB` | to client | mob id | lookup | integer |
| `BASE_HP` | to client | hp | the base's HP bar (maps with a shared base) | integer 0 to 1,000,000; sent when it changes and to a player who joins a running match |
| `GAME_OVER` | to client | survived ms | the end screen's time | integer 0 to 2^31-1; sent once when the base reaches 0 |
| `WAVE` | to client | wave, break ms | the HUD's wave line and break countdown, the shop (open in a break only) | two integers: the wave 0 to 1,000,000 (the one being fought, or just cleared in a break) and the break's milliseconds left 0 to 3,600,000 (0 while a wave is fought); sent when a wave starts or ends and to a player who joins a running match |
| `WAVE_READY` | to client | ready ids, living | the HUD's "Ready x/y" next to the break countdown | a list of at most 32 distinct player ids and an integer 0 to 32 (the living players in the match, at least as many as are listed); the client shows the count, and lights its own button when its id is listed; sent to the room when either changes (a ready, a death, a leave), `[[], 0]` once the break is over, and to a player who joins a running match; an older server sends none (the HUD then shows 0/0) |
| `COINS` | to client | coins | the HUD's coin count, which BUY buttons are enabled | integer 0 to 1,000,000,000; sent to the player a kill or a purchase concerns (the whole room with a shared purse) and to a late joiner |
| `UPGRADES` | to client | player id, counts | a player's max HP, gun damage and fire rate, the shop's prices, which guns they own | integer id; one integer 0 to 100,000 per shop item (`SHOP_ITEMS` order, exactly that many; a gun's is 0 or 1); sent to the whole room on a purchase, and to a late joiner for every member |
| `BARRICADES` | to client | list of (id, column, row, hp) | the barricade sprites, solid tiles in `walls` and the wall grid | at most 100 entries; integer id, column and row 0 to 100,000, integer HP 1 to 1,000,000; the room's complete list, so a client drops any it does not name; sent on every change and to a late joiner |
| `PLACE_RESULT` | to client | reason | the short note under the HUD | text of at most 32 characters; "" when built, else `coins`, `map`, `base`, `wall`, `barricade`, `limit`, `player`, `zombie`, `far`, `dead` or `match` (an unknown one reads "Can't place it there", so an older server's `spawn` or `none` still shows a sane note) |
| `WEAPON` | to client | player id, weapon | the player's pose, damage and fire rate | integer id and a weapon's name, one of `WEAPONS` (`pistol`, `machine_gun`, `shotgun`; any other value drops the message); sent to the whole room after a purchase of a gun and an accepted `SET_WEAPON`, to the sender alone after a refused one, and to a late joiner for every member |
| `PURCHASE_RESULT` | to client | item, reason | the shop's message line | two texts of at most 32 characters; the reason is "" for a purchase made, else why not (`coins`, `break`, `full`, `unavailable`, `owned`, `unknown`; an unknown reason reads "Refused") |
| `DISCONNECT` | to client | player id | compared with ours, player removal | integer |
| `START_GAME` | to client | none | builds the scene | dropped without a room, while a match runs and between our leave and its answer |
| `LEAVE_ROOM` | to client | player | ignored (its arrival is the answer to our leave) | none |
