"""Which files do the vcsh repos track?

A file the engine writes must not also be tracked: git would rewrite it at
checkout (before any hook runs) and watchers would see the unassembled state.
"""

import os
import subprocess
from pathlib import Path


def tracked_files(repo_dir: Path, home: Path | None = None) -> dict[str, str]:
    """Absolute path -> repo name, for every file tracked by any vcsh repo."""
    home = home or Path.home()
    out: dict[str, str] = {}
    if not repo_dir.is_dir():
        return out
    # Inside a git hook GIT_DIR and friends point at the repo being operated on.
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    for gitdir in sorted(repo_dir.glob("*.git")):
        proc = subprocess.run(
            ["git", f"--git-dir={gitdir}", f"--work-tree={home}", "ls-files", "-z"],
            cwd=home,
            env=env,
            capture_output=True,
        )
        if proc.returncode != 0:
            continue
        for rel in proc.stdout.decode(errors="replace").split("\0"):
            if rel:
                out[str(home / rel)] = gitdir.name.removesuffix(".git")
    return out
