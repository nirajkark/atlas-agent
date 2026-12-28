"""AI Gateway key loader: environment first, then repo root `.env`, then service `.env`.

Never reads cross-sibling service `.env` files, and never prints or logs the key.
"""

from __future__ import annotations

import os
import pathlib


class MissingApiKeyError(RuntimeError):
    """Raised when `AIGW_API_KEY` is missing from environment and candidate `.env` files."""



def parse_env_file(text: str) -> dict[str, str]:
    """Parse a standard `.env` file line-by-line (ignores comments, strips matching quotes)."""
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


def _find_repo_root(start: pathlib.Path) -> pathlib.Path:
    """Locate the workspace root containing `[tool.uv.workspace]` or `.git`."""
    cur = start.resolve()
    if cur.is_file():
        cur = cur.parent
    for candidate in (cur, *cur.parents):
        pyproject = candidate / "pyproject.toml"
        if pyproject.is_file():
            try:
                if "[tool.uv.workspace]" in pyproject.read_text():
                    return candidate
            except OSError:
                pass
        if (candidate / ".git").exists():
            return candidate
    return cur


def default_env_files(
    service_dir: pathlib.Path | None = None,
    *,
    repo_root: pathlib.Path | None = None,
) -> tuple[pathlib.Path, ...]:
    """Return ordered `.env` candidates: repo root `.env`, then `service_dir / '.env'`.

    Never includes sibling service directories.
    """
    if repo_root is not None:
        root = repo_root.resolve()
    elif service_dir is not None:
        root = _find_repo_root(service_dir)
    else:
        root = _find_repo_root(pathlib.Path(__file__))

    files: list[pathlib.Path] = [root / ".env"]
    if service_dir is not None:
        svc_env = service_dir.resolve() / ".env"
        if svc_env != files[0]:
            files.append(svc_env)
    return tuple(files)


def load_key(
    *env_files: pathlib.Path,
    service_dir: pathlib.Path | None = None,
) -> str:
    """Return `AIGW_API_KEY` from `os.environ` or the first `.env` file defining it."""
    if os.environ.get("AIGW_API_KEY"):
        return os.environ["AIGW_API_KEY"]
    candidates = env_files or default_env_files(service_dir=service_dir)
    for f in candidates:
        if f.exists():
            env = parse_env_file(f.read_text())
            if env.get("AIGW_API_KEY"):
                return env["AIGW_API_KEY"]
    raise MissingApiKeyError(
        "AIGW_API_KEY not found (environment or "
        + ", ".join(str(f) for f in candidates)
        + ")"
    )


__all__ = [
    "MissingApiKeyError",
    "default_env_files",
    "load_key",
    "parse_env_file",
]
