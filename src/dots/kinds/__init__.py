"""Registry of node kinds."""

from .base import Kind
from .cmd import CmdKind
from .copy import CopyKind
from .symlink import SymlinkKind
from .tomlmerge import TomlMergeKind

registry: dict[str, Kind] = {k.name: k for k in (CopyKind(), SymlinkKind(), TomlMergeKind(), CmdKind())}
