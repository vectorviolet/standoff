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

## Building a standalone bundle

See the README's [desktop bundle](README.md#building-a-standalone-desktop-bundle) section.
A release goes through a "Release x.y.z" PR (version and changelog), then the owner tags the
merged commit `vx.y.z`; the tag triggers `.github/workflows/release.yml`.
