"""Find where Claude Code keeps the conversation transcripts."""
from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional

from aiur import config

# Absolute paths, so that nothing of the same name in the working folder or on PATH is run
CMD_EXE = "/mnt/c/Windows/System32/cmd.exe"
# Where WSL shows the Windows drives
MOUNT_ROOT = Path("/mnt")
# Where Windows sees WSL. It cannot be listed, so wsl.exe gives the distro names.
# Joined as strings: before Python 3.12, Path's / breaks the start of a UNC path
WSL_SHARE_PREFIX = "\\\\wsl.localhost\\"
COMMAND_TIMEOUT_SECONDS = 10
PROC_VERSION = Path("/proc/version")


def _list_dir(path: Path, unreadable: List[Path]) -> List[Path]:
    """What is directly inside, or nothing if missing or unreadable. Unreadable ones are recorded."""
    try:
        return [path / name for name in sorted(os.listdir(path))]
    except (FileNotFoundError, NotADirectoryError):
        return []
    except OSError:
        unreadable.append(path)
        return []


def _transcripts_in(folder: Path, unreadable: List[Path]) -> List[Path]:
    """The transcript files directly inside, like _list_dir.

    scandir tells files from folders without asking about each one, which is slow from WSL for a
    Windows drive.
    """
    try:
        with os.scandir(folder) as entries:
            return [folder / name for name in sorted(
                e.name for e in entries if e.name.endswith(".jsonl") and e.is_file())]
    except (FileNotFoundError, NotADirectoryError):
        return []
    except OSError:
        unreadable.append(folder)
        return []


def _size(path: Path) -> int:
    try:
        return os.path.getsize(path)
    except OSError:
        return -1


def current_platform() -> str:
    """sys.platform, except "wsl" on WSL."""
    if sys.platform == "linux":
        try:
            version = PROC_VERSION.read_text(errors="replace")
        except OSError:
            return sys.platform
        if "microsoft" in version.lower():
            return "wsl"
    return sys.platform


def _run(args: List[str], **kwargs: Any) -> Optional[bytes]:
    """The stdout of a command. None if it is missing, fails or times out."""
    if not os.path.isfile(args[0]):
        return None
    try:
        result = subprocess.run(
            args,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=COMMAND_TIMEOUT_SECONDS,
            **kwargs,
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return result.stdout if result.returncode == 0 else None


def _windows_profile(warnings: List[str]) -> Optional[Path]:
    """The user's Windows profile as seen from WSL. None, with a warning, if unknown."""
    failed = ("Could not find the transcripts on Windows (cmd.exe cannot be used or timed out), "
              "so your work there may be missing. Check that cmd.exe starts from WSL")
    # /u prints UTF-16LE, for user names that are not ASCII; /d skips AutoRun.
    # Started on a Windows drive, because cmd.exe warns about a folder inside WSL
    output = _run(
        [CMD_EXE, "/d", "/u", "/c", "echo %USERPROFILE%"], cwd=str(MOUNT_ROOT / "c")
    )
    text = "" if output is None else output.decode("utf-16-le", errors="replace").strip()
    match = re.fullmatch(r"([A-Za-z]):\\(.+)", text)
    if match is None:
        warnings.append(failed)
        return None
    drive, rest = match.groups()
    return MOUNT_ROOT.joinpath(drive.lower(), *rest.split("\\"))


def _wsl_exe() -> str:
    system_root = os.environ.get("SystemRoot") or "C:\\Windows"
    return os.path.join(system_root, "System32", "wsl.exe")


def _wsl_distros(warnings: List[str]) -> List[str]:
    """WSL distro names. Empty without wsl.exe; empty, with a warning, if it fails."""
    if not os.path.isfile(_wsl_exe()):
        return []
    # With WSL_UTF8 the output is UTF-8, so remove it and always read UTF-16LE
    env = {key: value for key, value in os.environ.items() if key != "WSL_UTF8"}
    output = _run([_wsl_exe(), "-l", "-q"], env=env)
    if output is None:
        warnings.append("Could not list WSL (wsl.exe failed or timed out), so transcripts inside "
                        "WSL are not included. If you use WSL, check that `wsl -l -q` works")
        return []
    text = output.decode("utf-16-le", errors="replace").lstrip("\ufeff")
    return [line.strip() for line in text.splitlines() if line.strip()]


def _wsl_home(distro: str, warnings: List[str]) -> Optional[Path]:
    """The home of the distro's default user as seen from Windows. None, with a warning, if unknown."""
    failed = ("Could not find the transcripts in WSL %s, so they may be missing. Check that "
              "`wsl -d %s` starts" % (distro, distro))
    # printenv runs inside the distro, so its output is UTF-8
    output = _run([_wsl_exe(), "-d", distro, "-e", "printenv", "HOME"])
    home = "" if output is None else output.decode("utf-8", errors="replace").strip()
    parts = [part for part in home.split("/") if part]
    if not home.startswith("/") or not parts or ".." in parts:
        warnings.append(failed)
        return None
    return Path(WSL_SHARE_PREFIX + os.sep.join([distro, *parts]))


def local_projects_root(home: Path, env: Mapping[str, str]) -> Path:
    """Where claude writes transcripts in this environment."""
    config_dir = env.get("CLAUDE_CONFIG_DIR")
    base = Path(config_dir) if config_dir else home / ".claude"
    return base / "projects"


def candidate_roots(home: Path, platform: str, env: Mapping[str, str],
                    warnings: Optional[List[str]] = None) -> List[Path]:
    """The transcript folders that exist. platform is what current_platform() returns.

    With CLAUDE_CONFIG_DIR, only its folder, even if missing: the user chose what is read.

    Adds to warnings when the other environment could not be checked.
    """
    if warnings is None:
        warnings = []
    # os.path.isdir returns False, without an error, where it cannot read
    if env.get("CLAUDE_CONFIG_DIR"):
        local = local_projects_root(home, env)
        return [local] if os.path.isdir(local) else []

    roots = [home / ".claude" / "projects"]
    # Only the user's own in the other environment: other users' folders are not even listed
    others: List[Optional[Path]] = []
    if platform == "wsl":
        others = [_windows_profile(warnings)]
    elif platform == "win32":
        others = [_wsl_home(distro, warnings) for distro in _wsl_distros(warnings)]
    roots += [other / ".claude" / "projects" for other in others if other is not None]
    return [root for root in roots if os.path.isdir(root)]


def find_transcripts(roots: List[Path],
                     warnings: Optional[List[str]] = None) -> Dict[str, Path]:
    """The transcript of each session id, the larger one if there are several.

    Adds to warnings when folders cannot be read.
    """
    found: Dict[str, Path] = {}
    unreadable: List[Path] = []
    for root in roots:
        for folder in _list_dir(root, unreadable):
            # Not the transcripts of our own classification calls
            if config.WORK_DIR_NAME in folder.name:
                continue
            for path in _transcripts_in(folder, unreadable):
                if path.stem not in found or _size(path) > _size(found[path.stem]):
                    found[path.stem] = path
    if unreadable and warnings is not None:
        warnings.append("Skipped %d folders that cannot be read (for example: %s). Check their "
                        "permissions" % (len(unreadable), unreadable[0]))
    return found
