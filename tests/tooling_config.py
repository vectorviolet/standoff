"""The config of pygamine's store tool for this game's tests. It is the one in
scripts/gen_store.py, so the generator name the tests check is the one the script writes
into CHECKLIST.md."""

import importlib.util
from pathlib import Path
from types import ModuleType

from pygamine.devtools.store import StoreConfig

ROOT = Path(__file__).resolve().parent.parent


def _load_store_script() -> ModuleType:
    spec = importlib.util.spec_from_file_location(
        "gen_store", ROOT / "scripts" / "gen_store.py"
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


STORE_SCRIPT = _load_store_script()
STORE_CONFIG = STORE_SCRIPT.CONFIG
assert isinstance(STORE_CONFIG, StoreConfig)
