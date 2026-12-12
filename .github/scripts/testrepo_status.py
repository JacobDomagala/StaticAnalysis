#!/usr/bin/env python3

import argparse
import difflib
import json
import os
import re
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.error import HTTPError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen

from verify_console_output import LOG_PREFIX_PATTERN, normalize_console_output

API_ROOT = "https://api.github.com"
TEST_REPO = "JacobDomagala/TestRepo"
CPP_WORKFLOW_FILE = "sa-fixture-cpp.yml"
PYTHON_WORKFLOW_FILE = "sa-fixture-python.yml"
COMMENT_MARKER = "<!-- testrepo-integration-status -->"
CPP_COMMENT_TITLES = (
    "SA CMake output",
    "SA non-CMake output",
)
PYTHON_COMMENT_TITLES = ("Python",)
POLL_SECONDS = 15


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser()
    subparsers = parser.add_subparsers(dest="command", required=True)

    collect = subparsers.add_parser("collect")
    collect.add_argument("--token", required=True)
    collect.add_argument("--phase", choices=("started", "completed"), required=True)
    collect.add_argument("--triggered-at", required=True)
    collect.add_argument("--main-sha", required=True)
    collect.add_argument("--test-static-sha", required=True)
    collect.add_argument("--fork-sha", required=True)
    collect.add_argument("--timeout-seconds", type=int, default=300)
    collect.add_argument("--output", required=True)

    comment = subparsers.add_parser("upsert-comment")
    comment.add_argument("--token", required=True)
    comment.add_argument("--repo", required=True)
    comment.add_argument("--pr-number", required=True)
    comment.add_argument("--run-url", required=True)
    comment.add_argument("--run-label", required=True)
    comment.add_argument("--status-file", required=True)

    verify = subparsers.add_parser("verify-results")
    verify.add_argument("--token", required=True)
    verify.add_argument("--status-file", required=True)
    verify.add_argument("--fixtures-dir", required=True)
    verify.add_argument("--console-fixtures-dir", required=True)
    verify.add_argument("--diff-output", required=True)

    return parser.parse_args()


def parse_github_datetime(value: str) -> datetime:
    return datetime.strptime(value, "%Y-%m-%dT%H:%M:%SZ").replace(
        tzinfo=timezone.utc
    )


def now_utc() -> datetime:
    return datetime.now(timezone.utc)


def format_now() -> str:
    return now_utc().strftime("%Y-%m-%d %H:%M:%S UTC")


def github_request(token: str, method: str, path: str, payload: Any = None) -> Any:
    headers = {
        "Accept": "application/vnd.github+json",
        "Authorization": f"Bearer {token}",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "StaticAnalysis-TestRepo-Status",
    }
    body = None
    if payload is not None:
        body = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"

    request = Request(f"{API_ROOT}{path}", data=body, headers=headers, method=method)

    try:
        with urlopen(request) as response:
            raw = response.read().decode("utf-8")
            return json.loads(raw) if raw else {}
    except HTTPError as error:
        details = error.read().decode("utf-8", errors="replace")
        raise RuntimeError(
            f"GitHub API request failed ({method} {path}): {error.code} {details}"
        ) from error


def list_workflow_runs(
    token: str, workflow_file: str, event_name: str
) -> list[dict[str, Any]]:
    page = 1
    runs: list[dict[str, Any]] = []
    while True:
        query = urlencode({"event": event_name, "per_page": 100, "page": page})
        payload = github_request(
            token,
            "GET",
            f"/repos/{TEST_REPO}/actions/workflows/{quote(workflow_file, safe='')}/runs?{query}",
        )
        workflow_runs = payload.get("workflow_runs", [])
        runs.extend(workflow_runs)
        if len(workflow_runs) < 100:
            break
        page += 1
    return runs


def list_issue_comments(token: str, repo: str, pr_number: int) -> list[dict[str, Any]]:
    page = 1
    comments: list[dict[str, Any]] = []
    while True:
        query = urlencode({"per_page": 100, "page": page})
        page_comments = github_request(
            token, "GET", f"/repos/{repo}/issues/{pr_number}/comments?{query}"
        )
        comments.extend(page_comments)
        if len(page_comments) < 100:
            break
        page += 1
    return comments


