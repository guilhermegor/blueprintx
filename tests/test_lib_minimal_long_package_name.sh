#!/usr/bin/env bash
set -uo pipefail

while IFS= read -r str_var; do unset "$str_var"; done < <(compgen -e | grep '^GIT_' || true)

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
# shellcheck source=bin/lib/common.sh
source "$REPO_ROOT/bin/lib/common.sh"

WORK_DIR="$(mktemp -d)"
trap 'rm -rf "$WORK_DIR"' EXIT
int_failures=0

check() {
    local str_name="$1" str_out
    shift
    if str_out="$("$@" 2>&1)"; then
        print_status "success" "$str_name"
    else
        print_status "error" "$str_name"
        printf '%s\n' "$str_out"
        int_failures=$((int_failures + 1))
    fi
}

stub_poetry() {
    mkdir -p "$WORK_DIR/stub"
    printf '#!/bin/sh\nexit 1\n' >"$WORK_DIR/stub/poetry"
    chmod +x "$WORK_DIR/stub/poetry"
}

# Answers: zero_dependency=n, logs=y, otel=y (every rewritten module), defaults after.
scaffold_lib() {
    {
        printf 'n\ny\ny\n'
        printf '\n%.0s' {1..60}
    } | PATH="$WORK_DIR/stub:$PATH" BLUEPRINTX_STDIN_ANSWERS=1 GITHUB_USERNAME=ci-bot \
        LINKEDIN_URL=https://www.linkedin.com/in/ci-bot \
        GIT_AUTHOR_NAME=ci GIT_AUTHOR_EMAIL=ci@example.com \
        GIT_COMMITTER_NAME=ci GIT_COMMITTER_EMAIL=ci@example.com \
        bash "$REPO_ROOT/bin/scaffold/python_lib_minimal.sh" "$WORK_DIR" "$1" probe 0.0.1
}

test_package_is_ruff_clean() {
    local str_name="$1" path_project="$WORK_DIR/$1"
    check "$str_name: scaffold succeeds" scaffold_lib "$str_name"
    check "$str_name: wrapped imports were package-qualified" grep -qF \
        "from $str_name._internal.utils.retry.backoff import (" \
        "$path_project/src/$str_name/_internal/utils/retry/__init__.py"
    check "$str_name: ruff check src/" \
        env -C "$path_project" ruff check --no-cache --output-format=concise src
    check "$str_name: ruff format --check src/" \
        env -C "$path_project" ruff format --no-cache --check src
}

main() {
    command -v ruff >/dev/null 2>&1 || {
        print_status "error" "ruff not found (pipx install ruff==0.17.5)"
        exit 1
    }
    stub_poetry
    test_package_is_ruff_clean opendata_debenturescombr
    test_package_is_ruff_clean ab
    [ "$int_failures" -eq 0 ] || { print_status "error" "$int_failures check(s) failed"; exit 1; }
    print_status "success" "all long-package-name checks passed"
}

main "$@"
