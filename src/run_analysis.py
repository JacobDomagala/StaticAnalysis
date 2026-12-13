"""Run analyzers with argument vectors and report their diagnostics."""

import json
import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import sys
import tempfile

from src import patch_compile_commands
from src.get_files_to_check import select_files


def arguments(name):
    return shlex.split(os.environ.get(f"INPUT_{name}", ""))


def git(workspace, *args):
    return subprocess.check_output(
        ["git", "-c", f"safe.directory={workspace}", "-C", workspace, *args]
    )


def pr_selection(workspace):
    if os.getenv("INPUT_REPORT_PR_CHANGES_ONLY", "").lower() != "true":
        return None, "", ""
    event_path = os.getenv("GITHUB_EVENT_PATH")
    event = (
        json.loads(Path(event_path).read_text(encoding="utf-8")) if event_path else {}
    )
    pr = event.get("pull_request")
    if pr:
        base, head = pr["base"]["sha"], pr["head"]["sha"]
    else:
        base, head = (
            f"origin/{os.environ['GITHUB_BASE_REF']}",
            f"origin/{os.environ['GITHUB_HEAD_REF']}",
        )
    shallow = git(workspace, "rev-parse", "--is-shallow-repository").strip() == b"true"
    try:
        if shallow:
            git(workspace, "fetch", "--no-tags", "--unshallow", "origin")
        common = git(workspace, "merge-base", base, head)
    except subprocess.CalledProcessError:
        git(workspace, "fetch", "--no-tags", "origin", *([base, head] if pr else []))
        common = git(workspace, "merge-base", base, head)
    common = common.decode().strip()
    names = git(
        workspace,
        "diff",
        "--diff-filter=ACMRT",
        "--name-only",
        "-z",
        common,
        head,
        "--",
    )
    return [os.fsdecode(name) for name in names.split(b"\0") if name], common, head


def analyze_python(workspace, files, temporary):
    output = temporary / "pylint.json"
    if files:
        result = subprocess.run(
            [
                "pylint",
                *arguments("PYLINT_ARGS"),
                f"--output-format=json:{output}",
                *files,
            ],
            cwd=workspace,
            check=False,
        )
        # Pylint uses bits 1..16 for fatal/error/warning/refactor/convention
        # diagnostics. Bit 32 denotes invalid usage.
        if result.returncode not in range(32) or not output.is_file():
            raise SystemExit(f"Pylint did not complete (exit {result.returncode}).")
    else:
        output.write_text("[]", encoding="utf-8")
    return ["-pl", output]


def compilation_database(workspace, temporary, files):
    build = workspace / "build"
    supplied = os.getenv("INPUT_COMPILE_COMMANDS")
    if supplied:
        database = workspace / supplied
        if os.getenv("INPUT_COMPILE_COMMANDS_REPLACE_PREFIX") == "true":
            patch_compile_commands.patch_compile_commands(str(database))
    elif os.getenv("INPUT_USE_CMAKE") == "true":
        subprocess.run(
            [
                "cmake",
                *arguments("CMAKE_ARGS"),
                "-DCMAKE_EXPORT_COMPILE_COMMANDS=ON",
                "-S",
                workspace,
                "-B",
                build,
            ],
            cwd=build,
            check=True,
        )
        database = build / "compile_commands.json"
    else:
        database = None

    filtered = temporary / "compile_commands.json"
    if database is not None:
        selected = set(files)
        entries = json.loads(database.read_text(encoding="utf-8"))
        if not isinstance(entries, list) or not entries:
            raise SystemExit(f"Empty or invalid compilation database: {database}")
        entries = [
            entry
            for entry in entries
            if str((Path(entry["directory"]) / entry["file"]).resolve()) in selected
        ]
        if entries:
            filtered.write_text(json.dumps(entries), encoding="utf-8")
            return filtered, True
        if any(Path(name).suffix in {".c", ".cc", ".cpp", ".cxx"} for name in files):
            raise SystemExit(
                f"No selected source file matches an entry in {database}. Check its paths."
            )

    # Header-only selections and projects without a build system have no matching entry.
    # Keep this fallback private to the run so it cannot affect another analysis.
    entries = []
    for name in files:
        compiler = "clang" if name.endswith(".c") else "clang++"
        # IWYU replaces the compiler executable, losing clang++'s header language.
        language = ["-x", "c++-header"] if name.endswith((".h", ".hcc")) else []
        entries.append(
            {
                "directory": str(workspace),
                "file": name,
                "arguments": [compiler, *language, "-c", name],
            }
        )
    filtered.write_text(json.dumps(entries), encoding="utf-8")
    return filtered, False