def find_pr_for_head(token: str, head_owner: str, head_branch: str) -> dict[str, Any] | None:
    query = urlencode(
        {
            "state": "open",
            "head": f"{head_owner}:{head_branch}",
            "per_page": 1,
        }
    )
    payload = github_request(token, "GET", f"/repos/{TEST_REPO}/pulls?{query}")
    return payload[0] if payload else None


def build_scenarios(main_sha=None, test_static_sha=None, fork_sha=None) -> list[dict[str, Any]]:
    return [
        {
            "key": "push-main",
            "label": "Push (C++)",
            "event": "push",
            "workflow_file": CPP_WORKFLOW_FILE,
            "head_repo": TEST_REPO,
            "head_owner": "JacobDomagala",
            "head_branch": "main",
            "head_sha": main_sha,
            "comment_titles": [],
            "query_url": (
                "https://github.com/JacobDomagala/TestRepo/actions/workflows/sa-fixture-cpp.yml"
                "?query=event%3Apush+branch%3Amain"
            ),
        },
        {
            "key": "test-static-analysis",
            "label": "Pull Request (C++)",
            "event": "pull_request",
            "workflow_file": CPP_WORKFLOW_FILE,
            "head_repo": TEST_REPO,
            "head_owner": "JacobDomagala",
            "head_branch": "test-static-analysis",
            "head_sha": test_static_sha,
            "comment_titles": list(CPP_COMMENT_TITLES),
            "query_url": (
                "https://github.com/JacobDomagala/TestRepo/actions/workflows/sa-fixture-cpp.yml"
                "?query=event%3Apull_request"
            ),
        },
        {
            "key": "test-branch-fork",
            "label": "Fork Pull Request (C++)",
            "event": "pull_request",
            "workflow_file": CPP_WORKFLOW_FILE,
            "head_repo": "JacobDTest/TestRepo",
            "head_owner": "JacobDTest",
            "head_branch": "test-branch-fork",
            "head_sha": fork_sha,
            "comment_titles": list(CPP_COMMENT_TITLES),
            "query_url": (
                "https://github.com/JacobDomagala/TestRepo/actions/workflows/sa-fixture-cpp.yml"
                "?query=event%3Apull_request"
            ),
        },
        {
            "key": "push-main-python",
            "label": "Push (Python)",
            "event": "push",
            "workflow_file": PYTHON_WORKFLOW_FILE,
            "head_repo": TEST_REPO,
            "head_owner": "JacobDomagala",
            "head_branch": "main",
            "head_sha": main_sha,
            "comment_titles": [],
            "query_url": (
                "https://github.com/JacobDomagala/TestRepo/actions/workflows/sa-fixture-python.yml"
                "?query=event%3Apush+branch%3Amain"
            ),
        },
        {
            "key": "test-static-analysis-python",
            "label": "Pull Request (Python)",
            "event": "pull_request",
            "workflow_file": PYTHON_WORKFLOW_FILE,
            "head_repo": TEST_REPO,
            "head_owner": "JacobDomagala",
            "head_branch": "test-static-analysis",
            "head_sha": test_static_sha,
            "comment_titles": list(PYTHON_COMMENT_TITLES),
            "query_url": (
                "https://github.com/JacobDomagala/TestRepo/actions/workflows/sa-fixture-python.yml"
                "?query=event%3Apull_request"
            ),
        },
        {
            "key": "test-branch-fork-python",
            "label": "Fork Pull Request (Python)",
            "event": "pull_request",
            "workflow_file": PYTHON_WORKFLOW_FILE,
            "head_repo": "JacobDTest/TestRepo",
            "head_owner": "JacobDTest",
            "head_branch": "test-branch-fork",
            "head_sha": fork_sha,
            "comment_titles": list(PYTHON_COMMENT_TITLES),
            "query_url": (
                "https://github.com/JacobDomagala/TestRepo/actions/workflows/sa-fixture-python.yml"
                "?query=event%3Apull_request"
            ),
        },
    ]


