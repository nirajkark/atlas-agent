"""The AI Gateway key: from the environment, else from the first .env file that has it.

The key is never printed or logged.
"""

import os
import pathlib


def load_key(*env_files: pathlib.Path) -> str:
    if os.environ.get("AIGW_API_KEY"):
        return os.environ["AIGW_API_KEY"]
    for f in env_files:
        if f.exists():
            env = dict(line.split("=", 1) for line in f.read_text().split() if "=" in line)
            if env.get("AIGW_API_KEY"):
                return env["AIGW_API_KEY"]
    raise SystemExit("AIGW_API_KEY not found (environment or " +
                     ", ".join(str(f) for f in env_files) + ")")
