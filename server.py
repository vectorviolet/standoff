import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(_ROOT / "src"))
sys.path.insert(0, str(_ROOT / "src" / "pygamine"))

from pygamine.app import logs

from util.constants import GAME_NAME
from util.session_log import start_session_log


def main() -> None:
    from app.server_app import Application  # here, so a failing import is logged too

    Application().start()
    logs.end_session()  # the window was closed: not a crash


if __name__ == "__main__":
    start_session_log(f"{GAME_NAME}-server")
    logs.run_guarded(main)
