from __future__ import annotations

import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from aiur import sources

# The value before the tests replace it
REAL_CMD_EXE = getattr(sources, "CMD_EXE", None)


class TempDirTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.tmp = Path(tmp.name)
        # Never touch the Windows folders or commands of this PC
        self.cmd_exe = self.write("system/cmd.exe")
        self.wsl_exe = self.write("system/System32/wsl.exe")
        for name, value in (
            ("MOUNT_ROOT", self.tmp / "mnt"),
            ("CMD_EXE", str(self.cmd_exe)),
            ("WSL_SHARE_PREFIX", str(self.tmp / "wsl_share") + os.sep),
        ):
            patcher = mock.patch.object(sources, name, value, create=True)
            patcher.start()
            self.addCleanup(patcher.stop)
        patcher = mock.patch.dict(os.environ, {"SystemRoot": str(self.tmp / "system")})
        patcher.start()
        self.addCleanup(patcher.stop)

        self.profile = b""
        self.distros = []
        self.homes = {}
        self.errors = {}
        patcher = mock.patch.object(sources.subprocess, "run", side_effect=self.fake_run)
        self.run_mock = patcher.start()
        self.addCleanup(patcher.stop)

    def fake_run(self, args, **kwargs):
        """Stands in for cmd.exe and wsl.exe."""
        if args[0] == str(self.cmd_exe):
            key, stdout = "cmd", self.profile
        elif args[1:] == ["-l", "-q"]:
            key = "list"
            stdout = "".join(d + "\r\n" for d in self.distros).encode("utf-16-le")
        else:
            key = args[2]
            stdout = self.homes.get(key, "").encode("utf-8")
        error = self.errors.get(key)
        if isinstance(error, BaseException):
            raise error
        return subprocess.CompletedProcess(args, error or 0, stdout=stdout)

    def set_profile(self, text: str) -> None:
        self.profile = (text + "\r\n").encode("utf-16-le")

    def mkdir(self, rel: str) -> Path:
        path = self.tmp / rel
        path.mkdir(parents=True, exist_ok=True)
        return path

    def write(self, rel: str, size: int = 10) -> Path:
        path = self.tmp / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x" * size)
        return path

    def deny(self, path: Path) -> None:
        if not hasattr(os, "geteuid") or os.geteuid() == 0:
            self.skipTest("cannot make a folder unreadable by permissions")
        os.chmod(path, 0)
        self.addCleanup(os.chmod, path, 0o755)

    def roots(self, platform: str, env=None):
        return sources.candidate_roots(self.tmp / "home", platform, env or {})


class CandidateRootsTest(TempDirTest):
    def test_linux_uses_only_home_and_runs_nothing(self):
        home_root = self.mkdir("home/.claude/projects")
        self.assertEqual(self.roots("linux"), [home_root])
        self.run_mock.assert_not_called()

    def test_missing_roots_are_dropped(self):
        self.assertEqual(self.roots("linux"), [])

    def test_config_dir_env_overrides(self):
        self.mkdir("home/.claude/projects")
        custom = self.mkdir("custom/projects")
        env = {"CLAUDE_CONFIG_DIR": str(self.tmp / "custom")}
        self.assertEqual(self.roots("wsl", env), [custom])
        self.run_mock.assert_not_called()

    def assertOnlyConfigDir(self, platforms):
        """With the variable set, a folder without transcripts gives nothing, not another one."""
        self.mkdir("home/.claude/projects")
        self.mkdir("mnt/c/Users/u/.claude/projects")
        self.mkdir("wsl_share/Ubuntu/home/alice/.claude/projects")
        self.set_profile("C:\\Users\\u")
        self.distros, self.homes = ["Ubuntu"], {"Ubuntu": "/home/alice"}
        self.mkdir("empty")
        for platform in platforms:
            for folder in ("empty", "missing"):
                env = {"CLAUDE_CONFIG_DIR": str(self.tmp / folder)}
                self.assertEqual(self.roots(platform, env), [], (platform, folder))
        self.run_mock.assert_not_called()

    def test_missing_config_dir_reads_nothing_else_on_wsl(self):
        self.assertOnlyConfigDir(["wsl"])

    def test_missing_config_dir_reads_nothing_else_on_windows(self):
        self.assertOnlyConfigDir(["win32"])

    def test_missing_config_dir_reads_nothing_else_on_linux_and_mac(self):
        self.assertOnlyConfigDir(["linux", "darwin"])

    def test_empty_config_dir_counts_as_not_set(self):
        home_root = self.mkdir("home/.claude/projects")
        self.assertEqual(self.roots("linux", {"CLAUDE_CONFIG_DIR": ""}), [home_root])


