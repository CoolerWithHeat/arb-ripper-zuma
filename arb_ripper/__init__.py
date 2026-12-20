"""arb-ripper-zuma: Pixel 8 (shiba / zuma) boot-ROM recovery implementation."""

__version__ = "1.0.0"


class EubError(Exception):
    """An actionable failure that should not produce a CLI traceback."""