def candidate_head_branches(run: dict[str, Any]) -> set[str]:
    branches = {run.get("head_branch")}
    for pull_request in run.get("pull_requests") or []:
        head = pull_request.get("head") or {}
        branches.add(head.get("ref"))
    return {branch for branch in branches if branch}


def candidate_head_repos(run: dict[str, Any]) -> set[str]:
    repos = {((run.get("head_repository") or {}).get("full_name"))}
    for pull_request in run.get("pull_requests") or []:
        head = pull_request.get("head") or {}
        repo = head.get("repo") or {}
        repos.add(repo.get("full_name"))
    return {repo for repo in repos if repo}


def candidate_head_shas(run: dict[str, Any]) -> set[str]:
    shas = {run.get("head_sha"), ((run.get("head_commit") or {}).get("id"))}
    for pull_request in run.get("pull_requests") or []:
        head = pull_request.get("head") or {}
        shas.add(head.get("sha"))
    return {sha for sha in shas if sha}


def matching_run(run: dict[str, Any], scenario: dict[str, Any], triggered_at: datetime) -> bool:
    if run.get("event") != scenario["event"]:
        return False

    branches = candidate_head_branches(run)
    if branches and scenario["head_branch"] not in branches:
        return False

    shas = candidate_head_shas(run)
    if scenario["head_sha"] not in shas:
        return False

    repos = candidate_head_repos(run)
    if scenario["head_repo"] and repos and scenario["head_repo"] not in repos:
        return False

    created_at = parse_github_datetime(run["created_at"])
    return created_at >= triggered_at


def find_matching_run(
    runs: list[dict[str, Any]], scenario: dict[str, Any], triggered_at: datetime
) -> dict[str, Any] | None:
    candidates = [
        run for run in runs if matching_run(run, scenario, triggered_at)
    ]
    if not candidates:
        return None
    return max(candidates, key=lambda run: run["created_at"])


def extract_run_metadata(run: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": run["id"],
        "workflow_id": run["workflow_id"],
        "attempt": run["run_attempt"],
        "started_at": run["run_started_at"],
        "html_url": run["html_url"],
        "status": run["status"],
        "conclusion": run.get("conclusion"),
        "created_at": run["created_at"],
        "updated_at": run["updated_at"],
    }


def comments_by_title(
    comments: list[dict[str, Any]], titles: list[str], updated_after: datetime | None = None
) -> dict[str, list[dict[str, Any]]]:
    matches: dict[str, list[dict[str, Any]]] = {title: [] for title in titles}

    for comment in comments:
        if (comment.get("user") or {}).get("login") != "github-actions[bot]":
            continue
        body = comment.get("body") or ""
        updated_at = parse_github_datetime(comment["updated_at"])
        if updated_after is not None and updated_at < updated_after:
            continue

        heading = body.partition("\n")[0].strip()
        for title in titles:
            if heading == report_heading(title):
                matches[title].append(
                    {
                        "title": title,
                        "url": comment["html_url"],
                        "body": body,
                        "updated_at": comment["updated_at"],
                    }
                )

    return {title: items for title, items in matches.items() if items}


def find_matching_comments(
    token: str, pr_number: int, run_metadata: dict[str, Any], titles: list[str]
) -> dict[str, dict[str, Any]]:
    comments = list_issue_comments(token, TEST_REPO, pr_number)
    run_started_at = parse_github_datetime(run_metadata["started_at"])
    recent_comments = comments_by_title(comments, titles, updated_after=run_started_at)

    latest_by_title: dict[str, dict[str, Any]] = {}
    for title, matches in recent_comments.items():
        latest_by_title[title] = max(matches, key=lambda comment: comment["updated_at"])

    return latest_by_title


