"""Load the DAQ-1 and DAQ-2 servers side by side.

Both are files called server.py with their own local modules (DAQ-1: webis; DAQ-2: catalog,
pbeast, series, timeutil, timeline, errors, replay), so each is loaded under its own name and
its folder is put on the import path for its local modules. No local module name is shared.
"""

import importlib.util
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parent.parent
FOLDERS = {"daq1_server": ROOT / "daq1", "daq2_server": ROOT / "daq2"}


def load(name: str):
    """The server module `name` (daq1_server or daq2_server), loaded once."""
    if name in sys.modules:
        return sys.modules[name]
    folder = FOLDERS[name]
    if str(folder) not in sys.path:
        sys.path.insert(0, str(folder))
    spec = importlib.util.spec_from_file_location(name, folder / "server.py")
    mod = importlib.util.module_from_spec(spec)
    sys.modules[name] = mod
    spec.loader.exec_module(mod)
    return mod


def daq1():
    return load("daq1_server")


def daq2():
    return load("daq2_server")
