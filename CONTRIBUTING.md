# Contributing to Standoff

How to build, check and change the game. The [README](README.md) is the player-facing front
page, and [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) explains how the code fits together.
`CLAUDE.md` holds only what the code can't tell, for coding agents.

## Setup

Python 3.12+ and [uv](https://docs.astral.sh/uv/) are needed (pygame-ce, pyyaml and the other
dependencies are resolved from `pyproject.toml` and `uv.lock`). The engine is a git submodule:

```bash
git clone --recurse-submodules https://github.com/vectorviolet/standoff.git
cd standoff
uv sync
uv run python __main__.py
```

In a fresh worktree or after a pull that moves the engine, run `git submodule update --init`
(on Windows, `scripts\sync-pygamine.bat` does the same).

## Checks

Run these from the project folder before every commit; CI runs the same:

```bash
uv run --group dev pytest tests/ -q                       # the app's own tests
uv run --group dev pytest tests/ --cov --cov-report=term  # with coverage
SDL_VIDEODRIVER=dummy SDL_AUDIODRIVER=dummy uv run python scripts/smoke_test.py  # boots the game headless
uv run --group dev ruff format --check .                  # formatting (drop --check to reformat)
uv run --group dev ruff check .                           # lint
uv run --group dev mypy                                   # types (lenient, src/ only)
uv run --group dev codespell                              # typos, American English
```

(`SDL_VIDEODRIVER=dummy ...` is bash syntax; in PowerShell set `$env:SDL_VIDEODRIVER = "dummy"`
and `$env:SDL_AUDIODRIVER = "dummy"` first.)

Tests are organized as a pyramid over the networking stack:

- **Unit** (`test_wire.py`, `test_game_server.py` and the rest) — no sockets. Wire-format edge cases and
  game-server command dispatch via fakes. Fast.
- **Integration** (marked `integration`) — real `BaseClient`/`BaseServer` over loopback; the transport
  tests are in pygamine's own suite (`src/pygamine/tests`).
- **End-to-end** (`test_e2e.py`, marked `e2e`) — full `GameServer` + clients.

```bash
uv run --group dev pytest -m "not integration and not e2e"   # fast unit tests only
```

CI (GitHub Actions, `.github/workflows/ci.yml`) runs the **full** suite, plus ruff, mypy, codespell and
the smoke test, on every push to `main` and on PRs into it.

### Performance benchmark

`bench/bench_mobs.py` is a headless capacity benchmark — how many zombies the simulation sustains
before missing the 60 FPS frame budget. It times the per-frame update (AI/physics) and draw separately
for increasing mob counts:

```bash
uv run python bench/bench_mobs.py
```

Numbers are machine-relative — use them to compare before/after an optimization on the same machine,
not as an absolute FPS promise.

### Code style

- **Formatting:** Black-compatible, enforced by `ruff format` (line length 88, double quotes).
- **Lint:** `ruff check`: pyflakes, a return type on every function in `src/`, no-self-use and
  complexity limits (see `[tool.ruff.lint]` in `pyproject.toml`).
- **Spelling:** American English everywhere (code, docs, comments). Real words that codespell
  flags go in `ignore-words-list` in `pyproject.toml`, with a reason.
- The `src/pygamine` submodule is excluded from all of these; it has its own setup and CI.
- The commit that first applied the formatter is in `.git-blame-ignore-revs`. To have `git blame`
  skip it: `git config blame.ignoreRevsFile .git-blame-ignore-revs`.

## Debug keys

