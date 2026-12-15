# CLAUDE.md

This file guides Claude Code in this repo. Setup, run, test and lint commands: README, CONTRIBUTING.md, `pyproject.toml`, CI.
The module layout and the tour of the code: `docs/ARCHITECTURE.md` and the code.

**Asset sources:** every file under `assets/` must be listed in `assets/SOURCES.yaml` with its
source pack (or `own`) and its original file name. Each pack needs its license text in
`licenses/assets/<slug>.txt`. CREDITS.md's asset section is generated from `SOURCES.yaml` by
`uv run python scripts/gen_credits.py`; don't edit it by hand. `tests/test_sources.py` enforces all of this.
Never add an asset whose origin and license you can't state. See README's "Asset sources".

**Credits page:** the in-game CREDITS page (`credits` panel in `config/panels.yaml`) writes its
entries by hand; when an asset pack is added to `assets/SOURCES.yaml`, add its line there
(`tests/test_credits_page.py` checks every pack is listed).

**Devlog and ADRs:** every feature or design-decision PR adds or updates an entry in
`docs/devlog/` (`YYYY-MM-DD-short-title.md`); architecture choices get an ADR in
`docs/decisions/` (`NNNN-short-title.md`). Each entry carries an `<!-- index | refs: #N, PR #M -->`
comment right under its heading (see the READMEs' templates). The index tables in both READMEs are
generated: add your entry file, run `uv run python -m pygamine.devtools.devlog_index gen`, and never edit the tables by
hand. `tests/test_devlog_index.py` fails in CI if a table is out of date.

**Store page:** the itch.io page's settings are `docs/store/store.yaml`; `docs/store/description.html`
and `CHECKLIST.md` are generated from it by `uv run python scripts/gen_store.py gen` (pygamine's store tool;
the script only holds its config and the known gaps of `drift`; never edit the generated files by hand;
`tests/test_store.py` fails when they're stale or the YAML disagrees with the repo). A change players see
updates the YAML in the same PR; the owner pastes. `uv run python scripts/gen_store.py drift` compares the
public page (weekly workflow, pygamine's reusable one, pinned to a commit). See `docs/store/README.md`.

**README media:** `docs/preview.gif` and `docs/screenshots/01-03` come from
`uv run --group dev python scripts/capture_readme.py` (headless, seeded, settings in a temp folder). A PR
that changes how the game looks reruns it and commits the changed pictures.

**Type check and spelling:** CI also runs `mypy` (lenient, `src/` only) and `codespell` (typos plus
British to American spelling; the word list is shared from pygamine's submodule, so the submodule
must be checked out). Fix the type or spelling; real words go in `ignore-words-list` with a reason.
Optional types are fixed at the source; use asserts, not silent `if x is None` guards.

**Code style:** run `uv run --group dev ruff format .` and `uv run --group dev ruff check .` before
every commit. Keep pure reformatting out of feature commits; a repo-wide reformat goes in its own
commit, with its hash added to `.git-blame-ignore-revs`.

## Architecture notes

`src/pygamine/` is a git submodule shared with other games: **changes there affect all of them.**

### YAML-driven UI

Menu pages, buttons and layout are declared in `config/panels.yaml`. Python code doesn't hard-code
widget positions for them. The in-code objects (character preview, room slots, room action button,
room rows) are built in `LobbyScene._build_dynamic_objects` and scaled the same way.
Buttons are `pill` (`ellipse_button`): red by default, blue on hover; a button's label is baked into
its image, not a child object.

### Saves

`SaveStore("settings")` (pygamine) writes `settings.json` (window mode, size, both volumes), written by
`Game._save_settings` (leaving the settings page, `Game.exit()`). `SaveStore("progress")` writes `progress.json` (the best wave, `Game.record_wave`, saved the moment a wave is reached) in the same folder. From source it is `saves/` in the current
folder; a packaged build (PyInstaller) uses the user data folder (`packaged_data_dir("standoff", "saves")`,
`%APPDATA%\VectorViolet\standoff\saves` on Windows), chosen in `Game._make_store`. A script of your
own that builds a `Game()` and calls `exit()` or leaves the settings page overwrites the real settings; don't.
The smoke test writes none and `tests/conftest.py` moves `SaveStore`'s default into a temp folder (`saves/` is git-ignored).

### Version label

`Game.version_label` is pygamine's `VersionLabel`: `v0.2.1` packaged, `v0.2.1-dev` from source, read from
`pyproject.toml` (bundled by `standoff.spec`). `Game.draw` draws it on the menus only, never during a match;
it is hidden on Android, whose APK has no `pyproject.toml`.

### Releases

A `v*` tag runs `release.yml`: PyInstaller zips for three OSes, the Windows installer
(`packaging/standoff.iss`), then one GitHub release with every file. The `publish-itch` job pushes the desktop zips to itch.io
(`BUTLER_API_KEY` repo secret), and after the release `android.yml` builds the APK, attaches it and pushes
it to the `android` channel. `CONTRIBUTING.md` has the commands.
