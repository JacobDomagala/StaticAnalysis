"""Regression tests for the CI assertions on TestRepo results."""

import json
from argparse import Namespace
from pathlib import Path
import sys

import pytest

GITHUB = Path(__file__).resolve().parents[1] / ".github"
sys.path.insert(0, str(GITHUB / "scripts"))
import testrepo_status as verifier


@pytest.fixture(name="scenario")
def fixture_scenario():
    scenarios = verifier.build_scenarios("a" * 40, "b" * 40, "c" * 40)
    return {entry["key"]: entry for entry in scenarios}


def test_every_event_and_analysis_mode_has_a_snapshot(scenario):
    keys = [
        "push-main",
        "test-static-analysis",
        "test-branch-fork",
    ]
    expected = {}
    for key in keys:
        expected[key] = {"sa-cmake-output", "sa-non-cmake-output"}
        expected[key + "-python"] = {"python"}
    assert set(scenario) == set(expected)
    for key, titles in expected.items():
        push = scenario[key]["event"] == "push"
        directory = "testrepo_console_fixtures" if push else "testrepo_comment_fixtures"
        files = (GITHUB / directory).glob(key + "__*")
        assert {file.stem.split("__")[1] for file in files} == titles
        assert {
            verifier.slugify_title(title)
            for title in verifier.STEP_TITLES[scenario[key]["workflow_file"]].values()
        } == titles


@pytest.mark.parametrize(
    "conclusion", ["success", "cancelled", "timed_out", "skipped", None]
)
def test_unexpected_completed_run_fails(scenario, conclusion):
    entry = scenario["push-main"]
    entry["run"] = {"status": "completed", "conclusion": conclusion}
    assert verifier.scenario_verification_error(entry)


@pytest.mark.parametrize(
    "defect", ["none", "missing issue", "missing step", "setup failure", "wrong job"]
)
def test_verify_push_output_and_step_outcome(monkeypatch, scenario, defect):
    entry = scenario["push-main-python"]
    entry["run"] = {"id": 123, "attempt": 2}
    job = {
        "id": 789,
        "name": "read-only / analyze",
        "conclusion": "failure",
        "steps": [{"name": "Run Pylint", "conclusion": "failure"}],
    }
    directory = GITHUB / "testrepo_console_fixtures"
    lines = (directory / "push-main-python__python.txt").read_text().splitlines()
    lines[1] = "^[[31m" + lines[1]
    if defect == "missing issue":
        lines.pop()
    elif defect == "missing step":
        job["steps"].clear()
    elif defect == "setup failure":
        job["steps"].append({"name": "Checkout", "conclusion": "failure"})
    elif defect == "wrong job":
        job["name"] = "same-repo-pr / analyze"

    job_lines = [
        "##[group]Run JacobDomagala/StaticAnalysis@abc",
        "with:",
        "  comment_title: Python",
        "##[endgroup]",
        *lines,
        "Post job cleanup.",
        "Cleaning up orphan processes",
    ]
    log = "\n".join(f"2026-12-12T10:09:10.1234567Z {line}" for line in job_lines)
    monkeypatch.setattr(verifier.subprocess, "check_output", lambda *a, **k: log)
    monkeypatch.setattr(verifier, "github_request", lambda *a: {"jobs": [job]})
    if defect in ("missing step", "setup failure", "wrong job"):
        with pytest.raises(ValueError):
            verifier.verify_scenario(
                "", entry, GITHUB / "testrepo_comment_fixtures", directory
            )
    else:
        diffs = verifier.verify_scenario(
            "", entry, GITHUB / "testrepo_comment_fixtures", directory
        )
        assert bool(diffs) == (defect == "missing issue")


