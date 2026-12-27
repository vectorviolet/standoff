"""Starts the session log and crash report (pygamine's `logs`) for an entry point."""

from pygamine import game_version
from pygamine.app import logs

from gameplay.controls import is_android
from util.constants import GAME_NAME


def start_session_log(game: str = GAME_NAME) -> None:
    """Call first in an entry point, then run the program through `logs.run_guarded`.

    The version is the version label's text. The APK has no `pyproject.toml` to read it
    from (see `Game.version_label`), so Android logs "unknown version"."""
    logs.setup(game, "unknown version" if is_android() else game_version())
