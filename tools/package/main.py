"""Entry point of the packaged builds ('StarEdge overlay' runs the overlay)."""
import sys

from staredge.app import main

if __name__ == "__main__":
    sys.exit(main())