class WslRootsTest(TempDirTest):
    def setUp(self):
        super().setUp()
        self.home_root = self.mkdir("home/.claude/projects")
        self.own = self.mkdir("mnt/c/Users/テスト 利用者/.claude/projects")  # ja-sample
        self.mkdir("mnt/c/Users/other/.claude/projects")
        self.set_profile("C:\\Users\\テスト 利用者")  # ja-sample

    def test_adds_only_own_windows_profile(self):
        with mock.patch.object(sources.os, "listdir", side_effect=AssertionError("listed a folder")):
            self.assertEqual(self.roots("wsl"), [self.home_root, self.own])

    def test_asks_cmd_exe_for_the_profile(self):
        self.roots("wsl")
        args, kwargs = self.run_mock.call_args
        self.assertEqual(
            args[0], [str(self.cmd_exe), "/d", "/u", "/c", "echo %USERPROFILE%"]
        )
        self.assertEqual(kwargs["timeout"], 10)
        self.assertEqual(kwargs["cwd"], str(self.tmp / "mnt" / "c"))

    def test_cmd_exe_is_an_absolute_path(self):
        self.assertEqual(REAL_CMD_EXE, "/mnt/c/Windows/System32/cmd.exe")

    def test_skips_windows_when_cmd_exe_fails(self):
        for error in (OSError(), subprocess.TimeoutExpired("cmd.exe", 10), 1):
            self.errors["cmd"] = error
            self.assertEqual(self.roots("wsl"), [self.home_root])

    def test_skips_windows_when_cmd_exe_is_missing(self):
        self.cmd_exe.unlink()
        self.assertEqual(self.roots("wsl"), [self.home_root])
        self.run_mock.assert_not_called()

    def test_skips_output_that_is_not_a_profile_path(self):
        # Must not end up pointing directly under /mnt
        self.mkdir("mnt/c/.claude/projects")
        for text in ("", "%USERPROFILE%", "\\\\server\\share\\u", "C:\\"):
            self.set_profile(text)
            self.assertEqual(self.roots("wsl"), [self.home_root], text)


class WindowsRootsTest(TempDirTest):
    def setUp(self):
        super().setUp()
        self.home_root = self.mkdir("home/.claude/projects")
        self.ubuntu = self.mkdir("wsl_share/Ubuntu-24.04/home/alice/.claude/projects")
        self.debian = self.mkdir("wsl_share/Debian/root/.claude/projects")
        self.mkdir("wsl_share/Ubuntu-24.04/home/other/.claude/projects")
        self.mkdir("wsl_share/unlisted/home/alice/.claude/projects")
        self.distros = ["Ubuntu-24.04", "Debian"]
        self.homes = {"Ubuntu-24.04": "/home/alice\n", "Debian": "/root\n"}

    def test_adds_only_default_user_home_of_each_distro(self):
        with mock.patch.object(sources.os, "listdir", side_effect=AssertionError("listed a folder")):
            self.assertEqual(self.roots("win32"), [self.home_root, self.ubuntu, self.debian])

    def test_asks_wsl_exe_by_absolute_path(self):
        self.roots("win32")
        wsl = str(self.wsl_exe)
        self.assertEqual(
            [call[0][0] for call in self.run_mock.call_args_list],
            [
                [wsl, "-l", "-q"],
                [wsl, "-d", "Ubuntu-24.04", "-e", "printenv", "HOME"],
                [wsl, "-d", "Debian", "-e", "printenv", "HOME"],
            ],
        )
        for call in self.run_mock.call_args_list:
            self.assertEqual(call[1]["timeout"], 10)

    def test_default_system_root(self):
        del os.environ["SystemRoot"]
        self.assertEqual(
            sources._wsl_exe(), os.path.join("C:\\Windows", "System32", "wsl.exe")
        )

    def test_asks_wsl_for_utf16(self):
        with mock.patch.dict(os.environ, {"WSL_UTF8": "1"}):
            self.roots("win32")
        self.assertNotIn("WSL_UTF8", self.run_mock.call_args_list[0][1]["env"])

    def test_skips_wsl_when_listing_fails(self):
        for error in (OSError(), subprocess.TimeoutExpired("wsl.exe", 10), 1):
            self.errors["list"] = error
            self.assertEqual(self.roots("win32"), [self.home_root])

    def test_skips_wsl_when_wsl_exe_is_missing(self):
        self.wsl_exe.unlink()
        self.assertEqual(self.roots("win32"), [self.home_root])
        self.run_mock.assert_not_called()

    def test_skips_only_the_distro_that_fails(self):
        self.errors["Ubuntu-24.04"] = subprocess.TimeoutExpired("wsl.exe", 10)
        self.assertEqual(self.roots("win32"), [self.home_root, self.debian])

    def test_skips_unusable_home(self):
        self.mkdir("wsl_share/Ubuntu-24.04/.claude/projects")
        for home in ("", "relative/dir", "/", "/home/alice/../other"):
            self.homes["Ubuntu-24.04"] = home
            self.assertEqual(self.roots("win32"), [self.home_root, self.debian], home)


