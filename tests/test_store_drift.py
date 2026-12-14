"""pygamine's store drift tool reads the facts of the public itch.io page (a saved copy
in tests/fixtures) and reports per field where docs/store/store.yaml differs. The checks
are pygamine's (`StoreDriftChecks`); this file adds what the saved page says. It does not
compare the saved page with store.yaml: the live page changes when the owner pastes, and
store.yaml edits must not be blocked by an old copy."""

import re
import subprocess

import pytest
from pygamine.devtools import store_drift
from pygamine.devtools.store_testing import StoreDriftChecks
from tooling_config import ROOT, STORE_CONFIG, STORE_SCRIPT


class TestStoreDrift(StoreDriftChecks):
    config = STORE_CONFIG
    fixture = ROOT / "tests" / "fixtures" / "itch_standoff.html"

    @pytest.fixture
    def page(self, data):
        text = self.fixture.read_text(encoding="utf-8")
        return store_drift.parse_page(text, data["ai_disclosure"]["uses_ai"])

    @staticmethod
    def test_parses_the_saved_page(page):
        assert page["title"] == "Standoff"
        assert page["tagline"] == (
            "A co-op top-down zombie shooter. Host a room, grab a friend, "
            "survive the swarm."
        )
        assert page["status"] == ["Released"]
        assert page["platforms"] == ["Windows", "macOS", "Linux", "Android"]
        assert page["genre"] == ["Shooter", "Action"]
        assert page["ai_kinds"] == ["AI Assisted", "Code", "Graphics", "Text"]
        assert page["ai_statement"].startswith(
            "Built with Claude Code as a coding assistant"
        )
        assert page["description"].startswith(
            "Survive the swarm Standoff is a top-down zombie shooter"
        )
        assert "https://github.com/vectorviolet/standoff" in page["links"]

    @staticmethod
    def test_android_is_a_known_difference_not_drift(page, data, version):
        """The page lists Android, which store.yaml can't (pygamine#124): the script's
        `drift` must not report it, and must still report other platforms."""
        fields = lambda want: [  # noqa: E731
            line.split("**")[1]
            for line in store_drift.compare(want, page, "docs/store/description.html")
        ]
        assert "platforms" in fields(store_drift.expected(data, version))
        with_android = STORE_SCRIPT.expected_with_android(data, version)
        assert "platforms" not in fields(with_android)
        with_android["platforms"].append("Web")
        assert "platforms" in fields(with_android)

    @staticmethod
    def test_the_script_applies_the_android_difference_only_when_run(data, version):
        """Importing the script leaves the tool alone (the shared tests compare a page
        built from the YAML, which has no Android)."""
        assert store_drift.expected(data, version)["platforms"] == data["platforms"]


def test_the_drift_workflow_is_pinned_to_the_submodule_commit():
    """A pygamine bump must move the workflow's ref and `pygamine-ref` with the submodule."""
    listing = subprocess.run(
        ["git", "ls-files", "--stage", "src/pygamine"],
        cwd=ROOT,
        capture_output=True,
        text=True,
    )
    if listing.returncode != 0 or not listing.stdout:
        pytest.skip("not a git checkout with the pygamine submodule")
    gitlink = listing.stdout.split()[1]
    text = (ROOT / ".github" / "workflows" / "store-drift.yml").read_text(
        encoding="utf-8"
    )
    uses = re.search(r"store-drift\.yml@(\S+)", text)
    ref = re.search(r"^\s*pygamine-ref:\s*(\S+)", text, re.MULTILINE)
    assert uses and ref
    assert uses.group(1) == ref.group(1) == gitlink
