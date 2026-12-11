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

`SaveStore("settings")` (pygamine) writes `saves/settings.json` (window mode, size, both volumes) in the
current folder, written by `Game._save_settings` (leaving the settings page, `Game.exit()`). A script of your own that
builds a `Game()` and calls `exit()` or leaves the settings page overwrites the real settings; don't. The smoke test and the tests write none (`saves/` is git-ignored).
