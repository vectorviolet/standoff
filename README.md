<h1 align="center">Standoff</h1>

<div align="center">

[![CI](https://github.com/vectorviolet/standoff/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/vectorviolet/standoff/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/vectorviolet/standoff)](https://github.com/vectorviolet/standoff/releases/latest)
[![License: MIT](https://img.shields.io/github/license/vectorviolet/standoff)](LICENSE)
[![Coverage](https://img.shields.io/endpoint?url=https://raw.githubusercontent.com/vectorviolet/standoff/badges/coverage.json)](https://github.com/vectorviolet/standoff/actions/workflows/ci.yml)
[![Python 3.12+ | pygame-ce](https://img.shields.io/badge/python-3.12%2B%20%7C%20pygame--ce-3776AB?logo=python&logoColor=white)](https://github.com/pygame-community/pygame-ce)

</div>

Standoff is a 2D networked multiplayer top-down shooter built with [pygame-ce](https://github.com/pygame-community/pygame-ce). Pick a character, host or join a room over the network (or play offline), then move, aim, and shoot your way through waves of zombies on a Tiled-authored map.

![Gameplay](docs/screenshots/03_gameplay.png)

## Gameplay

Enter a name, pick one of **8 characters**, then choose how to play:

- **New Game** — play offline on your own.
- **Create Room** — host an online room others can join (up to **4 players**).
- **Connect** — join an existing room by its room ID.

Players and zombies start with **100 HP**. Zombies home in on the nearest player (falling back to your base when out of range); shooting kicks back and emits a muzzle flash. The camera follows your player around the map.

### Screenshots

| Main menu | Character select | Gameplay |
|-----------|------------------|----------|
| ![](docs/screenshots/01_main_menu.png) | ![](docs/screenshots/02_character_select.png) | ![](docs/screenshots/03_gameplay.png) |

### Characters

`hitman` · `man_blue` · `man_brown` · `man_old` · `robot` · `solider` · `survivor` · `woman_green`

### Controls

| Action | Input |
|---|---|
| Move | `W` `A` `S` `D` or arrow keys |
| Aim | Mouse |
| Shoot | Left click (hold to auto-fire) |
| Back / menu | `Esc` |
| Toggle debug overlay | `F1` |
| Toggle fullscreen | `F11` |

## Multiplayer

The host runs a dedicated server window:

```bash
uv run python server.py     # or: scripts/server.bat
```

Clients launch the game, **Create Room** (host) or **Connect** by room ID (others). On the same LAN, clients connect directly to the host's IP. For play over the internet you'll need to reach the server's TCP port from outside — a mesh VPN like [Tailscale](https://tailscale.com/) (stable, encrypted, no port‑forwarding), a game‑oriented tunnel like [playit.gg](https://playit.gg/), or router port‑forwarding. (A TCP tunnel such as `ngrok` works too, but its free tier hands out a new address each session — fetch it yourself; it's no longer committed to the repo.)

## Download

[![Available on itch.io](https://jessemillar.github.io/available-on-itchio-badge/badge-color.png)](https://umutcanekinci.itch.io/standoff)

Grab a ready-to-play desktop build for your OS from [itch.io](https://umutcanekinci.itch.io/standoff) or the [latest GitHub release](https://github.com/vectorviolet/standoff/releases/latest) — no Python required. Unzip and run:

| OS | Run |
|----|-----|
| Windows | Extract `standoff-windows.zip`, run `standoff.exe` |
| macOS | Extract `standoff-macos.zip`, open `Standoff.app` |
| Linux | Extract `standoff-linux.zip`, run `./standoff/standoff` |

> macOS Gatekeeper: the app is unsigned, so the first launch needs **right-click → Open** (or `xattr -dr com.apple.quarantine Standoff.app`).
>
> Windows SmartScreen: the app is unsigned, so the first launch shows **"Windows protected your PC."** Click **More info → Run anyway**. This is Microsoft's download-reputation check, not a virus warning — brand-new unsigned executables always trigger it.

An Android debug APK is also built on every release — see [`.github/workflows/android.yml`](.github/workflows/android.yml) — and attached to the GitHub release and the itch.io `android` channel.

## Requirements (from source)

- Python 3.12+
- [pygame-ce](https://github.com/pygame-community/pygame-ce), colorama, pyyaml, pytmx (resolved automatically from `pyproject.toml` / `uv.lock`)
- [uv](https://docs.astral.sh/uv/) (optional but recommended)

## Running

```bash
git clone --recurse-submodules https://github.com/vectorviolet/standoff.git
cd standoff
uv sync
uv run python __main__.py
```

If you forgot `--recurse-submodules`: `git submodule update --init`.

Without `uv`: `pip install .` then `python __main__.py` (Windows: `scripts/Standoff.bat`).

## Building a standalone desktop bundle

Desktop builds are produced by [PyInstaller](https://pyinstaller.org/) from `standoff.spec`, which bundles `assets/` and `config/` alongside the executable (onedir) and excludes the tkinter-based server. To build locally for your current OS:

```bash
uv sync --group build
uv run pyinstaller standoff.spec --noconfirm
```

The result lands in `dist/standoff/` (`dist/Standoff.app` on macOS).

### Cutting a desktop release

Per-OS bundles for Windows, macOS, and Linux are built and published automatically by [`.github/workflows/release.yml`](.github/workflows/release.yml) when a version tag is pushed:

```bash
git tag v0.1.0
git push origin v0.1.0
```

The tag also builds the Windows installer (`standoff-windows-setup.exe`, from `packaging/standoff.iss`) and attaches it with the zips. Once the release exists, `release.yml` calls [`.github/workflows/deploy-itch.yml`](.github/workflows/deploy-itch.yml), which pushes the Windows, Linux and macOS builds to the [itch.io](https://umutcanekinci.itch.io/standoff) channels via [Butler](https://itch.io/docs/butler/), and [`.github/workflows/android.yml`](.github/workflows/android.yml), which builds a debug APK, attaches it to the Release and pushes it to the `android` channel. Both itch.io pushes run in the `itch-io` environment and wait for the owner's approval. Use `release.yml`'s **Run workflow** button to test the builds without publishing, or `deploy-itch.yml`'s with a tag to redeploy a release.

## Project layout and architecture

[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) has the folder layout and a tour of the code: scenes, the world, networking and the YAML-driven menus.

## Testing

Tests are organized as a pyramid over the networking stack:

- **Unit** (`test_protocol.py`, `test_game_server.py`) — no sockets. Framing/codec edge cases and game-server command dispatch via fakes. Fast.
- **Integration** (`test_transport.py`, marked `integration`) — real `BaseClient`/`BaseServer` over loopback.
- **End-to-end** (`test_e2e.py`, marked `e2e`) — full `GameServer` + clients.

```bash
uv run --group dev pytest                              # everything
uv run --group dev pytest -m "not integration and not e2e"   # fast unit tests only
```

CI (GitHub Actions, `.github/workflows/ci.yml`) runs the **full** suite, plus ruff, mypy, codespell and the smoke test, on every push to `main` and on PRs into it.

### Performance benchmark

`bench/bench_mobs.py` is a headless capacity benchmark — how many zombies the
simulation sustains before missing the 60 FPS frame budget. It times the per-frame
update (AI/physics) and draw separately for increasing mob counts:

```bash
uv run python bench/bench_mobs.py
```

Numbers are machine-relative — use them to compare before/after an optimization
on the same machine, not as an absolute FPS promise.

Before pushing, run the checks CI does: see [CONTRIBUTING.md](CONTRIBUTING.md#checks).

## Credits

Character and tile art from [Kenney](https://www.kenney.nl/) — [Topdown Shooter](https://www.kenney.nl/assets/topdown-shooter). UI button sounds from [Kenney UI Pack](https://www.kenney.nl/assets/ui-pack); shot, hurt and death sounds from Kenney's [Sci-Fi Sounds](https://www.kenney.nl/assets/sci-fi-sounds) and [Impact Sounds](https://www.kenney.nl/assets/impact-sounds). See [CREDITS.md](CREDITS.md) for every asset pack and library with its license; it ships with the game, and the CREDITS page in the main menu lists the same packs.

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

## Contributing

1. Fork this repository.
2. Clone your fork: `git clone --recurse-submodules https://github.com/<you>/standoff.git`
3. Set up dev tooling: `uv sync --group dev` (see "Before pushing" above for the checks CI runs).
4. Create a branch: `git checkout -b feature/<your-feature>`
5. Commit + push: `git commit -am "<message>" && git push origin feature/<your-feature>`
6. Open a pull request.

## Author

Umutcan Ekinci — [umutcannekinci@gmail.com](mailto:umutcannekinci@gmail.com)

See also the [contributors](https://github.com/vectorviolet/standoff/contributors).

## License

See [LICENSE](LICENSE).
