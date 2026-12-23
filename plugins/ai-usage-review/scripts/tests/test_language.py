"""The plugin is written in English. Japanese is only for the report texts and for test values."""
from __future__ import annotations

import re
import tempfile
import unittest
from pathlib import Path

PLUGINS = Path(__file__).resolve().parents[3]
JAPANESE = re.compile("[\u3000-\u30ff\u3400-\u9fff\uf900-\ufaff\uff00-\uffef]")
SAMPLE_MARK = "# ja-sample"
# Paths below plugins/ai-usage-review
ALLOWED = ("scripts/aiur/texts.py",)


def japanese_lines(path: Path, name: str) -> list:
    """The line numbers that have Japanese where it is not allowed."""
    text = path.read_text(encoding="utf-8")
    in_tests = name.startswith("scripts/tests/")
    return [number for number, line in enumerate(text.split("\n"), 1)
            if JAPANESE.search(line) and not (in_tests and line.rstrip().endswith(SAMPLE_MARK))]


def problems(plugins: Path) -> list:
    """"file:line" for each Japanese line out of place, and the files that cannot be checked."""
    found = []
    for path in sorted(plugins.rglob("*")):
        # Dotfiles such as .DS_Store are left by tools; folders such as .claude-plugin are checked
        if not path.is_file() or path.name.startswith(".") or "__pycache__" in path.parts:
            continue
        name = path.relative_to(plugins / "ai-usage-review").as_posix()
        if name in ALLOWED or name.startswith("scripts/tests/fixtures/"):
            continue
        try:
            found += ["%s:%d" % (name, number) for number in japanese_lines(path, name)]
        except UnicodeDecodeError:
            found.append("%s is not UTF-8. Save it as UTF-8" % name)
    return found


class LanguageTest(unittest.TestCase):
    def test_japanese_only_where_allowed(self):
        self.assertEqual(problems(PLUGINS), [])

    def test_dotfiles_are_skipped_and_other_encodings_are_named(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "ai-usage-review" / ".claude-plugin"
            folder.mkdir(parents=True)
            (folder / ".DS_Store").write_bytes(b"\xff\xfe")
            (folder / "old.txt").write_bytes("\u3042".encode("cp932"))
            self.assertEqual(problems(Path(tmp)),
                             [".claude-plugin/old.txt is not UTF-8. Save it as UTF-8"])


if __name__ == "__main__":
    unittest.main()
