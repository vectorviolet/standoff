import os
import sys
from pathlib import Path

_ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(_ROOT / "src"))
sys.path.insert(0, str(_ROOT / "src" / "pygamine"))

# Anchor all cwd-relative asset/config paths to the resource root so the
# desktop client works both from source and from a PyInstaller bundle (see
# util.paths).
from util.paths import resource_root

os.chdir(resource_root())

from pygamine.app import logs

from util.session_log import start_session_log


def main() -> None:
    from app.game import Game  # inside main(), so a failing import is logged too

    Game().run()


if __name__ == "__main__":
    start_session_log()  # after chdir: from source, logs/ is next to saves/
    logs.run_guarded(main)
