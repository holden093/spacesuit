#!/usr/bin/env python3
"""The installer. Same as `./install.sh` and `python3 agy_mcp.py install`. The code is in src/spacesuit/.

Installers of release 0.6.1 and older run this file after `--pull`, so it stays."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))
from spacesuit.cli import main  # noqa: E402  (src/ first, so this is the package)

sys.exit(main(["install", *sys.argv[1:]]))
