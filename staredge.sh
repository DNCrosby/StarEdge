#!/usr/bin/env bash
# Run StarEdge from the project's virtualenv (see docs/LINUX.md).
here="$(cd "$(dirname "$(readlink -f "$0")")" && pwd)"
cd "$here" && exec "$here/.venv/bin/python" -m staredge "$@"
