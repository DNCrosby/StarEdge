"""Entry point for the PyInstaller build (StarEdge.exe; 'StarEdge.exe overlay' runs the overlay)."""
import sys

from staredge.app import main

if __name__ == "__main__":
    sys.exit(main())
