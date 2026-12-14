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
    # `fixture` stays unset on purpose: the shared layout checks would then parse the saved
    # page with the AI disclosure statement store.yaml declares, and the live page has none
    # yet (the owner adds it from CHECKLIST.md). They use a page built from the YAML instead.
    # After the owner has pasted the page, refresh SAVED_PAGE, set `fixture = SAVED_PAGE`
    # and parse it with `uses_ai` in the `page` fixture.
    SAVED_PAGE = ROOT / "tests" / "fixtures" / "itch_standoff.html"

    @pytest.fixture
    def page(self):
        text = self.SAVED_PAGE.read_text(encoding="utf-8")
        return store_drift.parse_page(text, uses_ai=False)

    @staticmethod
    def test_parses_the_saved_page(page):
        assert page["title"] == "Standoff"
        assert (
            page["tagline"] == "Standoff is a 2D networked multiplayer top-down shooter"
        )
        assert page["status"] == ["On hold"]
        assert page["platforms"] == ["Windows", "macOS", "Linux", "Android"]
        assert page["genre"] == ["Shooter", "Action", "Survival"]
        assert page["ai_kinds"] == ["AI Assisted", "Code"]
        assert page["description"].startswith(
            "Standoff is a 2D networked multiplayer top-down shooter built with pygame-ce"
        )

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

    def test_the_script_reads_the_saved_page_that_has_no_ai_statement(
        self, monkeypatch, capsys
    ):
        """The weekly run must report the real differences (exit 1), not fail with exit 2
        because the live page has no AI disclosure statement yet."""
        monkeypatch.setattr(store_drift, "expected", store_drift.expected)
        monkeypatch.setattr(store_drift, "parse_page", store_drift.parse_page)
        code = STORE_SCRIPT.run(["drift", "--html", str(self.SAVED_PAGE)])
        report = capsys.readouterr().out
        assert code == 1
        assert "**ai_statement**" in report
        assert "**platforms**" not in report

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
