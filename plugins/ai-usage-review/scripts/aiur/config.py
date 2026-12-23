from __future__ import annotations

import os
import sys
from pathlib import Path

SKILL_VERSION = "0.3.0"
# Saved answers are reused while this stays the same, so a release that classifies in the same way
# costs no tokens. Raise it to SKILL_VERSION only to have every conversation classified again. A
# change of the prompt, the answer schema or the digest needs nothing: they are in the key too
ANSWER_VERSION = "0.2.0"
# Used for classification unless the settings file says otherwise
DEFAULT_MODEL = "claude-sonnet-5-6"
DEFAULT_EFFORT = "medium"
# The levels `claude --effort` accepts
EFFORTS = ("low", "medium", "high", "xhigh", "max")
# Report languages
LANGS = ("en", "ja")
WORK_DIR_NAME = "aiur-classify"
TOKEN_BUDGET = 400_000
# Fixed input tokens of one classification call. Measured on 2026-12-23 with claude 2.1.340 and a
# nearly empty digest
CALL_OVERHEAD_TOKENS = 4576
# Added for the output of one call, thinking included. On 2026-12-23, ten calls used about 2,300
# tokens each beyond the estimate of their input
CALL_OUTPUT_TOKENS = 2300


def settings_path() -> Path:
    if sys.platform == "win32":
        base = os.environ.get("APPDATA")
        root = Path(base) if base else Path.home() / "AppData" / "Roaming"
        return root / "ai-usage-review" / "settings.json"
    return Path.home() / ".config" / "ai-usage-review" / "settings.json"


def output_dir() -> Path:
    return Path.home() / "ai-usage-review"


def work_dir() -> Path:
    return Path.home() / ".cache" / "ai-usage-review" / WORK_DIR_NAME
