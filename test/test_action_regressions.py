import importlib
import json
import os
from pathlib import Path
import subprocess
import sys
from unittest.mock import patch

import pytest

sys.path.append(str(Path(__file__).resolve().parents[1]))
from src import run_analysis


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
    event = tmp_path / "event.json"
    event.write_text(
        json.dumps({"pull_request": {"base": {"sha": base}, "head": {"sha": head}}}),
        encoding="utf-8",
    )

    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("GITHUB_EVENT_PATH", str(event))
    monkeypatch.setenv("INPUT_REPORT_PR_CHANGES_ONLY", "true")
    monkeypatch.setattr(report_utils, "WORK_DIR", str(checkout))
    monkeypatch.setattr(report_utils, "LANG", "python")

    assert run_analysis.pr_selection(checkout) == ([filename], base, head)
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


def test_fork_publishes_to_summary(tmp_path, monkeypatch, report_utils):
    summary = tmp_path / "summary"
    monkeypatch.setenv("SA_FORK_HEAD_SHA", "fork-head")
    monkeypatch.setenv("GITHUB_STEP_SUMMARY", str(summary))
    with patch.object(report_utils, "Github") as github:
        report_utils.create_or_edit_comment("fork report")
        github.assert_not_called()
    assert summary.read_text(encoding="utf-8") == "fork report\n"


@pytest.mark.parametrize("event", ["pull_request_target", "pull_request"])
def test_privileged_fork_rejected_before_init(tmp_path, event):
    payload = tmp_path / "event.json"
    payload.write_text(
        json.dumps(
            {
                "pull_request": {
                    "base": {"repo": {"id": 1}},
                    "head": {"repo": {"id": 2}, "sha": "abc"},
                }
            }
        ),
        encoding="utf-8",
    )
    (tmp_path / "init.sh").write_text("touch initialized\n", encoding="utf-8")
    entrypoint = Path(__file__).resolve().parents[1] / "entrypoint.sh"
    result = subprocess.run(
        ["bash", entrypoint],
        cwd=tmp_path,
        check=False,
        capture_output=True,
        text=True,
        env={
            "PATH": os.environ["PATH"],
            "GITHUB_EVENT_NAME": event,
            "GITHUB_EVENT_PATH": str(payload),
            "GITHUB_WORKSPACE": str(tmp_path),
            "INPUT_INIT_SCRIPT": "init.sh",
            "INPUT_GITHUB_TOKEN": "fixture",
        },
    )
    assert result.returncode != 0
    assert (
        "read-only pull_request"
        if event == "pull_request_target"
        else "empty github_token"
    ) in result.stderr
    assert not (tmp_path / "initialized").exists()
    assert not (tmp_path / "build").exists()


def test_non_cmake_keeps_literal_filenames_and_ignores_stale_database(
    tmp_path, monkeypatch
):
    workspace = tmp_path / "source tree"
    build = workspace / "build"
    build.mkdir(parents=True)
    (build / "compile_commands.json").write_text("stale", encoding="utf-8")
    files = [str(workspace / "test [1] (copy).cpp"), str(workspace / "plain.c")]
    monkeypatch.setenv("INPUT_USE_CMAKE", "false")
    monkeypatch.delenv("INPUT_COMPILE_COMMANDS", raising=False)
    database, project = run_analysis.compilation_database(workspace, tmp_path, files)
    entries = json.loads(database.read_text(encoding="utf-8"))
    assert not project
    assert [entry["arguments"] for entry in entries] == [
        ["clang++", "-c", files[0]],
        ["clang", "-c", files[1]],
    ]
    assert (build / "compile_commands.json").read_text(encoding="utf-8") == "stale"


def test_tool_failure_cannot_generate_a_clean_report(tmp_path, monkeypatch):
    empty = tmp_path / "diagnostics.txt"
    empty.touch()
    monkeypatch.setenv("INPUT_REPORT_PR_CHANGES_ONLY", "false")
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "src.static_analysis_cpp",
            "-cc",
            empty,
            "-ct",
            empty,
            "-o",
            "true",
            "-fk",
            "false",
            "--clang-status",
            "2",
        ],
        check=False,
        capture_output=True,
        text=True,
    )
    assert result.returncode != 0
    assert "Clang-Tidy exited with status 2" in result.stderr


def test_iwyu_relative_diagnostics_and_filtered_database(tmp_path, monkeypatch):
    workspace = tmp_path / "source tree"
    entries = []
    for folder in ("first", "second", "excluded"):
        directory = workspace / folder
        directory.mkdir(parents=True)
        (directory / "same name.cpp").touch()
        entries.append(
            {
                "directory": str(directory),
                "file": "same name.cpp",
                "arguments": ["clang++", "-c", "same name.cpp"],
            }
        )
    original = workspace / "commands.json"
    original.write_text(json.dumps(entries), encoding="utf-8")
    monkeypatch.setenv("INPUT_COMPILE_COMMANDS", original.name)
    monkeypatch.setenv("INPUT_IWYU_ARGS", '-Xiwyu "--mapping_file=a b.imp"')
    selected = run_analysis.select_files(workspace, "excluded", None, "c++")
    database, _ = run_analysis.compilation_database(workspace, tmp_path, selected)
    diagnostic = ":3:1: warning: superfluous '#include <map>'"
    seen = []

    def driver(command, **_kwargs):
        assert command[0] == "iwyu_tool.py"
        assert command[-3:] == ["--", "-Xiwyu", "--mapping_file=a b.imp"]
        group = Path(command[command.index("-p") + 1])
        seen.extend(json.loads(group.read_text(encoding="utf-8")))
        return subprocess.CompletedProcess(command, 0, f"same name.cpp{diagnostic}\n")

    monkeypatch.setattr(run_analysis.subprocess, "run", driver)
    _, output, _, status = run_analysis.run_iwyu(workspace, database)
    assert status == "0"
    assert seen == entries[:2]
    assert output.read_text(encoding="utf-8").splitlines() == [
        name + diagnostic for name in selected
    ]
    assert json.loads(original.read_text(encoding="utf-8")) == entries
