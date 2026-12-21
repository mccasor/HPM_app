"""Avvio di Home Photo Manager (anche punto d'ingresso per PyInstaller)."""
import multiprocessing
import sys

from hpm.app import main

if __name__ == "__main__":
    multiprocessing.freeze_support()
    from hpm.selftest import maybe_run
    code = maybe_run()
    sys.exit(main() if code is None else code)
