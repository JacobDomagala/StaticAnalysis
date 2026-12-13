# Static Analysis

[![Linter](https://github.com/JacobDomagala/StaticAnalysis/actions/workflows/linter.yml/badge.svg?branch=master)](https://github.com/JacobDomagala/StaticAnalysis/actions/workflows/linter.yml?query=branch%3Amaster)
[![Test Action](https://github.com/JacobDomagala/StaticAnalysis/actions/workflows/test_action.yml/badge.svg?branch=master)](https://github.com/JacobDomagala/StaticAnalysis/actions/workflows/test_action.yml?query=branch%3Amaster)
[![Unit Tests](https://github.com/JacobDomagala/StaticAnalysis/actions/workflows/unit_tests.yml/badge.svg?branch=master)](https://github.com/JacobDomagala/StaticAnalysis/actions/workflows/unit_tests.yml?query=branch%3Amaster)

Check C++ and Python projects on pushes and pull requests. This GitHub Action reports the file, line and diagnostic for each finding. **Reported findings fail the check.**

| Language | Analyzers | Get started |
| --- | --- | --- |
| C++ | [Cppcheck](https://github.com/cppcheck-opensource/cppcheck), [clang-tidy](https://clang.llvm.org/extra/clang-tidy/) and optional [Include What You Use](https://include-what-you-use.org/) | [Workflow](#c) · [Build options](#c-setup) |
| Python | [Pylint](https://pylint.readthedocs.io/) | [Workflow](#python) · [Directory selection](#python-setup) |

[Reports](#reports) · [PR comments](#pull-request-comments) · [Inputs](#inputs) · [Troubleshooting](#troubleshooting)

## Quick start

Choose a workflow and save it under `.github/workflows/`. Both examples use read-only permissions and run on pull requests and pushes to `main` or `master`. Adjust `branches` to match your repository.

### C++

Save as `.github/workflows/cpp-analysis.yml`. This example expects a `CMakeLists.txt` at the repository root. For standalone files, add `use_cmake: false` under `with` on the analysis step.

```yaml
name: C++ analysis
on:
  push:
    branches: [main, master]
  pull_request:

permissions:
  contents: read

jobs:
  analyze:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v7
        with:
          persist-credentials: false
      - uses: JacobDomagala/StaticAnalysis@master
        with:
          language: C++
          github_token: ''
```

### Python

Save as `.github/workflows/python-analysis.yml`. Set the required `python_dirs` input to `.` for the whole checkout or list directories such as `src tests`.

```yaml
name: Python analysis
on:
  push:
    branches: [main, master]
  pull_request:

permissions:
  contents: read

jobs:
  analyze:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v7
        with:
          persist-credentials: false
      - uses: JacobDomagala/StaticAnalysis@master
        with:
          language: Python
          python_dirs: .
          github_token: ''
```

**Mixed projects** can use both workflows so each check runs independently. If you enable [PR comments](#pull-request-comments), give each analysis a distinct `comment_title`, such as `C++ analysis` and `Python analysis`.

## Reports

| Run | Where to look |
| --- | --- |
| Push or other run without a PR number | Open the analysis step in the job log. |
| Same-repository PR using the quick start | Open the job log. The examples explicitly pass an empty token. |
| Same-repository PR with a writable token | Look for a PR comment. The action updates the bot comment matching `comment_title` on later runs. |
| Fork PR | Open the workflow run's job summary. The action also prints the report in the log. |

Set `force_console_print: true` to send findings to the log on every run. This also lets you see the full list when a long report reaches the PR comment size limit.

For example, this [C++ log](.github/testrepo_console_fixtures/test-static-analysis__sa-cmake-output.txt) shows where a pointer was dereferenced and where it was assigned.

```text
/github/workspace/source.cpp:36: error: Null pointer dereference: ptr [nullPointer]
/github/workspace/source.cpp:35: note: Assignment 'ptr=nullptr', assigned value is 0
```

See also the example [Python PR comment](.github/testrepo_comment_fixtures/test-static-analysis-python__python.md) and [fork summary](.github/testrepo_comment_fixtures/test-branch-fork__sa-cmake-output.md).

### Report only changed lines

To check new or edited lines on PRs and still run a full scan on pushes, replace the C++ quick start's `steps` with the following. For Python, keep `language: Python` and `python_dirs` on the analysis step.

```yaml
steps:
  - uses: actions/checkout@v7
    with:
      fetch-depth: 0
      persist-credentials: false
      ref: ${{ github.event.pull_request.head.sha || github.sha }}
  - uses: JacobDomagala/StaticAnalysis@master
    with:
      language: C++
      github_token: ''
      report_pr_changes_only: ${{ github.event_name == 'pull_request' }}
```

[Full checkout history](https://github.com/actions/checkout#fetch-all-history-for-all-tags-and-branches) lets the action find the common ancestor. Checking out the PR head keeps line numbers aligned with the diff. The filter applies to both logs and PR reports. It can hide problems caused by a change if the diagnostic points to an unchanged line.

## Pull request comments

<details>
<summary><strong>Post findings directly on same-repository PRs</strong></summary>

Replace the `jobs` section of the C++ quick start with the following. Pushes and fork PRs keep read-only access. Only the job for trusted same-repository PRs receives `pull-requests: write` and uses the default GitHub token.

```yaml
jobs:
  analyze:
    if: github.event_name == 'push' || github.event.pull_request.head.repo.id != github.event.repository.id
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v7
        with:
          persist-credentials: false
      - uses: JacobDomagala/StaticAnalysis@master
        with:
          language: C++
          github_token: ''

  comment:
    if: github.event_name == 'pull_request' && github.event.pull_request.head.repo.id == github.event.repository.id
    runs-on: ubuntu-latest
    permissions:
      contents: read
      pull-requests: write
    steps:
      - uses: actions/checkout@v7
        with:
          persist-credentials: false
      - uses: JacobDomagala/StaticAnalysis@master
        with:
          language: C++
          comment_title: C++ analysis
```

For Python, set `language: Python` and `python_dirs` in both jobs and change the comment title.

</details>

<details>
<summary><strong>Post a link to the job summary on fork PRs</strong></summary>

Keep fork analysis on `pull_request` with `contents: read`, `persist-credentials: false` and an empty `github_token`. The action rejects a nonempty token on fork PRs and rejects [`pull_request_target`](https://docs.github.com/en/actions/reference/security/securely-using-pull_request_target) before running project code.

To post a link to the report, save this **separate workflow** as `.github/workflows/publish-analysis.yml` on your default branch. The entries in `workflows` must match the analysis workflows' `name` values. Keep only the names you use.

```yaml
name: Publish fork analysis
on:
  workflow_run:
    workflows: ["C++ analysis", "Python analysis"]
    types: [completed]

jobs:
  publish:
    permissions:
      pull-requests: write
    uses: JacobDomagala/StaticAnalysis/.github/workflows/publish-fork-result.yml@master
```

The [publisher](.github/workflows/publish-fork-result.yml) uses GitHub metadata to find one open fork PR at the analyzed commit. It posts or updates a comment with the run status and a link. It skips stale or ambiguous matches and never checks out PR code or downloads artifacts.

</details>

## C++ setup

### Choose how to supply compiler flags

A compilation database (`compile_commands.json`) records each source file's include paths, macros and compiler flags. The action checks these options in order.

| Your project | What to set on the analysis step |
| --- | --- |
| Already generates a compilation database | Set `compile_commands: build/compile_commands.json`. This takes precedence over CMake. |
| Uses a root `CMakeLists.txt` | Keep the defaults. The action configures CMake in `build/` with `CMAKE_EXPORT_COMPILE_COMMANDS=ON`. |
| Has standalone files and no database | Set `use_cmake: false`. The action uses basic Clang commands for clang-tidy and IWYU and passes files directly to Cppcheck. |

Database paths must resolve inside the container, where the checkout lives at `/github/workspace`. If you generated the database elsewhere, add these inputs to the analysis step's `with` block to replace common source and build prefixes.

```yaml
compile_commands: build/compile_commands.json
compile_commands_replace_prefix: true
```

This rewrites the supplied file **in place**. It updates `file`, `directory` and `command` strings. If your database uses `arguments` arrays, adjust paths in those arrays yourself. Only matching entries are analyzed. A header-only selection with no matching entry uses the standalone fallback.

### Configure the analyzers

clang-tidy uses the nearest `.clang-tidy` file. The image provides `clang-analyzer-*` as a fallback. Setting `cppcheck_args` replaces the default flags listed in [C++ inputs](#c-inputs).

### Enable Include What You Use (IWYU)

IWYU uses the same compilation database as clang-tidy. It suggests includes and forward declarations to add or remove, leaving your files unchanged. Add `use_iwyu: true` to the analysis step's `with` block. The optional second line asks IWYU to prefer includes over forward declarations.

```yaml
use_iwyu: true
iwyu_args: -Xiwyu --no_fwd_decls
```

In changed-lines mode, IWYU reports removals on their original lines. Its driver assigns additions to line 1, so a PR that leaves line 1 unchanged can hide missing includes. Run a full scan to see all suggestions.

### Install dependencies and generate headers

The analyzers run inside a Docker container. To install Boost headers and prepare a configuration file there, add these inputs under `with`.

```yaml
apt_pckgs: libboost-dev
init_script: ci/prepare-analysis.sh
cmake_args: -DCMAKE_BUILD_TYPE=Debug
```

The action installs packages, creates `build/`, then sources `ci/prepare-analysis.sh` from the repository root before running CMake. The script receives the checkout directory as `$1` and the build directory as `$2`. For example, if you keep a default header in `ci/config.h`, the script can copy it into the build directory.

```bash
cp "$1/ci/config.h" "$2/config.h"
```

## Python setup

The action searches `python_dirs` recursively for `.py` files. Use `exclude_dir` to skip generated code or virtual environments. For a repository with a `.pylintrc` file, the analysis step could look like this.

```yaml
- uses: JacobDomagala/StaticAnalysis@master
  with:
    language: Python
    github_token: ''
    python_dirs: src tests
    exclude_dir: src/generated
    pylint_args: --rcfile=.pylintrc
```

## Inputs

Set these [action inputs](action.yml) under `with`. A dash in the default column means the input is unset.

Use checkout-relative paths for directories. Separate them with spaces and quote names that contain spaces, for example `exclude_dir: 'vendor "generated files"'`. The action always skips the root `build/` directory when selecting source files.

### Shared inputs

| Input | Default | Purpose |
| --- | --- | --- |
| `language` | `C++` | Select `C++` or `Python`, case-insensitively. |
| `exclude_dir` | — | Skip directories during file selection. |
| `report_pr_changes_only` | `false` | Limit findings to lines added or edited in a PR. |
| `force_console_print` | `false` | Send results to the job log instead of a PR comment or summary. |
| `comment_title` | `Static analysis result` | Identify the bot comment to create or update. |
| `github_token` | `github.token` on trusted runs, empty for fork PRs | Authenticate PR comments. Set to `''` for read-only analysis. |
| `apt_pckgs` | — | Install space-separated Ubuntu packages before setup. |
| `init_script` | — | Source a Bash script before analysis. |
| `verbose` | `false` | Log file counts and diagnostic details for debugging. |

### C++ inputs

| Input | Default | Purpose |
| --- | --- | --- |
| `use_cmake` | `true` | Generate a compilation database unless you supply one. |
| `cmake_args` | — | Pass additional arguments to CMake. |
| `compile_commands` | — | Path to an existing compilation database. |
| `compile_commands_replace_prefix` | `false` | Rewrite common path prefixes in the supplied database. |
| `cppcheck_args` | `--enable=all --suppress=missingIncludeSystem --inline-suppr --inconclusive` | Set Cppcheck flags. |
| `clang_tidy_args` | — | Pass options to `run-clang-tidy`, such as `-extra-arg=-std=c++20`. |
| `use_iwyu` | `false` | Run Include What You Use alongside the other C++ analyzers. |
| `iwyu_args` | — | Pass compiler flags and IWYU options. Prefix each IWYU option with `-Xiwyu`. |

### Python inputs

| Input | Default | Purpose |
| --- | --- | --- |
| `python_dirs` | — | **Required for Python.** Directories to scan, such as `src tests` or `.`. |
| `pylint_args` | — | Pass options to Pylint, such as `--rcfile=.pylintrc`. |

### Pull request metadata

GitHub supplies these values automatically for standard PR workflows. Most projects can leave them unchanged.

| Input | Default | Purpose |
| --- | --- | --- |
| `pr_num` | `github.event.pull_request.number` | PR number for the report. |
| `repo` | `github.repository` | Repository that receives the comment. |
| `pr_repo` | `github.event.pull_request.head.repo.full_name` | Source repository for fork links. |
| `pr_head` | `github.event.pull_request.head.ref` | Head branch metadata. The action uses commit SHAs for PR diffs. |

## Troubleshooting

| Symptom | What to check |
| --- | --- |
| The step fails without a findings report | Open the job log and look for the first setup or analyzer error. Missing dependencies and invalid flags can stop analysis before reporting. |
| The check passes but scans no files | Set `verbose: true`. Check `python_dirs` and `exclude_dir`. C++ selection covers `.c`, `.cc`, `.cpp`, `.cxx`, `.h`, `.hpp` and `.hcc`. Python selection covers `.py`. |
| CMake cannot find `CMakeLists.txt` | Supply `compile_commands` or set `use_cmake: false` for standalone files. |
| `No selected source file matches an entry` | Compare the database's `directory` and `file` fields with the paths under `/github/workspace`. |
| clang-tidy or IWYU cannot find a header | Check include paths in the database, install missing development packages with `apt_pckgs`, or generate headers in `init_script`. |
| No PR comment appears | Check the [report destination](#reports), token permissions, and `force_console_print`. Fork reports go to the job summary by default. |
| A PR misses an expected diagnostic | Try a full scan with `report_pr_changes_only: false`. The filter skips findings on unchanged lines. |