Two keys help while developing (pygamine's; they cost nothing while off):

- **F1** shows an info panel at the top right: frame times, window size, current panel, the object
  under the mouse and versions, then Standoff's own lines: the mode, the mouse position, the last
  log line, and in a match the number of players, zombies, bullets and walls.
- **F2** outlines things. In the menus and on the pause and death screens it outlines the buttons
  and panels; in a match it outlines each player and zombie (green, with the box they collide with
  in cyan), walls (magenta), bullets (red) and the pause button. The object under the mouse is yellow with a label.

The reasons are in [the devlog entry](docs/devlog/2026-12-14-debug-keys.md).

## Asset sources

Every file under `assets/` is listed in `assets/SOURCES.yaml`; the README's
[Asset sources](README.md#asset-sources) section has the rules and the steps. Only add assets whose
license allows bundling them in a distributed game (CC0, CC BY or OFL).

## Pull requests, devlog and ADRs

1. Fork, clone with `--recurse-submodules`, and create a branch (`feature/<name>`).
2. Run the checks above. Stage the files you changed by explicit path.
3. Open a pull request. The title is a conventional prefix and a plain description (for example
   "fix: Zombies no longer walk through walls"), without an issue number; link the issue in the
   body with "Closes #N".
4. A feature or design-decision PR adds or updates an entry in [`docs/devlog/`](docs/devlog/README.md)
   (`YYYY-MM-DD-short-title.md`: context, options with screenshots, decision, rejected, result);
   an architecture choice gets an ADR in [`docs/decisions/`](docs/decisions/README.md). Add the file,
   then run `uv run python -m pygamine.devtools.devlog_index gen` to rebuild the index tables (never
   edit them by hand; `tests/test_devlog_index.py` fails when they are stale). Add a line to
   [CHANGELOG.md](CHANGELOG.md) for what players see.
5. `main` is protected: changes land through a pull request whose required checks pass.

## README media

`docs/preview.gif` and `docs/screenshots/01_main_menu.png`, `02_character_select.png` and
`03_gameplay.png` come from the current game with:

```bash
uv run --group dev python scripts/capture_readme.py
```

It runs the game headless with a seeded random generator and a temporary settings folder (never the
real one). The fight in the GIF is staged: the zombies are placed by hand on the Outpost and the player is
steered by a script. A PR that changes how the game looks reruns it and commits the changed pictures.
The pictures stay at full 1920x1080.

## Store page

The itch.io page's settings are `docs/store/store.yaml`; `docs/store/description.html` and
`CHECKLIST.md` are generated from it with `uv run python scripts/gen_store.py gen`, and the page is
edited by hand from them. See [docs/store/README.md](docs/store/README.md).

## Dedicated server

The host normally runs the room from the game itself (HOST). To run a server without playing, start the
dedicated server window:

```bash
uv run python server.py     # or: scripts/server.bat
```

Clients connect to it by IP and port (5050) as usual. What its window shows is also written to a session
log in `logs/`, in the folder you start it from (see README's "Logs").

## Building a standalone desktop bundle

Desktop builds are produced by [PyInstaller](https://pyinstaller.org/) from `standoff.spec`, which bundles
`assets/` and `config/` alongside the executable (onedir) and excludes the tkinter-based server. To build
locally for your current OS:

```bash
uv sync --group build
uv run pyinstaller standoff.spec --noconfirm
```

The result lands in `dist/standoff/` (`dist/Standoff.app` on macOS).

### Cutting a release

A release goes through a "Release x.y.z" PR (version and changelog), then the owner tags the merged
commit `vx.y.z`:

```bash
git tag v0.3.0
git push origin v0.3.0
```

Per-OS bundles for Windows, macOS and Linux are built and published automatically by
[`.github/workflows/release.yml`](.github/workflows/release.yml) when a version tag is pushed. The tag
also builds the Windows installer (`standoff-windows-setup.exe`, from `packaging/standoff.iss`) and
attaches it with the zips. The workflow also pushes each OS build to its
[itch.io](https://umutcanekinci.itch.io/standoff) channel via [Butler](https://itch.io/docs/butler/).
Once the release exists, `release.yml` calls
[`.github/workflows/android.yml`](.github/workflows/android.yml), which builds a debug APK, attaches it
to the Release and pushes it to the `android` channel. Use `release.yml`'s **Run workflow** button to
test the builds without publishing. The Android build itself is described in
[docs/android.md](docs/android.md).
