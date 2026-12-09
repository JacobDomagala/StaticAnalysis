import importlib
from pathlib import Path
import subprocess
import sys

import pytest

sys.path.append(str(Path(__file__).resolve().parents[1]))


@pytest.fixture(name="report_utils")
def fixture_report_utils():
    return importlib.import_module("src.sa_utils")


def test_pr_diff_from_outside_checkout(tmp_path, monkeypatch, report_utils):
    checkout = tmp_path / "checkout"
    checkout.mkdir()

    def git(*args):
        return subprocess.check_output(
            ["git", "-C", checkout, *args], text=True
        ).strip()

    git("init", "--quiet")
    filename = "résumé (v2).py"
    (checkout / filename).write_text("a = 1\n", encoding="utf-8")
    git("add", "--", filename)
    git("config", "user.name", "Test")
    git("config", "user.email", "t@example.org")
    git("commit", "-qm", "base")
    base = git("rev-parse", "HEAD")
    (checkout / filename).write_text("a = 1\nb = 2\n", encoding="utf-8")
    git("commit", "-qam", "head")
    head = git("rev-parse", "HEAD")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(report_utils, "WORK_DIR", str(checkout))
    monkeypatch.setattr(report_utils, "LANG", "python")

    assert report_utils.get_changed_files(base, head) == {filename: [2]}


@pytest.mark.parametrize(
    "example",
    [
        ("only line", 1, "only line <---- HERE"),
        ("first\nlast\n", 2, "last <---- HERE"),
        ("", 1, ""),
    ],
)
def test_fork_snippet_at_eof(tmp_path, monkeypatch, report_utils, example):
    contents, start, expected = example
    (tmp_path / "example.py").write_text(contents, encoding="utf-8")
    monkeypatch.setattr(report_utils, "REPO_NAME", "fork/repo")
    monkeypatch.setattr(report_utils, "TARGET_REPO_NAME", "base/repo")
    monkeypatch.setattr(report_utils, "FILES_WITH_ISSUES", {})
    output = report_utils.generate_output(
        False, (tmp_path, "example.py"), start, start, "diagnostic"
    )
    assert "diagnostic" in output
    assert expected in output
    assert ("<---- HERE" in output) == bool(expected)
