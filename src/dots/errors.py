"""Exception types shared across dots modules."""


class DotsError(Exception):
    """Base for all expected, user-facing errors."""


class ConfigError(DotsError):
    """The manifest is invalid."""


class SelectorError(ConfigError):
    """A host selector expression could not be parsed."""


class NodeError(DotsError):
    """A node could not be evaluated or applied."""


class LockTimeout(DotsError):
    """A lock could not be acquired in time."""
