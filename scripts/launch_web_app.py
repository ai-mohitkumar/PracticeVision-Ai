"""Convenience script to launch PracticeVision AI Web Dashboard and open it in the browser."""

from __future__ import annotations

import sys

from practicevision.web_launcher import main

if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
