"""XDG locations and ``@token`` / ``~`` / ``$VAR`` expansion for manifest paths."""

import os
import re
from pathlib import Path

_TOKEN = re.compile(r"@(host|state|cache|config)(?![A-Za-z0-9_])")


def _xdg(var: str, default: str) -> Path:
    return Path(os.environ.get(var) or Path.home() / default)


def config_home() -> Path:
    return _xdg("XDG_CONFIG_HOME", ".config")


def config_file() -> Path:
    env = os.environ.get("DOTS_CONFIG")
    return Path(env) if env else config_home() / "dots" / "config.toml"


def state_dir() -> Path:
    env = os.environ.get("DOTS_STATE_DIR")
    return Path(env) if env else _xdg("XDG_STATE_HOME", ".local/state") / "dots"


def cache_dir() -> Path:
    env = os.environ.get("DOTS_CACHE_DIR")
    return Path(env) if env else _xdg("XDG_CACHE_HOME", ".cache") / "dots"


def vcsh_repo_dir() -> Path:
    env = os.environ.get("DOTS_VCSH_DIR")
    return Path(env) if env else config_home() / "vcsh" / "repo.d"


class Expander:
    """Expand ``@host @state @cache @config``, then ``$VAR``, then ``~``."""

    def __init__(self, host: str, state: Path, cache: Path, config: Path):
        self.vars = {
            "host": host,
            "state": str(state),
            "cache": str(cache),
            "config": str(config),
        }

    def tokens(self, text: str) -> str:
        """Substitute only the ``@`` tokens (for command lines, which the shell expands)."""
        return _TOKEN.sub(lambda m: self.vars[m.group(1)], text)

    def __call__(self, text: str) -> str:
        return os.path.expanduser(os.path.expandvars(self.tokens(text)))
