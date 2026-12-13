"""Run the built action with a private checkout and real analyzers."""

import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest


class ActionImageTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.checkout = Path(temporary.name)
        self.git("init", "--quiet")
        self.git("config", "user.email", "test@example.org")
        self.git("config", "user.name", "Integration test")

    def git(self, *args):
        return subprocess.check_output(
            ["git", "-C", self.checkout, *args], text=True
        ).strip()

    def commit(self, message):
        self.git("add", ".")
        self.git("commit", "-qm", message)
        return self.git("rev-parse", "HEAD")

    def run_action(self, language, *, fork=None, same_repo_pr=False, **inputs):
        workspace = "/github/workspace"
        env = {
            "GITHUB_WORKSPACE": workspace,
            "GITHUB_EVENT_NAME": "push",
            "INPUT_LANGUAGE": language,
            "INPUT_USE_CMAKE": "false",
            "INPUT_PYTHON_DIRS": ".",
            "INPUT_REPO": "base/fixture",
            "INPUT_COMMENT_TITLE": "Integration fixture",
        }
        if fork:
            base, head = fork
            pr = {
                "base": {"sha": base, "repo": {"id": 1}},
                "head": {"sha": head, "repo": {"id": 2}},
            }
            (self.checkout / "event.json").write_text(json.dumps({"pull_request": pr}))
            env.update(
                GITHUB_EVENT_NAME="pull_request",
                GITHUB_EVENT_PATH=workspace + "/event.json",
                GITHUB_STEP_SUMMARY=workspace + "/summary",
                INPUT_PR_REPO="fork/fixture",
                INPUT_PR_NUM="1",
            )
        if same_repo_pr:
            env.update(
                GITHUB_EVENT_NAME="pull_request",
                GITHUB_EVENT_PATH=workspace + "/event.json",
                GITHUB_STEP_SUMMARY=workspace + "/summary",
                INPUT_PR_NUM="1",
            )
        env.update({"INPUT_" + key.upper(): value for key, value in inputs.items()})
        command = [
            "docker",
            "run",
            "--rm",
            "--network=none",
            "--volume",
            f"{self.checkout}:{workspace}",
        ]
        if env["INPUT_USE_CMAKE"] == "true":
            # Keep root-owned CMake files out of the runner's temporary checkout.
            command.extend(["--volume", f"{workspace}/build"])
        for key, value in env.items():
            command.extend(["--env", f"{key}={value}"])
        command.append(os.getenv("SA_TEST_IMAGE", "static-analysis-integration:test"))
        return subprocess.run(
            command,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            check=False,
        )

    def test_clean_sources_and_empty_selection(self):
        (self.checkout / "main.cpp").write_text("int main() { return 0; }\n")
        (self.checkout / "clean.py").write_text('"""Clean module."""\n')
        (self.checkout / "excluded").mkdir()
        (self.checkout / "excluded/broken.py").write_text("broken syntax !\n")
        for language, inputs in [
            ("C++", {}),
            ("C++", {"use_iwyu": "true"}),
            ("Python", {"exclude_dir": "excluded"}),
            ("Python", {"python_dirs": "absent"}),
        ]:
            with self.subTest(language=language, inputs=inputs):
                result = self.run_action(language, **inputs)
                self.assertEqual(result.returncode, 0, result.stdout)
                self.assertNotIn("Issues found!", result.stdout)

    def test_iwyu_is_opt_in_and_respects_pr_lines(self):
        source = self.checkout / "source file.cpp"
        source.write_text("#include <vector>\nint main() { return 0; }\n")
        base = self.commit("existing include")
        source.write_text(
            "#include <vector>\n#include <map>\nint main() { return 0; }\n"
        )
        head = self.commit("added include")
        result = self.run_action("C++")
        self.assertEqual(result.returncode, 0, result.stdout)
        result = self.run_action(
            "C++", fork=(base, head), use_iwyu="true", report_pr_changes_only="true"
        )
        self.assertEqual(result.returncode, 1, result.stdout)
        report = (self.checkout / "summary").read_text()
        self.assertIn("include-what-you-use found 1 issue!", report)
        self.assertIn(f"/fork/fixture/blob/{head}/source%20file.cpp#L2", report)
        self.assertIn("superfluous '#include <map>'", report)
        self.assertNotIn("superfluous '#include <vector>'", report)

        console = self.run_action(
            "C++",
            fork=(base, head),
            use_iwyu="true",
            report_pr_changes_only="true",
            force_console_print="true",
        )
        self.assertEqual(console.returncode, 1, console.stdout)
        self.assertIn("superfluous '#include <map>'", console.stdout)
        self.assertNotIn("superfluous '#include <vector>'", console.stdout)

    def test_iwyu_uses_cpp_for_standalone_headers(self):
        (self.checkout / "example.h").write_text("#include <vector>\nclass Foo {};\n")
        result = self.run_action("C++", use_iwyu="true")
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn("include-what-you-use results:", result.stdout)
        self.assertIn(
            "example.h:1:1: warning: superfluous '#include <vector>'", result.stdout
        )

    def test_iwyu_reports_missing_direct_include_with_cmake(self):
        (self.checkout / "CMakeLists.txt").write_text(
            "cmake_minimum_required(VERSION 3.20)\nproject(example LANGUAGES CXX)\n"
            "add_executable(example main.cpp)\n"
        )
        (self.checkout / "value.h").write_text("struct Value { int n; };\n")
        (self.checkout / "wrapper.h").write_text('#include "value.h"\n')
        (self.checkout / "main.cpp").write_text(
            '#include "wrapper.h"\nint main() { return Value{0}.n; }\n'
        )
        result = self.run_action(
            "C++", use_cmake="true", use_iwyu="true", iwyu_args="-Xiwyu --no_fwd_decls"
        )
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn("include-what-you-use results:", result.stdout)
        self.assertIn(
            """main.cpp:1:1: warning: add '#include "value.h"'""", result.stdout
        )

    def test_non_cmake_fallback_reports_real_diagnostic(self):
        (self.checkout / "source file.cpp").write_text(
            "int main() { return missing_name; }\n"
        )
        result = self.run_action("C++")
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn("clang-tidy results:", result.stdout)
        self.assertIn("source file.cpp:1:", result.stdout)
        self.assertIn("use of undeclared identifier 'missing_name'", result.stdout)

    def test_fork_pr_only_summary_and_forced_console(self):
        source = self.checkout / "module.py"
        source.write_text("print(existing_name)\n")
        base = self.commit("base")
        source.write_text("print(existing_name)\nprint(added_name)\n")
        head = self.commit("head")
        inputs = {
            "report_pr_changes_only": "true",
            "pylint_args": "--disable=all --enable=undefined-variable",
        }
        result = self.run_action("Python", fork=(base, head), **inputs)
        self.assertEqual(result.returncode, 1, result.stdout)
        summary = self.checkout / "summary"
        report = summary.read_text()
        self.assertIn("PyLint found 1 issue!", report)
        self.assertIn(f"/fork/fixture/blob/{head}/module.py#L2", report)
        self.assertIn("E0602: Undefined variable 'added_name'", report)
        self.assertNotIn("Undefined variable 'existing_name'", report)

        summary.unlink()
        result = self.run_action(
            "Python",
            fork=(base, head),
            force_console_print="true",
            **inputs,
        )
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn("PyLint results:", result.stdout)
        self.assertIn("module.py:2 E0602:", result.stdout)
        self.assertNotIn("module.py:1 E0602:", result.stdout)
        self.assertFalse(summary.exists())

    def test_cpp_pr_only_ignores_existing_diagnostics(self):
        source = self.checkout / "main.cpp"
        source.write_text("int main() { int *ptr = nullptr; return *ptr; }\n")
        base = self.commit("base")
        source.write_text(
            "int main() { int *ptr = nullptr; return *ptr; }\n// Added comment\n"
        )
        head = self.commit("head")
        for console in ("true", "false"):
            with self.subTest(console=console):
                result = self.run_action(
                    "C++",
                    fork=(base, head),
                    force_console_print=console,
                    report_pr_changes_only="true",
                )
                self.assertEqual(result.returncode, 0, result.stdout)
                self.assertNotIn("##[error] Issues found!", result.stdout)
                if console == "false":
                    self.assertIn(
                        "Integration fixture - no issues found!",
                        (self.checkout / "summary").read_text(),
                    )

    def test_unrelated_pr_change_produces_clean_summary(self):
        (self.checkout / "broken.py").write_text("invalid syntax !\n")
        base = self.commit("base")
        (self.checkout / "README.md").write_text("documentation\n")
        head = self.commit("head")
        result = self.run_action(
            "Python", fork=(base, head), report_pr_changes_only="true"
        )
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertIn(
            "Integration fixture - no issues found!",
            (self.checkout / "summary").read_text(),
        )

    def test_same_repo_without_token_falls_back_to_console(self):
        (self.checkout / "module.py").write_text("print(unknown_name)\n")
        (self.checkout / "event.json").write_text(
            json.dumps(
                {
                    "pull_request": {
                        "base": {"repo": {"id": 1}},
                        "head": {"repo": {"id": 1}},
                    }
                }
            )
        )
        result = self.run_action(
            "Python",
            same_repo_pr=True,
            pylint_args="--disable=all --enable=undefined-variable",
        )
        self.assertEqual(result.returncode, 1, result.stdout)
        self.assertIn(
            "module.py:1 E0602: Undefined variable 'unknown_name'", result.stdout
        )
        self.assertFalse((self.checkout / "summary").exists())

    def test_initialization_and_supplied_database(self):
        source = self.checkout / "main.cpp"
        source.write_text('#include "generated.h"\nint main() { return GENERATED; }\n')
        (self.checkout / "init.sh").write_text(
            'test "$PWD" = "$1" && test -d "$2" || exit 2\n'
            'echo "#define GENERATED 0" > "$2/generated.h"\n'
        )
        (self.checkout / "commands.json").write_text(
            json.dumps(
                [
                    {
                        "directory": "/github/workspace",
                        "file": "main.cpp",
                        "arguments": ["clang++", "-Ibuild", "-c", "main.cpp"],
                    }
                ]
            )
        )
        result = self.run_action(
            "C++",
            compile_commands="commands.json",
            init_script="init.sh",
            use_iwyu="true",
        )
        self.assertEqual(result.returncode, 0, result.stdout)
        self.assertEqual(
            (self.checkout / "build/generated.h").read_text(), "#define GENERATED 0\n"
        )

    def test_large_fork_report_marks_truncation(self):
        (self.checkout / "module.py").write_text(
            "".join(f"print(unknown_{number})\n" for number in range(500))
        )
        head = self.commit("many findings")
        result = self.run_action(
            "Python",
            fork=(head, head),
            pylint_args="--disable=all --enable=undefined-variable",
        )
        self.assertEqual(result.returncode, 1, result.stdout)
        report = (self.checkout / "summary").read_text()
        self.assertLessEqual(len(report), 65536)
        self.assertIn(
            "Maximum character count per GitHub comment has been reached", report
        )
        self.assertIn("E0602: Undefined variable 'unknown_0'", report)
        self.assertNotIn("E0602: Undefined variable 'unknown_499'", report)

    def test_invalid_inputs_fail_before_reporting(self):
        (self.checkout / "source.cpp").write_text("int main() { return 0; }\n")
        (self.checkout / "empty.json").write_text("[]")
        for language, inputs, expected in [
            ("Rust", {}, "Unsupported language"),
            ("Python", {"python_dirs": ""}, "Set python_dirs"),
            (
                "C++",
                {"compile_commands": "empty.json"},
                "Empty or invalid compilation database",
            ),
        ]:
            with self.subTest(language=language):
                result = self.run_action(language, **inputs)
                self.assertNotEqual(result.returncode, 0, result.stdout)
                self.assertIn(expected, result.stdout)
                self.assertNotIn("##[error] Issues found!", result.stdout)

    def test_tool_error_is_distinct_from_findings(self):
        (self.checkout / "main.cpp").write_text("int main() { return 0; }\n")
        (self.checkout / "clean.py").write_text('"""Clean module."""\n')
        for language, options, expected in [
            (
                "Python",
                {"pylint_args": "--invalid-fixture-option"},
                "Pylint did not complete",
            ),
            (
                "C++",
                {"cppcheck_args": "--invalid-fixture-option"},
                "Cppcheck exited with status",
            ),
            (
                "C++",
                {"use_iwyu": "true", "iwyu_args": "-Xiwyu --invalid-fixture-option"},
                "include-what-you-use exited with status",
            ),
        ]:
            with self.subTest(language=language):
                result = self.run_action(language, **options)
                self.assertNotEqual(result.returncode, 0, result.stdout)
                self.assertIn(expected, result.stdout)
                self.assertNotIn("##[error] Issues found!", result.stdout)


if __name__ == "__main__":
    unittest.main()