def fork_result_comments(token: str, pr_number: int, run: dict[str, Any]) -> list[dict[str, str]]:
    expected = (
        f"<!-- static-analysis-workflow-{run['workflow_id']} -->\n"
        f"Static analysis **{run['conclusion']}**. [View the report]({run['html_url']})."
    )
    marker = expected.splitlines()[0]
    published = [
        comment
        for comment in list_issue_comments(token, TEST_REPO, pr_number)
        if (comment.get("user") or {}).get("login") == "github-actions[bot]"
        and (comment.get("body") or "").startswith(marker)
    ]
    if len(published) == 1 and published[0]["body"] == expected:
        return [{"title": "Analysis report", "url": published[0]["html_url"]}]
    return []


def find_comment_links(
    token: str, pr_number: int, run_metadata: dict[str, Any], titles: list[str]
) -> list[dict[str, Any]]:
    latest_by_title = find_matching_comments(token, pr_number, run_metadata, titles)

    return [
        {"title": title, "url": latest_by_title[title]["url"]}
        for title in titles
        if title in latest_by_title
    ]


def collect_status(args: argparse.Namespace) -> int:
    triggered_at = parse_github_datetime(args.triggered_at)
    scenarios = build_scenarios(args.main_sha, args.test_static_sha, args.fork_sha)
    deadline = time.monotonic() + args.timeout_seconds

    while True:
        runs_by_workflow_and_event: dict[tuple[str, str], list[dict[str, Any]]] = {}
        for scenario in scenarios:
            cache_key = (scenario["workflow_file"], scenario["event"])
            if cache_key not in runs_by_workflow_and_event:
                runs_by_workflow_and_event[cache_key] = list_workflow_runs(
                    args.token, scenario["workflow_file"], scenario["event"]
                )

        all_ready = True
        for scenario in scenarios:
            run = find_matching_run(
                runs_by_workflow_and_event[
                    (scenario["workflow_file"], scenario["event"])
                ],
                scenario,
                triggered_at,
            )
            scenario["run"] = extract_run_metadata(run) if run else None

            if scenario["event"] == "pull_request":
                pr = find_pr_for_head(
                    args.token, scenario["head_owner"], scenario["head_branch"]
                )
                scenario["pr"] = (
                    {
                        "number": pr["number"],
                        "html_url": pr["html_url"],
                        "merge_commit_sha": pr["merge_commit_sha"],
                    }
                    if pr and pr["head"]["sha"] == scenario["head_sha"]
                    else None
                )
            else:
                scenario["pr"] = None

            if args.phase == "started":
                if scenario["run"] is None:
                    all_ready = False
            else:
                run_metadata = scenario["run"]
                if run_metadata is None or run_metadata["status"] != "completed":
                    all_ready = False

                if (
                    scenario["pr"]
                    and run_metadata
                    and run_metadata["status"] == "completed"
                ):
                    pr_number = scenario["pr"]["number"]
                    if scenario["head_repo"] != TEST_REPO:
                        scenario["comment_links"] = fork_result_comments(
                            args.token, pr_number, run_metadata
                        )
                        # The trusted publisher starts after the analysis run finishes.
                        if len(scenario["comment_links"]) != 1:
                            all_ready = False
                    else:
                        scenario["comment_links"] = find_comment_links(
                            args.token,
                            pr_number,
                            run_metadata,
                            scenario["comment_titles"],
                        )
                        if len(scenario["comment_links"]) != len(
                            scenario["comment_titles"]
                        ):
                            all_ready = False
                else:
                    scenario["comment_links"] = []
                    if scenario["event"] == "pull_request":
                        all_ready = False

        if all_ready or time.monotonic() >= deadline:
            break
        time.sleep(POLL_SECONDS)

    if args.phase == "completed":
        for scenario in scenarios:
            if "comment_links" not in scenario:
                scenario["comment_links"] = []

    result = {
        "phase": args.phase,
        "timed_out": not all_ready,
        "generated_at": format_now(),
        "scenarios": scenarios,
    }

    with open(args.output, "w", encoding="utf-8") as file:
        json.dump(result, file, indent=2)
        file.write("\n")

    return 0


def human_status(scenario: dict[str, Any]) -> str:
    run = scenario.get("run")
    if run is None:
        return "waiting for workflow run"

    if run["status"] != "completed":
        return "in progress"

    conclusion = run.get("conclusion") or "completed"
    if conclusion == "success":
        return "success"
    return conclusion.replace("_", " ")


