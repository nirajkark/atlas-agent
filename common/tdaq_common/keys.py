"""The AI Gateway key: from the environment, else from the first .env file that has it.

The key is never printed or logged.
"""

import os
import pathlib


def parse_env_file(text: str) -> dict[str, str]:
    """Parse a standard .env file line-by-line (ignores comments, strips matching quotes)."""
    env: dict[str, str] = {}
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export ") and "=" in line[7:]:
            line = line[7:].strip()
        if "=" not in line:
            continue
        k, v = line.split("=", 1)
        k, v = k.strip(), v.strip()
        if not k:
            continue
        if len(v) >= 2 and v[0] == v[-1] and v[0] in ("'", '"'):
            v = v[1:-1]
        env[k] = v
    return env


def load_key(*env_files: pathlib.Path) -> str:
    if os.environ.get("AIGW_API_KEY"):
        return os.environ["AIGW_API_KEY"]
    for f in env_files:
        if f.exists():
            env = parse_env_file(f.read_text())
            if env.get("AIGW_API_KEY"):
                return env["AIGW_API_KEY"]
    raise SystemExit("AIGW_API_KEY not found (environment or " +
                     ", ".join(str(f) for f in env_files) + ")")
