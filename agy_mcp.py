#!/usr/bin/env python3
"""Start spacesuit from this checkout: `python3 agy_mcp.py serve|ask|review|implement|models|check|install`. The code is in src/spacesuit/.

Agent configurations start this file, so it stays at this path."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent / "src"))
from spacesuit.cli import main  # noqa: E402  (src/ first, so this is the package)

sys.exit(main())
