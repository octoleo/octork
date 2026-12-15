"""User-facing errors. Never include credentials in error messages."""


class OctorkError(Exception):
    """The command could not complete."""


class UncertainDispatch(OctorkError):
    """A request may have reached the provider. Check before resubmitting."""
