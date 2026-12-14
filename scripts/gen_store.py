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


def run(argv: list[str] | None = None) -> int:
    """The store tool's command line, with the known gap of `drift` applied."""
    store_drift.expected = expected_with_android
    return main(argv, config=CONFIG)


if __name__ == "__main__":
    raise SystemExit(run())