def scenario_verification_error(scenario: dict[str, Any]) -> str | None:
    run = scenario.get("run")
    if run is None:
        return "workflow run was not detected"

    if run["status"] != "completed":
        return "workflow run did not complete"

    if run.get("conclusion") != "failure":
        return f"expected findings to fail the workflow, got {run.get('conclusion')}"

    if scenario["event"] != "pull_request":
        return None

    if scenario.get("pr") is None:
        return "pull request was not found"

    if not scenario.get("comment_links"):
        return "result comments were not found"

    return None


def display_status(scenario: dict[str, Any]) -> str:
    error = scenario_verification_error(scenario)
    if error is not None:
        if scenario.get("run") is None:
            return "Waiting"
        if scenario.get("run", {}).get("status") != "completed":
            return "In progress"
        return "Needs attention"

    if "verified" not in scenario:
        return "Awaiting verification"
    return "Verified" if scenario["verified"] else "Verification failed"


def overall_status(status_data: dict[str, Any]) -> str:
    if status_data.get("timed_out"):
        return "Timed out waiting for downstream results"
    if status_data.get("verified") is True:
        return "All downstream results verified"
    if status_data.get("verified") is False:
        return "Result verification failed"
    return "Waiting for downstream results"


def render_link_cell(label: str, url: str) -> str:
    return f"[{label}]({url})"


def render_comment_links(comment_links: list[dict[str, Any]]) -> str:
    if not comment_links:
        return "n/a"
    return "<br>".join(
        render_link_cell(link["title"], link["url"]) for link in comment_links
    )


def render_run_link(scenario: dict[str, Any]) -> str:
    run = scenario.get("run")
    if run is not None:
        return render_link_cell("Workflow run", run["html_url"])

    if scenario.get("query_url"):
        return render_link_cell("Workflow query", scenario["query_url"])

    return "n/a"


def render_pr_link(scenario: dict[str, Any]) -> str:
    pr = scenario.get("pr")
    if pr is not None:
        return render_link_cell("PR", pr["html_url"])

    if scenario["event"] == "pull_request":
        return "not found"

    return "n/a"


def render_comment_cell(scenario: dict[str, Any]) -> str:
    comment_links = scenario.get("comment_links", [])
    if comment_links:
        return render_comment_links(comment_links)

    pr = scenario.get("pr")
    run = scenario.get("run")
    if pr is not None and run is not None and run["status"] == "completed":
        return "not found"

    return "n/a"


