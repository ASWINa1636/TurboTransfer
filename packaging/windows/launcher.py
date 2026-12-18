"""PyInstaller entrypoint that imports the ``ui`` package with package context."""
import sys

from ui.__main__ import main

if __name__ == "__main__":
    sys.exit(main())
