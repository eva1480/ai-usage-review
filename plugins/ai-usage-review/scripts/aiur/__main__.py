"""The entry point of python3 -m aiur."""
from __future__ import annotations

import sys

from aiur import cli

# Piped output on Windows is cp932 on a Japanese system, which Claude would read as garbled text
for stream in (sys.stdout, sys.stderr):
    stream.reconfigure(encoding="utf-8", errors="replace")
sys.exit(cli.main())
