#!/bin/bash
set -e

# A target event has the base repository's security context. Reject it before
# installing packages, sourcing initialization scripts, or touching the checkout.
if [[ "$GITHUB_EVENT_NAME" == pull_request_target ]]; then
    echo "Use a read-only pull_request workflow for analysis and a separate workflow_run publisher." >&2
    exit 1
fi

export TERM=xterm-color
if [[ "$RUNNER_DEBUG" == 1 ]]; then
    export INPUT_VERBOSE=true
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

cd "$GITHUB_WORKSPACE"
if [[ -n "$INPUT_APT_PCKGS" ]]; then
    read -r -a packages <<< "${INPUT_APT_PCKGS//$'\n'/ }"
    apt-get update
    apt-get install -y -- "${packages[@]}"
fi

mkdir -p build
chown "$(stat -c %u "$GITHUB_WORKSPACE")":"$(stat -c %g "$GITHUB_WORKSPACE")" build
if [[ -n "$INPUT_INIT_SCRIPT" ]]; then
    # shellcheck source=/dev/null
    source "$GITHUB_WORKSPACE/$INPUT_INIT_SCRIPT" "$GITHUB_WORKSPACE" "$GITHUB_WORKSPACE/build"
fi

cd /
exec python3 -m src.run_analysis
