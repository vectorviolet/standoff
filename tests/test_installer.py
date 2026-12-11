"""The Windows installer script (packaging/standoff.iss) stays in step with the game."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ISS = (ROOT / "packaging" / "standoff.iss").read_text(encoding="utf-8")


def _installer_languages() -> set[str]:
    section = re.search(r"^\[Languages\]\n(.*?)(?=^\[|\Z)", ISS, re.M | re.S)
    assert section, "packaging/standoff.iss has no [Languages] section"
    return set(re.findall(r'^Name:\s*"([^"]+)"', section.group(1), re.M))


def test_installer_is_english_only_like_the_game():
    # The game has no translations (no config/lang); add the installer's languages together
    # with the game's.
    assert not (ROOT / "config" / "lang").exists()
    assert _installer_languages() == {"en"}


def test_installer_has_a_folder_page():
    assert re.search(r"^DisableDirPage=no$", ISS, re.M)


def test_installer_packs_the_pyinstaller_onedir_output():
    assert r'Source: "..\dist\standoff\*"' in ISS
    assert "recursesubdirs" in ISS


def test_installer_names_the_exe_the_spec_builds():
    assert '#define MyExeName "standoff.exe"' in ISS
    assert 'name="standoff"' in (ROOT / "standoff.spec").read_text(encoding="utf-8")


def test_installer_only_wipes_internal_in_its_own_install():
    """A folder the player picked that holds another program's _internal is never wiped."""
    assert r'Name: "{app}\_internal"; Check: IsOurInstall' in ISS
    assert "function IsOurInstall: Boolean;" in ISS