def slugify_title(title: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", title.lower()).strip("-")


def report_heading(title: str) -> str:
    return f'## <p align="center"><b> :zap: {title} :zap: </b></p>'


def normalize_comment_body(body: str) -> str:
    normalized = body.replace("\r\n", "\n").replace("\r", "\n")
    # The published image also reports the older hicpp alias for this same check.
    normalized = normalized.replace(
        "[cppcoreguidelines-special-member-functions,hicpp-special-member-functions,",
        "[cppcoreguidelines-special-member-functions,",
    )
    normalized = "\n".join(line.rstrip() for line in normalized.split("\n")).strip()
    return normalized + "\n"


# Keys are action step names in the reusable TestRepo workflow.
STEP_TITLES = {
    CPP_WORKFLOW_FILE: {
        "Analyze the CMake project": CPP_COMMENT_TITLES[0],
        "Analyze the user compilation database": CPP_COMMENT_TITLES[1],
    },
    PYTHON_WORKFLOW_FILE: {"Run Pylint": PYTHON_COMMENT_TITLES[0]},
}


def step_logs(token, job_id, steps):
    # gh run view can label lines UNKNOWN STEP when the run archive has only
    # whole-job logs. Read the verified job and use the runner's action groups.
    output = subprocess.check_output(
        [
            "gh",
            "api",
            "--allow-escape-sequences",
            f"repos/{TEST_REPO}/actions/jobs/{job_id}/logs",
        ],
        env={**os.environ, "GH_TOKEN": token},
        text=True,
    )
    by_title = {title: step for step, title in steps.items()}
    logs = {}
    in_action_inputs = False
    step = None
    for raw in output.splitlines():
        line = LOG_PREFIX_PATTERN.sub("", raw)
        if line.startswith("##[group]Run ") or line == "Post job cleanup.":
            in_action_inputs = line.startswith(
                "##[group]Run JacobDomagala/StaticAnalysis@"
            )
            step = None
        elif in_action_inputs:
            if line == "##[endgroup]":
                in_action_inputs = False
            elif line.startswith("  comment_title: "):
                step = by_title.get(line.removeprefix("  comment_title: "))
                if step:
                    if step in logs:
                        raise ValueError(f"{step}: duplicate action invocation")
                    logs[step] = []
        elif step:
            logs[step].append(line)
    return logs


def verify_analysis_steps(token, run, job_name, steps):
    jobs = github_request(
        token,
        "GET",
        f"/repos/{TEST_REPO}/actions/runs/"
        f"{run['id']}/attempts/{run['attempt']}/jobs",
    )["jobs"]
    active = [job for job in jobs if job["conclusion"] != "skipped"]
    if (
        len(active) != 1
        or active[0]["name"] != job_name
        or active[0]["conclusion"] != "failure"
    ):
        raise ValueError(f"expected one active job named {job_name}")
    outcomes = {s["name"]: s["conclusion"] for s in active[0]["steps"]}
    for step in steps:
        if outcomes.get(step) != "failure":
            raise ValueError(
                f"{step}: expected failure for findings, got {outcomes.get(step)}"
            )
    for step, outcome in outcomes.items():
        if step not in steps and outcome not in ("success", "skipped"):
            raise ValueError(f"unexpected {outcome} in {step}")
    return active[0]["id"]


def fork_report(lines, title):
    headings = [
        i for i, line in enumerate(lines) if line.rstrip() == report_heading(title)
    ]
    if len(headings) != 1:
        raise ValueError(f"{title}: expected one fork report")
    # The database patcher may flush its informational message after the report.
    return "\n".join(
        line
        for line in lines[headings[0] :]
        if not line.startswith("[INFO] Patching compile_commands.json:")
    )


def verify_scenario(token, scenario, fixtures_dir, console_dir):
    run = scenario["run"]
    steps = STEP_TITLES[scenario["workflow_file"]]
    is_push = scenario["event"] == "push"
    is_fork = scenario["head_repo"] != TEST_REPO
    job_name = "read-only / analyze" if is_push or is_fork else "same-repo-pr / analyze"
    job_id = verify_analysis_steps(token, run, job_name, steps)
    logs = step_logs(token, job_id, steps) if is_push or is_fork else {}
    if is_fork and len(fork_result_comments(token, scenario["pr"]["number"], run)) != 1:
        raise ValueError("expected one publisher comment linking to this run")
    if not (is_push or is_fork):
        comments = list_issue_comments(token, TEST_REPO, scenario["pr"]["number"])
        matches = comments_by_title(comments, scenario["comment_titles"])

    diffs = []
    for step, title in steps.items():
        name = f"{scenario['key']}__{slugify_title(title)}"
        if is_push:
            fixture = console_dir / (name + ".txt")
            actual = normalize_console_output("\n".join(logs.get(step, [])))
            expected = fixture.read_text(encoding="utf-8")
        else:
            fixture = fixtures_dir / (name + ".md")
            expected = fixture.read_text(encoding="utf-8")
            if is_fork:
                lines = logs.get(step, [])
                actual = fork_report(lines, title)
                expected = expected.replace("<SHA>", scenario["head_sha"])
            else:
                found = matches.get(title, [])
                if len(found) != 1 or not (
                    run["started_at"] <= found[0]["updated_at"] <= run["updated_at"]
                ):
                    raise ValueError(
                        f"{step}: expected one bot comment updated by this run"
                    )
                actual = found[0]["body"]
                merge_sha = scenario["pr"].get("merge_commit_sha")
                if not merge_sha:
                    raise ValueError(f"{step}: missing PR merge commit")
                expected = expected.replace("<SHA>", merge_sha)
            expected = normalize_comment_body(expected)
            actual = normalize_comment_body(actual)
        diffs.extend(
            difflib.unified_diff(
                expected.splitlines(),
                actual.splitlines(),
                fromfile=str(fixture),
                tofile=f"{job_name} / {step}",
                lineterm="",
            )
        )
    return diffs


def verify_results(args: argparse.Namespace) -> int:
    path = Path(args.status_file)
    status = json.loads(path.read_text(encoding="utf-8"))
    failures = []
    for scenario in status["scenarios"]:
        try:
            error = scenario_verification_error(scenario)
            if error:
                raise ValueError(error)
            differences = verify_scenario(
                args.token,
                scenario,
                Path(args.fixtures_dir),
                Path(args.console_fixtures_dir),
            )
        except (
            ValueError,
            RuntimeError,
            OSError,
            subprocess.CalledProcessError,
        ) as error:
            differences = [str(error)]
        scenario["verified"] = not differences
        if differences:
            failures.extend([scenario["label"], *differences, ""])
    expected_keys = {s["key"] for s in build_scenarios()}
    keys = [s["key"] for s in status["scenarios"]]
    if set(keys) != expected_keys or len(keys) != len(expected_keys):
        failures.append("Expected one result for every TestRepo scenario")
    if status["timed_out"]:
        failures.append("Downstream collection incomplete")
    status["verified"] = not failures
    path.write_text(json.dumps(status, indent=2) + "\n", encoding="utf-8")
    details = re.sub(
        r"[\x00-\x08\x0b-\x1f\x7f-\x9f]",
        lambda match: ascii(match.group())[1:-1],
        "\n".join(failures),
    )
    Path(args.diff_output).write_text(details, encoding="utf-8")
    if failures:
        print(details)
    return int(bool(failures))


def render_comment_body(
    status_data: dict[str, Any], run_url: str, run_label: str
) -> str:
    lines = [
        "## TestRepo Integration Status",
        "",
        COMMENT_MARKER,
        "",
        "| Summary | Value |",
        "| --- | --- |",
        f"| Overall status | `{overall_status(status_data)}` |",
        f"| Source workflow | [{run_label}]({run_url}) |",
        f"| Last updated | `{format_now()}` |",
        "",
    ]

    if status_data.get("timed_out"):
        lines.extend(
            [
                "> Timed out while waiting for at least one downstream workflow state change.",
                "",
            ]
        )

    lines.extend(
        [
            "### Scenarios",
            "",
            "| Scenario | Status | Workflow | PR | Result comments |",
            "| --- | --- | --- | --- | --- |",
        ]
    )

    for scenario in status_data["scenarios"]:
        lines.append(
            "| "
            f"{scenario['label']} | "
            f"`{display_status(scenario)}` | "
            f"{render_run_link(scenario)} | "
            f"{render_pr_link(scenario)} | "
            f"{render_comment_cell(scenario)} |"
        )

    return "\n".join(lines)


def upsert_comment(args: argparse.Namespace) -> int:
    with open(args.status_file, "r", encoding="utf-8") as file:
        status_data = json.load(file)

    body = render_comment_body(status_data, args.run_url, args.run_label)
    comments = list_issue_comments(args.token, args.repo, int(args.pr_number))

    existing = next(
        (comment for comment in comments if COMMENT_MARKER in (comment.get("body") or "")),
        None,
    )

    if existing is None:
        github_request(
            args.token,
            "POST",
            f"/repos/{args.repo}/issues/{args.pr_number}/comments",
            {"body": body},
        )
    else:
        github_request(
            args.token,
            "PATCH",
            f"/repos/{args.repo}/issues/comments/{existing['id']}",
            {"body": body},
        )

    return 0


def main() -> int:
    args = parse_args()

    if args.command == "collect":
        return collect_status(args)
    if args.command == "upsert-comment":
        return upsert_comment(args)
    if args.command == "verify-results":
        return verify_results(args)

    raise RuntimeError(f"Unsupported command {args.command}")


if __name__ == "__main__":
    sys.exit(main())