def run_iwyu(workspace, database):
    """Run the IWYU driver and resolve its diagnostics relative to each build directory."""
    groups: dict[str, list] = {}
    for entry in json.loads(database.read_text(encoding="utf-8")):
        groups.setdefault(entry["directory"], []).append(entry)

    output = database.with_name("iwyu.txt")
    group_database = database.with_name("iwyu.json")
    status = 0
    with output.open("w", encoding="utf-8") as log:
        for directory, entries in groups.items():
            group_database.write_text(json.dumps(entries), encoding="utf-8")
            result = subprocess.run(
                [
                    "iwyu_tool.py",
                    "-p",
                    group_database,
                    "-o",
                    "clang-warning",
                    "--",
                    *arguments("IWYU_ARGS"),
                ],
                cwd=workspace,
                stdout=subprocess.PIPE,
                stderr=subprocess.STDOUT,
                text=True,
                check=False,
            )
            # Keep source diagnostics even when Clang reports a compilation error.
            if result.returncode:
                status = result.returncode
                print(result.stdout, file=sys.stderr)
            for line in result.stdout.splitlines():
                match = re.match(r"(.+?)(:\d+:\d+: .*)", line)
                if match:
                    path = (Path(directory) / match[1]).resolve()
                    if path.is_relative_to(workspace) and path.is_file():
                        print(f"{path}{match[2]}", file=log)
    return ["--iwyu", output, "--iwyu-status", str(status)]


def analyze_cpp(workspace, files, temporary):
    build = workspace / "build"
    cpp_output = temporary / "cppcheck.txt"
    tidy_output = temporary / "clang-tidy.txt"
    cpp_status = 0
    cpp_output.touch()
    tidy_output.touch()
    tidy_status = 0
    iwyu_options = []
    if files:
        database, project = compilation_database(workspace, temporary, files)
        if project:
            inputs = [
                f"--project={database}",
                *(f"-i{workspace / path}" for path in arguments("EXCLUDE_DIR")),
            ]
        else:
            inputs = ["-j", str(os.cpu_count() or 1), *files]
        cpp_status = subprocess.run(
            [
                "cppcheck",
                *arguments("CPPCHECK_ARGS"),
                f"--output-file={cpp_output}",
                *inputs,
            ],
            cwd=build,
            check=False,
        ).returncode
        if cpp_status:
            print(f"cppcheck exited with status {cpp_status}", file=sys.stderr)
            print(cpp_output.read_text(errors="replace"), file=sys.stderr)

        runner = (
            os.getenv("RUN_CLANG_TIDY_BIN")
            or shutil.which("run-clang-tidy")
            or f"run-clang-tidy-{os.getenv('CLANG_VERSION', '23')}"
        )
        with tidy_output.open("wb") as log:
            result = subprocess.run(
                [
                    runner,
                    *arguments("CLANG_TIDY_ARGS"),
                    "-p",
                    database.parent,
                ],
                stdout=log,
                stderr=subprocess.STDOUT,
                cwd=build,
                check=False,
            )
        tidy_status = result.returncode
        if tidy_status:
            print(f"run-clang-tidy exited with status {tidy_status}", file=sys.stderr)
            with tidy_output.open("rb") as log:
                shutil.copyfileobj(log, sys.stderr.buffer)

        if os.getenv("INPUT_USE_IWYU", "").lower() == "true":
            iwyu_options = run_iwyu(workspace, database)

    return [
        "-cc",
        cpp_output,
        "-ct",
        tidy_output,
        "--cppcheck-status",
        str(cpp_status),
        "--clang-status",
        str(tidy_status),
        *iwyu_options,
    ]


def main():
    workspace = Path(os.environ["GITHUB_WORKSPACE"]).resolve()
    language = os.getenv("INPUT_LANGUAGE", "c++").lower()
    if language not in ("c++", "python"):
        raise SystemExit(f"Unsupported language: {language}")
    includes = os.getenv("INPUT_PYTHON_DIRS") if language == "python" else None
    if language == "python" and not includes:
        raise SystemExit(
            "Set python_dirs to the directories containing the Python source."
        )
    selected, common, head = pr_selection(workspace)
    files = select_files(
        workspace, os.getenv("INPUT_EXCLUDE_DIR"), selected, language, includes
    )
    console = os.getenv("INPUT_FORCE_CONSOLE_PRINT") == "true" or not os.getenv(
        "INPUT_PR_NUM"
    )
    fork_head = os.getenv("SA_FORK_HEAD_SHA")
    if fork_head:
        # GitHub's default PR checkout is a merge commit in the base repo.
        os.environ["GITHUB_SHA"] = git(workspace, "rev-parse", "HEAD").decode().strip()
        console = console or not os.getenv("GITHUB_STEP_SUMMARY")
    elif not os.getenv("INPUT_GITHUB_TOKEN"):
        console = True
    if os.getenv("INPUT_VERBOSE") == "true":
        print(f"Analyzing {len(files)} files in {workspace}", flush=True)
    analyzer = analyze_cpp if language == "c++" else analyze_python
    with tempfile.TemporaryDirectory() as directory:
        options = analyzer(workspace, files, Path(directory))
        module = "cpp" if language == "c++" else "python"
        cmd = [
            sys.executable,
            "-m",
            f"src.static_analysis_{module}",
            *options,
            "-o",
            str(console).lower(),
            "-fk",
            str(bool(fork_head and fork_head == os.getenv("GITHUB_SHA"))).lower(),
            "--common",
            common,
            "--head",
            head,
        ]
        return subprocess.run(cmd, check=False).returncode


if __name__ == "__main__":
    sys.exit(main())
