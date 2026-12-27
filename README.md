<h1 align="center">
  <img src="docs/store/cover_itchio.png" alt="Standoff: top-down multiplayer vs zombies" width="630">
</h1>

<div align="center">

[![CI](https://github.com/vectorviolet/standoff/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/vectorviolet/standoff/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/vectorviolet/standoff)](https://github.com/vectorviolet/standoff/releases/latest)
[![License: MIT](https://img.shields.io/github/license/vectorviolet/standoff)](LICENSE)
[![Coverage](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/vectorviolet/standoff/badges/coverage.json)](https://github.com/vectorviolet/standoff/actions/workflows/ci.yml)
[![Python 3.12+ | pygame-ce](https://img.shields.io/badge/python-3.12%2B%20%7C%20pygame--ce-3776AB?logo=python&logoColor=white)](https://github.com/pygame-community/pygame-ce)

</div>

Standoff is a top-down zombie shooter you can play alone or with up to three friends: pick a character, host a room or join one, then move, aim and shoot your way through the swarm. Built with [pygame-ce](https://github.com/pygame-community/pygame-ce) on the author's own [pygamine](https://github.com/vectorviolet/pygamine) engine layer.

![A player shooting at zombies that close in on the base, between houses](docs/preview.gif)

## Gameplay

Enter a name, pick one of 8 characters, then choose how to play: **PLAY OFFLINE** for a solo match, **HOST** to run a room on your own computer, or **CONNECT** to join a friend's. In a room, the host starts the match; everyone else can also join one that is already running. The match is set in the Outpost, a small town with a base in the middle that everyone protects. The base is solid, like a wall. Zombies come in from the edges of the map and head for the base, steering around the houses and the base itself, and turn on any player who gets close. A zombie in reach stops, winds up with a short lunge and then bites once, so you can dodge by stepping away; the base has 1000 HP and every zombie at it bites it about once a second. Zombies come in waves, each bigger, tougher and faster than the last, with a 30 second break between them. Fast green runners join from wave 3, big dark tanks from wave 5, and every tenth wave brings a boss with its own health bar. A normal kill pays you 5 coins, a runner 5, a tank 20 and a boss 100; in a break press `Tab` (or the SHOP button) to spend them on repairing the base, a stronger gun, a faster gun, more health, a machine gun or a shotgun (bought once; the number keys, the mouse wheel or an Android button switch guns). Every character also has a perk, shown under the picture when you pick one. Shoot to hold them off (the gun kicks back as it fires) and keep the base standing: when it falls, the match is over and the screen shows the wave you reached and how long you survived; the main menu keeps your best wave. If you go down you can respawn after a few seconds, or spectate a teammate.

## Features

- 8 playable characters, each with a perk (more damage, speed, health or fire rate), WASD and mouse aim, hold the button to keep firing.
- Three guns: the pistol, and a machine gun and a shotgun you buy in the shop.
- Online rooms for up to 4 players, with a room browser and join in progress, or solo play offline.
- A small town to defend: houses to hide in, a shared base with an HP bar, and the wave you reached when it falls.
- Endless waves of zombies, a break between them and a shop (coins from kills) for repairs and upgrades.
- Zombies that head for the base, chase a player who comes close and path around walls; runners, tanks and a boss every tenth wave.
- Shots, hits and deaths have their own sounds, quieter the farther away they are.
- Respawn after a few seconds, or spectate a teammate.
- On-screen touch controls on Android.
- Settings for the window mode and size and the sound effect and music volumes.

## Screenshots

| Main menu | Character select | Gameplay |
|-----------|------------------|----------|
| ![](docs/screenshots/01_main_menu.png) | ![](docs/screenshots/02_character_select.png) | ![](docs/screenshots/03_gameplay.png) |

## Controls

| Action | Input |
|---|---|
| Move | WASD / Arrow keys |
| Aim | Mouse |
| Shoot | Left click (hold to keep firing) |
| Shop (in a break between waves) | Tab or the SHOP button; 1 to 6 buy an item; Tab or Esc closes it |
| Switch weapon | 1 pistol, 2 machine gun, 3 shotgun (when you own it), or the mouse wheel |
| Build mode (barricades) | B turns it on or off: a grid shows, left click queues a barricade on a tile (30 coins, paid when it is built; at most 10 in a room), right click removes a queued one, and your character walks to each tile in order and builds it. Moving by hand stops the walk; B resumes it. Esc (or B again) leaves build mode, gives you the gun back and the character keeps building the queue in the background. No shooting while build mode is on |
| Ready for the next wave (in a break) | N marks you ready, N again takes it back; when every living player is ready the next wave starts at once |
| Pause | The pause button, top left |
| Leave the match (back to the menu) | Esc (closes the shop, then build mode, first) |
| Fullscreen | F11 |
| Android | On-screen joystick; the game aims at the nearest zombie, a button fires, the crate button next to it turns build mode on (then tap a tile to queue or remove a barricade), the one above the fire button switches weapons, and in a break the GO button above the crate button marks you ready |

## Multiplayer

One player hosts: choose **HOST** and then **CREATE ROOM**. The others choose **CONNECT**, type the host's IP address (the port is 5050) and pick the room in the browser, or type its room ID for a private room. On the same network the clients reach the host directly. Over the internet the host's port 5050 has to be reachable from outside: a mesh VPN such as [Tailscale](https://tailscale.com/) (encrypted, no port forwarding), a tunnel such as [playit.gg](https://playit.gg/), or router port forwarding all work. To run a server without playing, see [CONTRIBUTING.md](CONTRIBUTING.md#dedicated-server).

## Download

[![Available on itch.io](https://static.itch.io/images/badge.svg)](https://umutcanekinci.itch.io/standoff)

Grab a ready-to-play build for your OS from [itch.io](https://umutcanekinci.itch.io/standoff) or the [latest GitHub release](https://github.com/vectorviolet/standoff/releases/latest) — no Python required. On Windows, run the installer, or unzip and run:

| OS | Run |
|----|-----|
| Windows | Run `standoff-windows-setup.exe` (choose the install folder, e.g. `C:\Games`; it adds a Start Menu shortcut and, if you tick it, a desktop one), or extract `standoff-windows.zip` and run `standoff.exe` |
| macOS | Extract `standoff-macos.zip`, open `Standoff.app` |
| Linux | Extract `standoff-linux.zip`, run `./standoff/standoff` |
| Android | Install `standoff-android-debug.apk` (allow installing from unknown sources); it plays as a client and connects to a host on your network |

> macOS Gatekeeper: the app is unsigned, so the first launch needs **right-click → Open** (or `xattr -dr com.apple.quarantine Standoff.app`).
>
> Windows SmartScreen: the app is unsigned, so the first launch shows **"Windows protected your PC."** Click **More info → Run anyway**. This is Microsoft's download-reputation check, not a virus warning — brand-new unsigned executables always trigger it. The installer is unsigned too and shows the same warning.

**Where your settings are.** Standoff has no saved games; it keeps your window mode and size and your volumes. The downloaded game keeps them in your user-data folder, so they survive an uninstall or an update: `%APPDATA%\VectorViolet\standoff\saves` on Windows, `~/Library/Application Support/VectorViolet/standoff/saves` on macOS, `~/.local/share/VectorViolet/standoff/saves` on Linux (`$XDG_DATA_HOME` if set). Running from source keeps them in a `saves/` folder in the project. Settings from older downloads are not moved over: they were in the `saves` folder inside the old game folder, so set them again once.

## Logs

The game writes a log file for every run and keeps the newest 10. It has what you need to report a problem: the version, connections, rooms, matches and, after a crash, the error. When the game crashes it shows a message with the log's location, and the next start says so too.

**SETTINGS > LOGS** opens the folder. The downloaded game keeps it in your user-data folder:

| OS | Folder |
|----|--------|
| Windows | `%APPDATA%\VectorViolet\standoff\logs` |
| macOS | `~/Library/Application Support/VectorViolet/standoff/logs` |
| Linux | `~/.local/share/VectorViolet/standoff/logs` (under `$XDG_DATA_HOME` if set) |

Running from source writes to a `logs/` folder in the project; the dedicated server (`server.py`) writes to a `logs/` folder in the folder you start it from, with `standoff-server` in the first lines. From source, when both are started in the project folder, the client and `server.py` share `logs/`, so the crash notice and the 10-file limit cover both (packaged builds keep separate folders); see [vectorviolet/pygamine#134](https://github.com/vectorviolet/pygamine/issues/134). On Android the files are in the app's private storage, so there is no button.

**Reporting a bug:** open an [issue](https://github.com/vectorviolet/standoff/issues) and attach the log of the run where it happened (the file names are the start times in UTC). Nothing is uploaded by itself. A log can contain player names and IP addresses, so look through it before you attach it.

## Running from source

Needs Python 3.12+ and [uv](https://docs.astral.sh/uv/), which also installs the pygamine engine from its submodule.

```bash
git clone --recurse-submodules https://github.com/vectorviolet/standoff.git
cd standoff
uv sync
uv run python __main__.py
```

If you forgot `--recurse-submodules`, or the engine folder is out of step after a pull:
`git submodule update --init` (on Windows, `scripts\sync-pygamine.bat` does the same). Without `uv`: `pip install .` then `python __main__.py` (Windows: `scripts/Standoff.bat`).

Tests, code style, bundles, releases and the dedicated server are in [CONTRIBUTING.md](CONTRIBUTING.md); how the code fits together is in [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Links

- [Devlog](docs/devlog/README.md): every feature and design decision, with screenshots; [decision records](docs/decisions/README.md)
- [Changelog](CHANGELOG.md)
- [Contributing](CONTRIBUTING.md) and [architecture](docs/ARCHITECTURE.md)
- [itch.io page](https://umutcanekinci.itch.io/standoff) and [releases](https://github.com/vectorviolet/standoff/releases)

## Credits

Character and tile art from [Kenney](https://www.kenney.nl/) — [Top-Down Shooter](https://www.kenney.nl/assets/top-down-shooter). UI button sounds from [Kenney UI Pack](https://www.kenney.nl/assets/ui-pack); shot, hurt and death sounds from Kenney's [Sci-Fi Sounds](https://www.kenney.nl/assets/sci-fi-sounds) and [Impact Sounds](https://www.kenney.nl/assets/impact-sounds) (all CC0). The cover (`docs/store/`) was generated by the developer with Google Gemini. See [CREDITS.md](CREDITS.md) for every asset pack and library with its license; it ships with the game, and the CREDITS page in the main menu lists the same packs.

Standoff began years ago as a project following KidsCanCode's
[Tile-based game](https://www.youtube.com/watch?v=3UxnelT9aCo&list=PLsk-HSGFjnaGQq7ybM8Lgkh5EMxUWPm2i)
video series, which is where its developer learned the basics. The game has grown well beyond it since
(networked multiplayer, characters, waves and more), but that series is where it started. Thank you,
KidsCanCode.

## Asset sources

Every file under `assets/` is listed in `assets/SOURCES.yaml` with its source:

- **A pack**, given by its slug (for example `kenney-ui-pack`). The entry also gives the file's
  path inside that pack as `original`. Images built from several pack files list them under
  `composited_from` instead. Edited pack files say what changed under `modified`.
- **`own`**, for files made for this game.
- **`unknown`**, for files whose origin or license isn't confirmed yet. Each needs a `todo` that
  says what to do; the credits list them as "not yet verified".

The `packs` section names each pack, its author, URL, license and what the game uses it for.
Each pack's own license text is in `licenses/assets/<slug>.txt`, and every build ships it.

When you add, replace or remove an asset:

1. Update `assets/SOURCES.yaml`, and add `licenses/assets/<slug>.txt` for any new pack.
2. Run `uv run python scripts/gen_credits.py` to regenerate CREDITS.md's asset section. Don't
   edit that section by hand.
3. Run the tests. `tests/test_sources.py` fails if a file is missing from `SOURCES.yaml`, if a
   listed file doesn't exist, if a pack has no license text, or if CREDITS.md is out of date.

Only ship assets whose license allows bundling them in a distributed game; resolve every
`unknown` entry before the next release.

## Author

[Umutcan Ekinci](https://www.linkedin.com/in/umutcanekinci/)

Built with Claude Code as a coding assistant; the cover was generated with Google Gemini; game design, playtesting and review by me.

## License

This project is licensed under the MIT License — see the [LICENSE](LICENSE) file. The cover in `docs/store/` is also MIT-licensed: it was generated by the owner with Google Gemini.
