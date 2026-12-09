#!/bin/bash
# shellcheck disable=SC1091

set -e

# A target event has the base repository's security context. Reject it before
# installing packages, sourcing initialization scripts, or touching the checkout.
if [[ "$GITHUB_EVENT_NAME" == pull_request_target ]]; then
    echo "Use a read-only pull_request workflow for analysis and a separate workflow_run publisher." >&2
    exit 1
fi

export TERM=xterm-color

debug_print() {
    if [ "$INPUT_VERBOSE" = "true" ]; then
        echo -e "\u001b[32m $1 \u001b[0m"
    fi
}

if [ "$RUNNER_DEBUG" = "1" ]; then
    export INPUT_VERBOSE="true"
    debug_print "Runner is running in debug mode - enabling verbose output"
fi

unset SA_FORK_HEAD_SHA
if [[ "$GITHUB_EVENT_NAME" == pull_request ]]; then
    # Use runner event metadata before executing any code from the checkout.
    SA_FORK_HEAD_SHA=$(python3 -I - "$GITHUB_EVENT_PATH" <<'PYTHON'
import json
import sys

with open(sys.argv[1], encoding="utf-8") as event:
    pr = json.load(event)["pull_request"]
    if pr["head"]["repo"]["id"] != pr["base"]["repo"]["id"]:
        print(pr["head"]["sha"])
PYTHON
    )
    if [[ -n "$SA_FORK_HEAD_SHA" ]]; then
        if [[ -n "$INPUT_GITHUB_TOKEN" ]]; then
            echo "Fork analysis requires an empty github_token input." >&2
            exit 1
        fi
        export SA_FORK_HEAD_SHA
    fi
fi

print_to_console=${INPUT_FORCE_CONSOLE_PRINT}
check_cpp=$( [ "${INPUT_LANGUAGE,,}" = "c++" ] && echo "true" || echo "false" )
check_python=$( [ "${INPUT_LANGUAGE,,}" = "python" ] && echo "true" || echo "false" )

# Some debug info
debug_print "Print to console = $print_to_console"

if [ "$print_to_console" = true ]; then
    echo "The 'force_console_print' option is enabled. Printing output to console."
elif [ -z "$INPUT_PR_NUM" ]; then
    echo "Pull request number input (pr_num) is not present. Printing output to console."
    print_to_console=true
else
    debug_print "Pull request number: ${INPUT_PR_NUM}"
fi

if [ -n "$INPUT_APT_PCKGS" ]; then
    apt-get update && eval apt-get install -y "$INPUT_APT_PCKGS"
fi

debug_print "Repo = ${INPUT_PR_REPO}  PR_HEAD = ${INPUT_PR_HEAD} event name = ${GITHUB_EVENT_NAME}"

use_extra_directory=false
original_root_dir="$GITHUB_WORKSPACE"

if [[ -n "$SA_FORK_HEAD_SHA" ]]; then
    GITHUB_SHA=$(git -c "safe.directory=$GITHUB_WORKSPACE" -C "$GITHUB_WORKSPACE" rev-parse HEAD)
    export GITHUB_SHA
    if [[ "$SA_FORK_HEAD_SHA" == "$GITHUB_SHA" ]]; then
        use_extra_directory=true
    fi
    if [[ -z "$GITHUB_STEP_SUMMARY" ]]; then
        print_to_console=true
    fi
elif [[ -z "$INPUT_GITHUB_TOKEN" ]]; then
    print_to_console=true
fi

preselected_files=""
common_ancestor=""
if [ "$INPUT_REPORT_PR_CHANGES_ONLY" = true ]; then
    echo "The 'report_pr_changes_only' option is enabled. Running SA only on modified files."
    git config --global --add safe.directory /github/workspace
    git fetch origin
    common_ancestor=$(git merge-base origin/"$GITHUB_BASE_REF" "origin/$GITHUB_HEAD_REF")
    debug_print "Common ancestor: $common_ancestor"
    if [ "$check_cpp" = "true" ]; then
        preselected_files="$(git diff --name-only "$common_ancestor" "origin/$GITHUB_HEAD_REF" | grep -E '\.(c|cc|cpp|cxx|h|hpp|hcc)$')" || true
        output_string="No (C/C++) files changed in the PR! Only files ending with .c, .cc, .cpp, .cxx, .h, .hpp, or .hcc are considered."
    fi

    if [ "$check_python" = "true" ]; then
        preselected_files="$(git diff --name-only "$common_ancestor" "origin/$GITHUB_HEAD_REF" | grep -E '\.(py)$')" || true
        output_string="No Python files changed in the PR! Only files ending with .py are considered."
    fi

    if [ -z "$preselected_files" ]; then
        debug_print "$output_string"
    else
        debug_print "Preselected files: \n$preselected_files"
    fi
fi

debug_print "GITHUB_WORKSPACE = ${GITHUB_WORKSPACE} INPUT_EXCLUDE_DIR = ${INPUT_EXCLUDE_DIR} use_extra_directory = ${use_extra_directory}"

mkdir -p build
chown -R "$(stat -c %u "$GITHUB_WORKSPACE")":"$(stat -c %g "$GITHUB_WORKSPACE")" build

if [ -n "$INPUT_INIT_SCRIPT" ]; then
    # Use $original_root_dir here, just in case we're running in pull_request_target
    chmod +x "$original_root_dir/$INPUT_INIT_SCRIPT"
    # shellcheck source=/dev/null
    source "$original_root_dir/$INPUT_INIT_SCRIPT" "$GITHUB_WORKSPACE" "$GITHUB_WORKSPACE/build"
fi

if [ "${INPUT_LANGUAGE,,}" = "c++" ]; then
    debug_print "Running checks on c++ code"
    source "/src/entrypoint_cpp.sh"
else # assume python
    debug_print "Running checks on Python code"
    source "/src/entrypoint_python.sh"
fi
