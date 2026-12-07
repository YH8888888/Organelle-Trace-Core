class OrganelleTraceError(RuntimeError):
    """Base exception for expected analysis failures."""


class ConfigurationError(OrganelleTraceError):
    """Raised when a configuration is incomplete or inconsistent."""


class MetadataError(OrganelleTraceError):
    """Raised when image dimensions or metadata cannot be resolved safely."""


class OptionalDependencyError(OrganelleTraceError):
    """Raised when an explicitly requested optional backend is unavailable."""


class ModelError(OrganelleTraceError):
    """Base class for pretrained-model resolution and download failures."""


class ModelNotFoundError(ModelError):
    """Raised when a requested pretrained model cannot be located locally."""


class ModelDownloadError(ModelError):
    """Raised when a pretrained model cannot be retrieved from its source."""


class ModelIntegrityError(ModelError):
    """Raised when downloaded weights do not match the pinned checksum."""

