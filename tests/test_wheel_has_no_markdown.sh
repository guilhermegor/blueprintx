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

scaffold_lib() {
    mkdir -p "$WORK_DIR/stub"
    printf '#!/bin/sh\nexit 1\n' >"$WORK_DIR/stub/poetry"
    chmod +x "$WORK_DIR/stub/poetry"
    {
        printf 'n\ny\ny\n'
        printf '\n%.0s' {1..60}
    } | PATH="$WORK_DIR/stub:$PATH" BLUEPRINTX_STDIN_ANSWERS=1 GITHUB_USERNAME=ci-bot \
        LINKEDIN_URL=https://www.linkedin.com/in/ci-bot \
        GIT_AUTHOR_NAME=ci GIT_AUTHOR_EMAIL=ci@example.com \
        GIT_COMMITTER_NAME=ci GIT_COMMITTER_EMAIL=ci@example.com \
        bash "$REPO_ROOT/bin/scaffold/python_lib_minimal.sh" "$WORK_DIR" probe probe 0.0.1
}

no_markdown_in_package() {
    python3 - "$WORK_DIR"/dist/*.whl <<'PY'
import sys
import zipfile

list_names = zipfile.ZipFile(sys.argv[1]).namelist()
if "probe/__init__.py" not in list_names:
    sys.exit("probe/__init__.py is missing from the wheel")
list_markdown = [
    str_name
    for str_name in list_names
    if str_name.lower().endswith(".md") and ".dist-info/" not in str_name
]
if list_markdown:
    sys.exit("Markdown inside the package: " + ", ".join(list_markdown))
PY
}

main() {
    check "scaffold succeeds" scaffold_lib
    check "the project holds guidance files to leave out" \
        test -f "$WORK_DIR/probe/src/probe/_internal/utils/AGENTS.md"
    check "wheel builds" python3 -m pip wheel --no-deps --no-cache-dir \
        --wheel-dir "$WORK_DIR/dist" "$WORK_DIR/probe"
    check "wheel has no Markdown file in the package" no_markdown_in_package
    [ "$int_failures" -eq 0 ] || { print_status "error" "$int_failures check(s) failed"; exit 1; }
    print_status "success" "all wheel content checks passed"
}

main
