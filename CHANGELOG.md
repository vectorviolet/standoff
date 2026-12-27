# Changelog

All notable changes to this project are documented here.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the project aims to
follow [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added

- Session logs (#72): every run writes a log file (the newest 10 are kept) with the version, connections, hosting,
  rooms, matches and errors; after a crash the game shows a message with the file's location. **SETTINGS > LOGS**
  opens the folder (hidden on Android). The dedicated server logs too, as `standoff-server`.

### Changed

- pygamine 2.1.0.
- The dedicated server's log files are named after the start time in UTC (no longer `server-*.log`), and only the
  newest 10 session logs in the folder are kept. Older `server-*.log` files are left alone.

## [0.3.0] – 2026-12-21

### Added

- Build mode with a grid and a build queue (#62), replacing "buy a barricade and press E". **B** (a crate button beside
  the fire button on Android, lit while on) turns build mode on: a grid shows on the map, a see-through crate follows
  the mouse (red where the tile is refused: the base, a wall, another or a queued barricade,
  off the map, or the room's cap of 10 counting the queue), and the gun is off. Left click queues a tile (its ghost
  shows its order number), right click takes a queued tile out, Esc (or B again) leaves build mode, and the character keeps walking and building the queue with the gun back in hand; on Android
  a tap on a tile queues it and a tap on a queued one removes it. The player then walks to each queued tile in order
  by itself (round walls and crates), stands beside it, builds it in 1 s (a small progress bar) and goes on. Moving by
  hand stops the walk, and turning build mode on with B resumes it. The 30 coins (`BUILD_PRICE`) are
  paid when a barricade is built, not when it is queued; a tile that has become refused, unaffordable or unreachable
  is skipped with a short note (a player or zombie on the tile is waited for 2 s first). The shop no longer sells
  barricades (so its rows are numbered 1 to 6) and **Tab** now opens it (B is build mode). Online the client sends
  `PLACE_BARRICADE` for one tile when its building is finished; the server checks the tile and the purse, takes the
  coins (`COINS`) and answers `PLACE_RESULT` (`coins` is a new reason); `UPGRADES` has one count fewer. Barricades may stand on the player spawn tiles beside the base: a player who respawns or joins on a tile that holds a crate
  is put on the nearest free tile, and `PLACE_RESULT` has no `spawn` reason any more. Building kinds
  are general (`BUILD_PRICE`, `gameplay.building`) so turrets can plug in later.
- Skip the break between waves (#61). In a break, **N** (a GO button above the build button on Android) marks you ready,
  and again takes it back; when every living player is ready the next wave starts at once, and the HUD shows
  "Ready 1/3" next to the countdown. A player who dies or leaves does not block the others, and alone, N starts the
  wave. Online the server decides: the new `SET_WAVE_READY` request and `WAVE_READY` message (shape-checked, fuzzed,
  in ADR 0003). The default break is 30 s instead of 20 (`WAVE_BREAK_MS`).
- Weapons in the shop and a perk per character (#26). Everyone starts with the pistol; the shop sells a machine gun
  (150 coins: 2.5x the fire rate, 60% damage a bullet, a little spread) and a shotgun (200 coins: 5 pellets in a
  cone, 50% damage each, they vanish after 6 tiles, 1.5x slower), each once (the row then says "Owned"), and a
  bought gun is in your hand at once. Keys `1` to `3` pick the pistol, machine gun and shotgun (in the shop they buy
  the row with that number, as before), the mouse wheel cycles through the guns you own, and on Android a button
  above the fire button does; a label next to the coins names the gun in hand. The gun and the shop's upgrades
  last the whole match, through death and respawn. The damage and fire-rate upgrades apply to every gun, and the
  machine pose of each character holds both new guns. Each character has one perk shown under the picture on the
  character page: Hitman and Soldier +15% damage, Man Blue and Survivor +15% speed, Robot and Old Man +30 max HP,
  Man Brown and Woman Green +15% fire rate (`WEAPONS`, `CHARACTER_PERKS` and the prices in `src/util/constants.py`;
  the numbers are first guesses). Online the server owns the weapon in hand: the new `SET_WEAPON` request and
  `WEAPON` message (shape-checked, fuzzed, in ADR 0003), a gun purchase is refused as `owned` the second time,
  `UPGRADES` has two more counts (the guns), and a hit is cut to what the shooter's weapon, upgrades and perk allow.
- Barricades in doorways (#49), built with build mode (#62, above; first they were a shop item placed with E). A barricade costs 30 coins (`BUILD_PRICE` in `src/util/constants.py`, `BARRICADE_*`). It is refused on
  the base, a wall, another player, a zombie, another barricade or off the map, and a room holds at most 10. A barricade has 300 HP and is drawn as an orange crate (unlike the map's own crates) with a small HP bar
  once it is damaged; players and zombies can't pass it, bullets fly over it. The pathfinder goes around
  barricades (its fields are rebuilt when one is placed or broken). A zombie attacks a barricade only when it
  is in its way, that is when the barricades leave it no route to its target, from flush against it, with the
  attack state of #52 (one hit of its type's damage per wind-up and cooldown). A broken barricade is removed and
  all barricades are cleared when a match ends. Online the server owns them: the new `PLACE_BARRICADE` request
  (the tile the preview showed), the `BARRICADES` list (sent on every change and to a late joiner) and the `PLACE_RESULT`
  answer, all shape-checked and fuzzed; `MOB_ATTACKS` gets code 4 (a wind-up on a barricade, with its id
  in the last field),). Esc leaves build mode first and then, as always, the match.
- A solid base and a zombie attack state (#52). The base is a block like a wall for players and zombies,
  online and offline, and the pathfinder routes around it: zombies aim for the open cells around the base and
  a chase past it goes around it. A zombie in reach of its target (a player, or the base) now stops, winds up
  (0.4 s, 0.6 s for tanks and the boss: `windup_ms` in `ZOMBIE_KINDS`) with a small forward lunge, hits once
  and waits the 1 s cooldown; no damage on mere contact, and a player who steps out of reach during the
  wind-up cancels the attack. A player is hit from 20 px and a wind-up on a player is canceled only past 30 px,
  so a shooter who is kicked back by every shot is still bitten; the base keeps 6 px. The new numbers are
  `ATTACK_*` in `src/util/constants.py` (`ATTACK_REACH_BASE` replaces `CORE_REACH`, `ATTACK_COOLDOWN_MS` replaces `CORE_ATTACK_COOLDOWN`). Online the server runs the
  state for every zombie and sends it in the new `MOB_ATTACKS` message after each `UPDATE_MOBS`, so both
  screens show the same lunge and a hit lands on the player the server names when its wind-up ends; an older server
  that sends none keeps the clients deciding the hits on players themselves.
- Zombie types (`ZOMBIE_KINDS` in `src/util/constants.py`): green runners from wave 3 (about 20% of a
  wave: 60% HP, 160% speed, hit for 5, pay 5 coins), dark tanks from wave 5 (about 10%: 400% HP, 60% speed,
  hit for 25, 1.4x size, pay 20 coins), and a boss on top of every 10th wave (20x HP, 70% speed, hit for 40,
  red, 1.8x size, pays its killer 100 coins) with an HP bar under the base's. They use the same sprite, tinted
  and resized, and every type also gets the waves' HP and speed scaling. Online the server picks the types and
  the new optional `kind` field travels in `SPAWN` (an older server sends none: a normal zombie).
- The Outpost map (`assets/maps/outpost.tmx`, 40x40 tiles, written by `scripts/make_outpost_map.py`):
  a small town with eight enterable houses and a 2x2 base in the middle that all players protect.
  The base has 1000 HP and a zombie at it takes 10 off once a second; zombies come in at the edge
  entrances, walk to the base and turn on a player who comes close. An HP bar at the top center shows the base, and when it reaches 0 the match ends for everyone
  with a BASE DESTROYED screen, the time survived and a MAIN MENU button. Online, the server owns the
  base's HP (new `BASE_HP` and `GAME_OVER` messages); offline works the same way. The numbers are
  `CORE_*` in `src/util/constants.py`. A map without a `core` object keeps one base per player.
- Combat sounds: a shot (yours and other players'), player hurt, player death, mob hurt and mob death.
  They play through the SFX pool, so the SFX volume slider covers them; a sound is dropped when every
  channel is busy. Other players' and mobs' sounds fade out with distance from you and are silent
  beyond about one screen (`config/sfx.yaml`). The sounds are CC0 from Kenney's Sci-Fi Sounds and
  Impact Sounds.

- The main menu's CREDITS button is enabled. It opens a scrolling CREDITS page: the code and the
  pygamine engine, every asset pack with its author and license, and the thanks to KidsCanCode, with a
  GO BACK button.
- `CONTRIBUTING.md`, `SECURITY.md`, `CLAUDE.md`, `docs/ARCHITECTURE.md`, a devlog and decision records,
  and badges in the README (the "feature-frozen" banner is gone). `docs/BUGS.md` and `docs/TODO.md` are
  replaced by GitHub issues.
- `CREDITS.md` thanks KidsCanCode's Tile-based game series, where Standoff began.
- A Windows installer (`standoff-windows-setup.exe`, Inno Setup, English only) is built on every
  release and attached to the GitHub release next to the zips.
- The menus show the game's version bottom right (`v0.2.1` in a release, `v0.2.1-dev` from source).
  It is never drawn during a match.
- The README is player-facing like the other games' (cover header, preview GIF, features, controls,
  multiplayer, download with the installer and APK, where the settings are); the developer material moved to
  `CONTRIBUTING.md`. `scripts/capture_readme.py` makes `docs/preview.gif` and the three screenshots headless
  (it replaces `tools/screenshot.py`).
- CREDITS.md and the README credit the itch.io cover as generated with Google Gemini.
- The itch.io page's settings are data now: `docs/store/store.yaml` generates `description.html` and
  `CHECKLIST.md` (pygamine's store tool), with store tests and a weekly workflow that opens an issue when
  the live page differs. It replaces `docs/itch-page.md`.

- A GitHub social preview image (`docs/design/social-preview.png`), cropped from the cover by
  `scripts/make_social_preview.py`.

- Waves, coins and a shop between waves. The zombies come in waves instead of a steady trickle: wave
  N sends 4 + 3 * N zombies for each player, spread over the wave, each wave +8% HP and +3% speed
  (the speed bonus stops at +50%). When the last zombie dies, a 20 second break starts with a
  "WAVE N CLEARED" countdown and no zombies; then the next wave comes. The run is endless and ends
  when the base falls: the end screen shows the wave reached and the time survived. A kill pays the
  shooter 5 coins (the HUD shows your coins; upgrades and coins stay when you die). In a break, `B` or
  the SHOP button (a touch button on Android; `Esc` or the break's end closes it) opens a shop that
  does not pause the game: repair the base +200 HP (not above its max), weapon damage +20%, fire rate
  +15%, and max HP +25 with a heal to full. Each purchase makes that item dearer for the buyer. The
  best wave you reached is saved on your PC (`progress.json`, next to `settings.json`; online games
  count too) and shown in the main menu. Online, the server owns the waves, the coins and the
  purchases (new `WAVE`, `COINS`, `UPGRADES`, `BUY` and `PURCHASE_RESULT` messages, shape-checked,
  fuzzed and listed in ADR 0003); a refused purchase is answered. Every number is in
  `src/util/constants.py`, and `SHARED_PURSE` switches to one purse for the whole room.

### Changed

- Only the shooter's own client reports a bullet's hit to the server, so a zombie takes one bullet's
  damage per hit (every client used to report every bullet: two players meant double damage), and the
  server cuts a reported hit to what the shooter's upgrades allow. A second `START_GAME` while a match
  runs is ignored.
- Zombies no longer spawn at the steady rate of one per living player every 2 seconds (`SPAWN_RATE` is
  gone): the waves decide. On a map with a base per player a wave waits while every player is down.
- HOST, CREATE ROOM and PLAY OFFLINE all play on the Outpost (`DEFAULT_MAP`). `level2` stays in the
  repo but is not offered. The README pictures show the Outpost.
- F1 shows only the info panel (the engine's, plus the mode, mouse position, last log line and, in a
  match, object counts) and F2 shows only the borders, like the other games: the menus' buttons and
  panels (also on the pause and death screens), and in a match the players, zombies, bullets, walls and
  the pause button. F11 shows the window mode on a label. Esc and closing the window still go back one
  step.
- The map no longer draws gray grid lines over its tiles (see the devlog).
- A packaged build keeps its settings (window mode, volumes) in the user data folder
  (`%APPDATA%\VectorViolet\standoff\saves` on Windows) instead of `saves/` next to the game.
  Settings saved by an older packaged build are not migrated: they are only the window mode and the
  volumes, so set them again once. From source, settings stay in `saves/`.
- `release.yml` builds once and creates the GitHub release with every file (installer
  included). The `publish-itch` job still pushes the desktop zips to itch.io. The Android APK is built
  by `android.yml`, which `release.yml` calls after the release exists, so a tag builds it once and
  the release keeps its generated notes.
- The pygamine submodule is bumped from v0.24.0 to v2.0.0. `PanelLoaderExt` is now
  `PanelLoader`, the window mode is read from `window_mode` instead of `_window_mode`, and the dev
  tools use `set_windowed()` and `set_fullscreen()` (renamed from `minimize()` and `full_screen()`).
- CI is now `ci.yml`: ruff, codespell, mypy, the pygamine and app test suites with coverage, and the
  smoke test. The coverage badge is published to the `badges` branch. `pre-commit` is gone; the README
  lists the commands to run before pushing.
- American English spelling throughout, including the typo on the disabled "ACHIEVEMENTS" button.

### Fixed

- Text fields repeat a held key and Backspace, and take Ctrl+V (Cmd+V on macOS) to paste, Ctrl+C to copy the whole
  field and Ctrl+X to cut it (#66). Fields hold at most 64 characters (32 for the name, 5 for the port). Key repeat is on only while a field is focused, so the match still sees one key
  press at a time. Letters in the fields and on the buttons are spaced evenly: the hinted font put whole-pixel gaps
  between letters, which showed in long text such as a playit.gg address; the text is now drawn larger and scaled down.
- The online player count counts only players that said who they are (#67). A connection must send its SET_PLAYER
  within 5 seconds, or it is closed, and so is one that sends anything else first or undecodable data; internet
  scanners on a public tunnel port no longer show up as "34 Players are Online". Older clients still work: they all
  send SET_PLAYER first.
- Connecting waits 10 seconds instead of 4 (a tunnel is slow), and on "Could not connect" the attempt is really
  canceled (only our own dial: a server we host keeps running), so a connection that lands late can't leave the game connected behind that message (#67). A host name in
  the IP field connects.
- The boss no longer turns into a bullet sprite when it faces 135 degrees (#60). The rotated-image cache was keyed by a
  surface's `id()`, so a new surface that got a dead bullet's address was shown that bullet's rotation. It now keys by
  the surface itself (weakly), and all bullets share one image.
- Online play no longer changes the game from the network's thread. Messages from the server (and a lost
  connection) wait in a queue and are handled once per frame on the main loop, in the order they arrived, so
  leaving a match, a host quitting or a late start message can't crash or half-change the game. A start
  message that crosses your Leave Room is ignored. The offline zombie spawner no longer adds zombies from a
  second thread.
- Hosting a game through the menus keeps the name and character you chose (the server's first message used to
  blank them, and the match then failed to start). The server gives a blank name or an unknown character a
  default, so players on 0.2.1 can join without breaking the match for the others. The startup connection
  can no longer join your own server as a second player.
- A malformed or hostile message (a bad position, a name with control characters, a room with base numbers the
  map doesn't have, a huge number) is dropped and logged, on the server and on the client, instead of closing
  every player's game. If a message still can't be handled, you leave the server with a notice instead of the
  game closing. Names are cut to 32 characters. The server keeps simulating a room after a failed tick.
- A guest's button on the room page is READY / UNREADY again until the match starts, and JOIN GAME only when
  the match is already running. It always said JOIN GAME, and a ready guest could not take it back.
- PLAY OFFLINE after hosting or connecting uses the name and character you chose, and a zombie sent twice
  is not added twice. Esc and Leave Room on the room page leave the server when the connection is
  closed.
- Mobs no longer walk through walls online or get stuck on them offline. They now steer
  around walls to their target with one flow-field pathfinder that the server and the offline AI
  share (`src/gameplay/pathfinding.py`, see `docs/decisions/0002-mob-pathfinding.md`), and the
  server stops mobs at walls. The server loads each room's walls from its map, so a room needs
  an existing map name (`!CREATE_ROOM` with an unknown map is refused). A mob that spawns inside
  a wall is moved to the nearest open cell. Entities now keep movement steps smaller than a
  pixel instead of dropping them.
- A client that sends SHOOT or UPDATE_PLAYER without being in a room no longer raises in the server's
  message handler; the message is dropped.

## [0.2.1] – 2026-10-24

### Added

- Tests for the modules that had no coverage, including the dedicated server's logic, which is now
  importable on Linux.
- A smoke test that boots the game headlessly through its real `run()`, splash included.

### Changed

- Startup now opens with the shared splash all the sibling games use: the publisher clip, then
  the pygame logo.
- pygamine updated to 0.19.0, now at `vectorviolet/pygamine`; repo links point at `vectorviolet`.

## [0.2.0] – 2026-08-12

### Added

- `engine-tests` CI job running `pygamine`'s own test suite.

### Changed

- Renamed the `pygame_core` submodule/dependency to `pygamine`; rebased `gameplay.Camera` onto
  `pygamine.Camera` instead of duplicating it.

### Fixed

- A real broken import in `tools/online_test.py`, plus stale doc references.
- A redundant `sys.path` hack in `tests/test_camera.py`.

## [0.1.6] – 2026-07-09

- Hide desktop-only settings on Android; warn instead of block hosting.
- Renamed the built APK to match the desktop asset naming pattern.

## [0.1.5] – 2026-07-08

- Attach the Android APK to the GitHub Release too.
- `buildozer` now reads the app version from `pyproject.toml` instead of duplicating it.

## [0.1.4] – 2026-07-08

- Publish the debug APK to itch.io's Android channel on tag push.

## [0.1.3] – 2026-07-08

- Fixed the Android build pipeline (buildozer container patches, `hostpython3` recipe override,
  `patchelf`).

## [0.1.2] – 2026-07-08

- Settings menu: window mode/resolution and SFX/BGM volume, persisted.
- Startup splash screen; itch.io/storefront cover art.

## [0.1.1] – 2026-07-07

- Desktop PyInstaller build + release automation; itch.io publish automation.
- Real in-game screenshots plus a headless capture harness for storefront assets.

## [0.1.0] – 2026-06-15

Initial release. Multiplayer top-down survival shooter with server-authoritative mobs, a lobby/room
system, join-in-progress, a death screen with respawn, and Android touch-control support.
