"""Render the itch.io page's description and checklist from docs/store/store.yaml.

    uv run python scripts/gen_store.py gen      # rewrite the generated files
    uv run python scripts/gen_store.py check    # exit 1 if one is out of date
    uv run python scripts/gen_store.py drift    # compare the public page with the YAML

itch.io has no API for editing a game page, so the owner pastes the output by hand.
The tool is pygamine's (`pygamine.devtools.store`, ADR 0009); this file holds the config and
one known difference for `drift`. It exists because CHECKLIST.md prints the command that
regenerates it, and the module's own command line always prints the default script name.
"""

from pathlib import Path
from typing import Any

from pygamine.devtools import store_drift
from pygamine.devtools.store import StoreConfig, main

ROOT = Path(__file__).resolve().parent.parent

CONFIG = StoreConfig(root=ROOT, generator="scripts/gen_store.py gen")

# The page also lists Android (the APK comes from android.yml's `android` channel). The store
# tool only knows release.yml's channels, so store.yaml can't list it (pygamine#124). Until it
# can, `drift` treats Android as an expected platform instead of reporting it every week.
EXTRA_PLATFORMS = ["Android"]


def expected_with_android(data: dict[str, Any], version: str) -> dict[str, Any]:
    want = _expected(data, version)
    want["platforms"] = [*want["platforms"], *EXTRA_PLATFORMS]
    return want


_expected = store_drift.expected
_parse_page = store_drift.parse_page


def parse_page_without_ai_statement(page: str, uses_ai: bool = True) -> dict[str, Any]:
    """The live page has no AI disclosure statement yet, and the tool refuses to read a page
    without one when store.yaml declares AI use (exit 2, no issue). Read it anyway: the missing
    statement then shows up as a differing `ai_statement` in the issue, with the other fields.
    Remove this (and its use in `run`) once the owner has pasted the statement."""
    return _parse_page(page, uses_ai=False)


def run(argv: list[str] | None = None) -> int:
    """The store tool's command line, with the two known gaps of `drift` applied."""
    store_drift.expected = expected_with_android
    store_drift.parse_page = parse_page_without_ai_statement
    return main(argv, config=CONFIG)


if __name__ == "__main__":
    raise SystemExit(run())
