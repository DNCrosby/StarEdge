#!/usr/bin/env python3
"""Extract the telemetry API schema embedded in StarCitizen.exe.

Usage: extract_protos.py [path/to/StarCitizen.exe] [-o schema/LIVE]

StarEdge does this by itself when a game build changes; this is for doing it
by hand (e.g. for a channel installed somewhere unusual).
"""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from staredge.protos import main  # noqa: E402

if __name__ == "__main__":
    main()