class WarningsTest(TempDirTest):
    def setUp(self):
        super().setUp()
        self.mkdir("home/.claude/projects")
        self.warnings = []

    def check(self, platform):
        sources.candidate_roots(self.tmp / "home", platform, {}, self.warnings)
        return self.warnings

    def test_wsl_without_records_on_windows_is_not_a_warning(self):
        self.set_profile("C:\\Users\\u")
        self.assertEqual(self.check("wsl"), [])

    def test_wsl_warns_when_windows_cannot_be_checked(self):
        for error in (OSError(), subprocess.TimeoutExpired("cmd.exe", 10), 1):
            del self.warnings[:]
            self.errors["cmd"] = error
            self.assertEqual(len(self.check("wsl")), 1)
        del self.warnings[:], self.errors["cmd"]
        self.set_profile("%USERPROFILE%")
        self.assertEqual(len(self.check("wsl")), 1)
        del self.warnings[:]
        self.cmd_exe.unlink()
        self.assertEqual(len(self.check("wsl")), 1)

    def test_windows_warns_when_wsl_cannot_be_checked(self):
        self.distros, self.homes = ["Ubuntu", "Debian"], {"Ubuntu": "/home/alice", "Debian": "/root"}
        self.assertEqual(self.check("win32"), [])
        self.errors["Ubuntu"] = subprocess.TimeoutExpired("wsl.exe", 10)
        self.assertEqual(len(self.check("win32")), 1)
        self.assertIn("Ubuntu", self.warnings[0])
        del self.warnings[:]
        self.errors["list"] = 1
        self.assertEqual(len(self.check("win32")), 1)

    def test_windows_without_wsl_exe_is_not_a_warning(self):
        self.wsl_exe.unlink()
        self.assertEqual(self.check("win32"), [])


class FindTranscriptsTest(TempDirTest):
    def test_dedupes_same_session_keeps_larger(self):
        self.write("a/proj/abc.jsonl", 10)
        large = self.write("b/proj/abc.jsonl", 20)
        for roots in (["a", "b"], ["b", "a"]):
            found = sources.find_transcripts([self.tmp / r for r in roots])
            self.assertEqual(found, {"abc": large})

    def test_skips_classifier_work_dir(self):
        self.write("a/-home-u--cache-ai-usage-review-aiur-classify/x.jsonl")
        self.assertEqual(sources.find_transcripts([self.tmp / "a"]), {})

    def test_skips_nested_subagent_files(self):
        self.write("a/proj/abc/subagents/agent-1.jsonl")
        self.assertEqual(sources.find_transcripts([self.tmp / "a"]), {})

    def test_picks_only_jsonl_files_in_project_folders(self):
        kept = self.write("a/proj/abc.jsonl")
        self.write("a/proj/notes.txt")
        self.write("a/top-level.jsonl")
        self.mkdir("a/proj/dir.jsonl")
        self.assertEqual(sources.find_transcripts([self.tmp / "a"]), {"abc": kept})

    def test_warns_about_unreadable_folder_only(self):
        self.write("a/proj/abc.jsonl")
        self.write("a/top-level.jsonl")
        self.write("a/locked/def.jsonl")
        self.deny(self.tmp / "a/locked")
        warnings = []
        sources.find_transcripts([self.tmp / "missing", self.tmp / "a"], warnings)
        self.assertEqual(len(warnings), 1)
        self.assertIn("locked", warnings[0])

    def test_unreadable_folder_and_missing_root_are_skipped(self):
        kept = self.write("a/proj/abc.jsonl")
        self.write("a/locked/def.jsonl")
        self.deny(self.tmp / "a/locked")
        roots = [self.tmp / "missing", self.tmp / "a"]
        self.assertEqual(sources.find_transcripts(roots), {"abc": kept})


class CurrentPlatformTest(TempDirTest):
    def current(self, sys_platform: str, proc_version: str = None) -> str:
        path = self.tmp / "proc_version"
        if proc_version is not None:
            path.write_text(proc_version)
        with mock.patch.object(sources, "PROC_VERSION", path):
            with mock.patch.object(sources.sys, "platform", sys_platform):
                return sources.current_platform()

    def test_wsl(self):
        self.assertEqual(self.current("linux", "Linux version 5.15-microsoft-standard-WSL2"), "wsl")

    def test_wsl1_capitalized(self):
        self.assertEqual(self.current("linux", "Linux version 4.4.0-19041-Microsoft"), "wsl")

    def test_plain_linux(self):
        self.assertEqual(self.current("linux", "Linux version 6.8.0-generic"), "linux")

    def test_linux_without_proc_version(self):
        self.assertEqual(self.current("linux"), "linux")

    def test_other_platforms_are_unchanged(self):
        for name in ("win32", "darwin"):
            self.assertEqual(self.current(name, "microsoft"), name)


class LocalProjectsRootTest(unittest.TestCase):
    def test_default_is_under_home(self):
        self.assertEqual(
            sources.local_projects_root(Path("/h"), {}), Path("/h/.claude/projects")
        )

    def test_config_dir_env(self):
        self.assertEqual(
            sources.local_projects_root(Path("/h"), {"CLAUDE_CONFIG_DIR": "/c"}),
            Path("/c/projects"),
        )


if __name__ == "__main__":
    unittest.main()
