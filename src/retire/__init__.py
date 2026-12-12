"""Retirement advisor for local services."""

from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("retire")
except PackageNotFoundError:  # source checkout
    __version__ = "0.1.0"

__all__ = ["__version__"]
