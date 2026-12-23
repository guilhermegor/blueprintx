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

scaffold_lib() {
    {
        printf '%s\ny\ny\n' "${2:-n}"
        printf '\n%.0s' {1..60}
    } | PATH="$WORK_DIR/stub:$PATH" BLUEPRINTX_STDIN_ANSWERS=1 GITHUB_USERNAME=ci-bot \
        LINKEDIN_URL=https://www.linkedin.com/in/ci-bot \
        GIT_AUTHOR_NAME=ci GIT_AUTHOR_EMAIL=ci@example.com \
        GIT_COMMITTER_NAME=ci GIT_COMMITTER_EMAIL=ci@example.com \
        bash "$REPO_ROOT/bin/scaffold/python_lib_minimal.sh" "$WORK_DIR/${2:-n}" "$1" probe 0.0.1
}

test_package_is_ruff_clean() {
    local str_name="$1" path_project="$WORK_DIR/n/$1"
    check "$str_name: scaffold succeeds" scaffold_lib "$str_name"
    check "$str_name: wrapped imports were package-qualified" grep -qF \
        "from $str_name._internal.utils.retry.backoff import (" \
        "$path_project/src/$str_name/_internal/utils/retry/__init__.py"
    check_tree_is_ruff_clean "$str_name" "$path_project"
}

check_tree_is_ruff_clean() {
    check "$1: ruff check" env -C "$2" ruff check --no-cache --output-format=concise .
    check "$1: ruff format --check" env -C "$2" ruff format --no-cache --check .
}

test_zero_dependency_is_ruff_clean() {
    check "zero-dependency $1: scaffold succeeds" scaffold_lib "$1" y
    check "zero-dependency $1: the stdlib-only variant was built" grep -qF \
        "from $1._internal.utils.typing.type_checker_meta import (" \
        "$WORK_DIR/y/$1/src/$1/_internal/utils/typing/__init__.py"
    check_tree_is_ruff_clean "zero-dependency $1" "$WORK_DIR/y/$1"
}

blueprintx_dry_run() {
    bash "$REPO_ROOT/bin/blueprintx.sh" new --dry-run "$@"
}

spec_dry_run() {
    printf 'project_name=%s\nlanguage=python\nskeleton=%s\ndocs_locale=en\n' "$1" "$2" \
        >"$WORK_DIR/answers.spec"
    blueprintx_dry_run --spec "$WORK_DIR/answers.spec"
}

prompt_dry_run() {
    printf '%s\n\n1\n4\n\n\n' "$1" | blueprintx_dry_run
}

refused() {
    local str_out
    ! str_out="$("$@" 2>&1)" && grep -qF "supports at most 40" <<<"$str_out" && return 0
    printf '%s\n' "$str_out"
    return 1
}

test_name_length_limit() {
    local str_max="$1" str_over="${1}x"
    check "direct scaffold refuses 41 characters" refused scaffold_lib "$str_over"
    check "--spec accepts 40 characters" spec_dry_run "$str_max" lib-minimal
    check "--spec refuses 41 characters" refused spec_dry_run "$str_over" lib-minimal
    check "--spec leaves other skeletons alone" spec_dry_run "$str_over" ddd-service-native-db
    check "prompt accepts 40 characters" prompt_dry_run "$str_max"
    check "prompt refuses 41 characters" refused prompt_dry_run "$str_over"
}

main() {
    command -v ruff >/dev/null 2>&1 || {
        print_status "error" "ruff not found (pipx install ruff==0.17.5)"
        exit 1
    }
    stub_poetry
    local str_max=a_package_name_of_exactly_forty_charactr
    [ "${#str_max}" -eq 40 ] || exit_error "fixture name is ${#str_max} characters, not 40"
    test_package_is_ruff_clean "$str_max"
    test_package_is_ruff_clean opendata_debenturescombr
    test_package_is_ruff_clean ab
    test_zero_dependency_is_ruff_clean "$str_max"
    test_name_length_limit "$str_max"
    [ "$int_failures" -eq 0 ] || { print_status "error" "$int_failures check(s) failed"; exit 1; }
    print_status "success" "all long-package-name checks passed"
}

main "$@"
