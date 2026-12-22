__version__ = "1.0.0"  # versione di base; la build usa quella del tag git vX.Y.Z (scritta in hpm/_version.py)
MIN_MACOS = "12.0"     # macOS più vecchio supportato: le dipendenze vengono scelte di conseguenza

try:
    from ._version import __version__  # noqa: F401 - generato da tools/build.py
except ImportError:
    pass
