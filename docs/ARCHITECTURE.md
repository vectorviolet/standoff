# Architecture

A guided tour of how Standoff is put together, for people reading or changing the code. It is
deliberately high level: the code and its docstrings have the details, and
[`docs/decisions/`](decisions/README.md) records why the bigger choices were made. For how to build
and check changes, see [CONTRIBUTING.md](../CONTRIBUTING.md). (`CLAUDE.md` holds only what the code
can't tell.)

## Project layout

```
__main__.py            Entry point — injects src/ + src/pygamine/ into sys.path
server.py              Dedicated multiplayer server (Tk window)
src/app/game.py        Game class — owns the active scene + network client, drives the loop
src/app/scene.py       Scene base — the per-frame handle_event/update/draw contract
src/app/lobby_scene.py LobbyScene — menus, character select, room create/join
src/app/gameplay_scene.py  GameplayScene — the in-world arena, entities, camera, game loop
src/gameplay/          Entities (player, mob, bullet), the zombie attack state, map, camera, collision
src/net/               Client + server networking, room / player state, protocol commands
src/ui/                Panel widgets (vector buttons, text input)
src/util/              Constants, database helper
src/pygamine/         Engine submodule (Application, GameObject/ECS, PanelLoader, ...)
config/                YAML: assets, panels (every menu page, the CREDITS page too)
assets/                Images, sounds, Tiled maps (every file listed in assets/SOURCES.yaml)
tests/                 Test suite — protocol/transport/game-server, unit → e2e
bench/                 Headless performance benchmarks (mob capacity)
packaging/             Inno Setup script for the Windows installer (standoff.iss)
scripts/               Smoke test, credits and store page generators, README media capture, Windows launchers (Standoff.bat, server.bat, build-android.ps1)
tools/                 Build helpers (build_android.sh)
docs/                  Devlog, decision records, screenshots, store page text
```

## How it fits together

Standoff runs on the shared [`pygamine`](https://github.com/vectorviolet/pygamine) engine: `Game` extends `pygamine.Application`, the menus are panel-driven (`config/panels.yaml` + `PanelManager`), and in-world entities are `GameObject`s with `SpriteRenderer2D` components.

- **Scenes.** `Game` is a thin shell that holds the *active scene* and forwards `handle_event`/`update`/`draw` to it. `LobbyScene` owns all menu/panel state and the pre-game flow; `GameplayScene` owns the in-world phase. Switching phases swaps the active scene instead of branching on flags — a pause screen or game-over screen is a new `Scene` subclass, not another `if`.
- **The World.** `GameplayScene` *is* the world that entities depend on: `Player`, `Mob`, `Bullet`, `MuzzleFlash`, `Map` and `Obstacle` read their surroundings (walls, players, mobs, `delta_time`, camera, the mob grid, …) off that narrow surface rather than reaching into the whole `Game`.
- **Networking.** A game-agnostic transport (`BaseClient`/`BaseServer` + a pluggable `Protocol`/`Codec`) carries pickled messages. Both client (`Game.get_data`) and server (`GameServer._on_message`) dispatch through handler dicts keyed on the shared command names in `net/commands.py`, so the two sides can't silently drift apart.
- **Network threads.** `BaseClient` calls back on its own receive thread, so `Game`'s callbacks only put a
  `_NetworkEvent` (message, status line or connection loss, tagged with its client) on a queue. `Game.update()`
  handles what is queued at the start of each frame (`_handle_network_events`), in order, before the scene's
  `update()`: in the menus, in a match and on the pause screen. Events of a replaced client, or one we left on purpose, are dropped, and every message is shape-checked
  (`net/validate.py`, limits in `net/fields.py`, shared with the decoders) before a handler or the relay uses it. All game
  state therefore changes on the main thread only; a new message handler needs no locking. See
  [ADR 0003](decisions/0003-network-events-on-the-main-loop.md).

## The Outpost and the shared base

The lobby plays on `outpost` (`DEFAULT_MAP`), written by `scripts/make_outpost_map.py`. A map that has a
`core` object (a 2x2 base) and `entranceN` objects gives its room an `Outpost` (`gameplay/pathfinding.py`):
the base's center and where zombies come in. `Room.update` then spawns each wave's zombies at a random
entrance with the base as the zombies' target, and the base's HP (`Room.core_hp`, tuned by the `CORE_*`
constants) is owned by whoever simulates the room: `GameServer` online (it sends `BASE_HP` on every change
and `GAME_OVER` at 0), the offline `GameplayScene` otherwise. A map without a `core` object keeps one base
per player, as `level2` does.

The base is solid like a wall: `Map` adds it as an `Obstacle` that bullets fly over (`blocks_bullets`), and
`Navigator.set_core` (called by the scene and by `GameServer.create_room`) blocks its cells for routes. Base
flow fields then lead to the open cells around it, and a zombie there walks straight at the base until it is
flush against its side.

## The attack state

A zombie attacks through `gameplay/attack.py`: chase, wind-up (`windup_ms` of its type), hit once, cooldown
(`ATTACK_COOLDOWN_MS`). In reach of its target (a player in range, else the base; `ATTACK_REACH_PLAYER` or
`ATTACK_REACH_BASE` px between the boxes) it stands still and winds up; a player leaving reach cancels the
wind-up, but only past `ATTACK_HOLD_PLAYER` (1.5x the player reach: a shooter is kicked back by every shot). The sprite lunges forward by
the wind-up's progress (`Mob._lunge`: only the picture moves). Whoever simulates the zombie decides: the
offline `Mob`, or `GameServer._simulate_mobs` for every zombie online, which takes the hit on the base off
and sends each non-chasing zombie's state in `MOB_ATTACKS` after `UPDATE_MOBS`. A client follows that state
(`Mob.set_attack_code`) and applies the hit to the player the server names in the message when a wind-up on a
player ends. Against a server
that sends none, the client decides the hits on players itself.

## Barricades

`gameplay/barricades.py` holds the rules of a room's barricades (`Room.barricades`, no sockets, no display): one
crate per tile with 300 HP, at most `BARRICADE_MAX` per room, `refusal` says why a tile is no good (off the map,
the base, a wall, a player spawn tile, a barricade, a player or a zombie standing in it, the room's limit). `Room.place_barricade` is
the one way to build one: it checks the tile first, then takes `BUILD_PRICE` coins from the builder's purse (`Economy.charge`), so a refusal costs nothing. The class keeps the
room's `Navigator` in step (`Navigator.add_barricade` / `remove_barricade` block and unblock the cell and drop the
cached flow fields, which rebuild when a zombie next asks; `Navigator.route` and every change of the map take one lock, since the server places on a connection thread while its simulation thread steers zombies), and takes a lock because the server places on a
connection thread while its simulation thread hits them. The server owns them online
(`GameServer._cmd_place_barricade` takes the tile a client has just finished building, if it is within `PLACEMENT_REACH` tiles of the sender's known
position (`within_reach`, else the reason `far`); `PLACE_BARRICADE`, `BARRICADES`, `PLACE_RESULT`); the offline `GameplayScene` runs the same room
code. Build mode (#62, `gameplay/building.py`) is the client's side: B turns it on, the player queues tiles (`BuildQueue`, checked on the offline room's own rules or, online, a read-only `Barricades(keep_routes=False).mirror` of the server's list that never touches the client's navigator), and `BuildSession.tick` walks the player to each in order (`Approach`: a flow field to the open tiles around it), waits `BUILD_TIME_MS` there and hands the finished `Order` back; the scene then builds it (offline) or sends `PLACE_BARRICADE` (online, the server decides). `ui/build_overlay.py` draws the grid, the ghosts and the progress bar. A building is a kind (`BUILD_PRICE`'s keys), so turrets (#54) add a kind and a branch in the room's build step. Either way `GameplayScene.set_barricades` shows the list: a `BarricadeSprite` (an `Obstacle` bullets fly
over, drawn as a crate of the tiles' spritesheet) per barricade, added to `walls` and the wall grid.

A zombie meets a barricade through `Navigator.route`: the route goes around barricades while a way exists. When
none does, the route leads through them and `Route.barricade` names the one the zombie meets next; that is the
barricade "in its way", and a zombie flush against it (`ATTACK_REACH_BASE`) attacks it with the usual attack
state (target `TARGET_BARRICADE`, wire code `CODE_WINDUP_BARRICADE`). A player in reach, then the base, come first.

## Waves, coins and the shop

`Room` owns a `WaveClock` (`gameplay/waves.py`: the wave sizes and scaling, the spawn spread, the end of a
wave, the 30 second break and skipping it when every living player is ready) and an `Economy` (`gameplay/economy.py`: coins, item prices, purchase counts).
Whoever simulates the room feeds them time: `GameServer.handle_room` online (it sends `WAVE` when a wave
starts or ends, `WAVE_READY` with the ready count in a break (it takes `SET_WAVE_READY`), `COINS` to whoever a kill or purchase concerns, `UPGRADES` to the room on a purchase, and
answers every `BUY` with `PURCHASE_RESULT`; it also owns the weapon in hand, `WEAPON` and `SET_WEAPON`), the offline `GameplayScene` otherwise. A kill is reported by the
shooter's own client (`HIT_MOB`), so the server knows who to pay. `ui/shop_panel.py` draws the shop and the
SHOP button; the scene decides what a click means. Every number is in `util/constants.py`
(`WAVE_*`, `SHOP_*`, `COINS_PER_KILL`, and `SHARED_PURSE` for one purse per room instead of one per player).
The best wave is `Game.best_wave`, saved by `Game.record_wave` in `progress.json`.

## Weapons and perks

`WEAPONS` in `util/constants.py` is the table of guns (the pistol, and the machine gun and the shotgun, which the shop
sells once: `SHOP_ONE_TIME`); `CHARACTER_PERKS` gives each character one perk. `gameplay/economy.py` turns a player's
purchase counts, weapon and character into numbers (`bullet_damage`, `shoot_interval_ms`, `speed_scale`, `max_hp`) and
`Economy` also holds the weapon in hand. `Player.shoot` fires a weapon's pellets and `Bullet.range_left` expires a
pellet. The scene picks a gun with the number keys, the wheel or the touch button (`select_weapon`, `cycle_weapon`):
offline through the room's `Economy.equip`, online by asking the server with `SET_WEAPON` and following its `WEAPON`.

## Zombie types

A zombie is one of four types, `normal`, `runner`, `tank` and `boss` (`ZOMBIE_KINDS` in `util/constants.py`:
HP, speed, damage, size, coins, tint, first wave and share of a wave). `gameplay/zombies.py` turns the table
into a wave's mix (`wave_mix`; a boss comes on top of every `BOSS_EVERY_WAVES`-th wave), `WaveClock` queues
those types and hands each to `Room._spawn_one`, whose `MobInfo.kind` travels in `SPAWN`. The type scales the
wave's own HP and speed, the sprite (one cached tinted, scaled surface per type), the hit box (so walls, the
pathfinder's line of sight and the reach at the base use the zombie's real size), the damage on a player and on
the base, and the coins a kill pays. The boss's HP bar is drawn under the base's.

## The menus and the CREDITS page

Every menu page is a panel in `config/panels.yaml`, loaded by `LobbyScene._load_panels`; the pages
share the `menu_chrome` group (title, gray box) and the `pill` button template. The CREDITS page
(`credits`) scrolls its entries with pygamine's `scrolling_panel`; `LobbyScene.open_panel` restarts the
scroll each time the page opens. Its entries are written in the YAML: when an asset pack is added to
`assets/SOURCES.yaml`, add its line there (`tests/test_credits_page.py` checks every pack is listed).

## Assets and licenses

Every file under `assets/` is listed in `assets/SOURCES.yaml` (README, "Asset sources").
`scripts/gen_credits.py` builds the asset table in `CREDITS.md` from it, and each pack's license text is in
`licenses/assets/`. The pygame-ce libraries' license texts come from pygamine's `licenses/` folder; both
folders ship with every build (`standoff.spec`).
