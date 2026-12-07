"""Punkt wejścia dla `python3 -m schronisko_bot`."""

from __future__ import annotations

import sys

from schronisko_bot.cli import main

if __name__ == "__main__":
    sys.exit(main())