@pytest.mark.parametrize(
    "defect", ["none", "stale", "duplicate", "other author", "wrong revision"]
)
def test_same_repo_comment_belongs_to_run(monkeypatch, scenario, defect):
    entry = scenario["test-static-analysis-python"]
    sha = "d" * 40
    entry["pr"] = {"number": 3, "merge_commit_sha": sha}
    entry["run"] = {
        "id": 123,
        "attempt": 1,
        "started_at": "2026-01-02T00:00:00Z",
        "updated_at": "2026-01-02T00:00:10Z",
    }
    directory = GITHUB / "testrepo_comment_fixtures"
    expected = (directory / "test-static-analysis-python__python.md").read_text()
    comment = {
        "body": expected.replace(
            "<SHA>", "e" * 40 if defect == "wrong revision" else sha
        ),
        "updated_at": (
            "2026-01-01T00:00:00Z" if defect == "stale" else entry["run"]["started_at"]
        ),
        "html_url": "url",
        "user": {
            "login": "someone" if defect == "other author" else "github-actions[bot]"
        },
    }
    comments = [comment, comment] if defect == "duplicate" else [comment]
    job = {
        "id": 789,
        "name": "same-repo-pr / analyze",
        "conclusion": "failure",
        "steps": [{"name": "Run Pylint", "conclusion": "failure"}],
    }
    monkeypatch.setattr(verifier, "github_request", lambda *a: {"jobs": [job]})
    monkeypatch.setattr(verifier, "list_issue_comments", lambda *a: comments)
    if defect in ("stale", "duplicate", "other author"):
        with pytest.raises(ValueError):
            verifier.verify_scenario("", entry, directory, directory)
    else:
        diffs = verifier.verify_scenario("", entry, directory, directory)
        assert bool(diffs) == (defect == "wrong revision")


@pytest.mark.parametrize(
    "defect",
    ["none", "missing report", "wrong diagnostic", "old link", "duplicate link"],
)
def test_fork_requires_report_and_publisher_comment(monkeypatch, scenario, defect):
    entry = scenario["test-branch-fork-python"]
    run = {
        "id": 123,
        "attempt": 1,
        "workflow_id": 45,
        "conclusion": "failure",
        "html_url": "run/123",
    }
    entry.update(pr={"number": 7}, run=run)
    directory = GITHUB / "testrepo_comment_fixtures"
    report = (
        (directory / "test-branch-fork-python__python.md")
        .read_text()
        .replace("<SHA>", entry["head_sha"])
    )
    if defect == "wrong diagnostic":
        report = report.replace("C0303", "C9999")
    log = [] if defect == "missing report" else report.splitlines()
    link = "run/122" if defect == "old link" else run["html_url"]
    comment = {
        "user": {"login": "github-actions[bot]"},
        "html_url": "comment/7",
        "body": f"<!-- static-analysis-workflow-45 -->\nStatic analysis **failure**. [View the report]({link}).",
    }
    comments = [comment, comment] if defect == "duplicate link" else [comment]
    job = {
        "id": 789,
        "name": "read-only / analyze",
        "conclusion": "failure",
        "steps": [{"name": "Run Pylint", "conclusion": "failure"}],
    }
    monkeypatch.setattr(verifier, "github_request", lambda *a: {"jobs": [job]})
    monkeypatch.setattr(verifier, "list_issue_comments", lambda *a: comments)
    monkeypatch.setattr(verifier, "step_logs", lambda *a: {"Run Pylint": log})
    if defect in ("old link", "duplicate link", "missing report"):
        with pytest.raises(ValueError):
            verifier.verify_scenario("", entry, directory, directory)
    else:
        diffs = verifier.verify_scenario("", entry, directory, directory)
        assert bool(diffs) == (defect == "wrong diagnostic")


def test_cpp_job_log_separates_the_two_analysis_steps(monkeypatch):
    steps = verifier.STEP_TITLES[verifier.CPP_WORKFLOW_FILE]
    blocks = [
        f"##[group]Run JacobDomagala/StaticAnalysis@abc\nwith:\n  comment_title: {title}\n"
        f"##[endgroup]\nreport for {title}"
        for title in steps.values()
    ]
    log = "\n".join([*blocks, "Post job cleanup.", "cleanup output"])

    def fetch_log(command, **_kwargs):
        assert "--allow-escape-sequences" in command
        assert command[-1].endswith("/jobs/123/logs")
        return log

    monkeypatch.setattr(verifier.subprocess, "check_output", fetch_log)
    assert verifier.step_logs("", 123, steps) == {
        step: [f"report for {title}"] for step, title in steps.items()
    }


def test_missing_scenario_fails_the_workflow(tmp_path):
    status_file = tmp_path / "status.json"
    status_file.write_text(json.dumps({"scenarios": [], "timed_out": False}))
    args = Namespace(status_file=status_file, diff_output=tmp_path / "diff")
    assert verifier.verify_results(args) == 1
    assert "every TestRepo scenario" in args.diff_output.read_text()
    assert json.loads(status_file.read_text())["verified"] is False
