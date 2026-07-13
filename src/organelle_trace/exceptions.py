class OrganelleTraceError(RuntimeError):
    """Base exception for expected analysis failures."""


class ConfigurationError(OrganelleTraceError):
    """Raised when a configuration is incomplete or inconsistent."""


class MetadataError(OrganelleTraceError):
    """Raised when image dimensions or metadata cannot be resolved safely."""


class OptionalDependencyError(OrganelleTraceError):
    """Raised when an explicitly requested optional backend is unavailable."""

