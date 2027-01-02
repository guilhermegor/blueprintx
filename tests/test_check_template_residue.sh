#!/bin/bash

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
# shellcheck source=bin/lib/common.sh
source "$REPO_ROOT/bin/lib/common.sh"

GATE="$REPO_ROOT/templates/python-common/bin/check_template_residue.py"
PLACEHOLDER="$REPO_ROOT/templates/lib-minimal/main.py"
int_failures=0
TMP_ROOT="$(mktemp -d)"
trap 'rm -rf "$TMP_ROOT"' EXIT

make_project() {
    local str_root
    str_root="$(mktemp -d -p "$TMP_ROOT")"
    mkdir -p "$str_root/src/pkg/_internal/utils"
    printf '[tool.poetry.dependencies]\npython = ">=3.11"\nnumpy = ">=1"\npython-dateutil = "^2"\n' \
        > "$str_root/pyproject.toml"
    printf 'from .main import main\n' > "$str_root/src/pkg/__init__.py"
    printf 'from ._internal.utils.used import used\n\n\ndef main() -> None:\n    used()\n' \
        > "$str_root/src/pkg/main.py"
    : > "$str_root/src/pkg/_internal/__init__.py"
    : > "$str_root/src/pkg/_internal/utils/__init__.py"
    printf 'import dateutil\n\n\ndef used() -> None:\n    return None\n' \
        > "$str_root/src/pkg/_internal/utils/used.py"
    printf '%s' "$str_root"
}

use_placeholder() {
    mkdir -p "$1/src/pkg/_internal/utils/typing"
    printf 'def type_checker(fn):\n    return fn\n' > "$1/src/pkg/_internal/utils/typing/__init__.py"
    cp "$PLACEHOLDER" "$1/src/pkg/main.py"
}

add_unused_util() {
    printf 'import numpy\nimport dateutil\nimport json\n' > "$1/src/pkg/_internal/utils/unused.py"
}

expect() {
    local str_desc="$1" str_want="$2" str_root="$3" str_needle="$4"
    shift 4
    local str_got="pass" str_out
    str_out="$(python3 "$GATE" --root "$str_root" "$@" 2>&1)" || str_got="fail"
    if [ "$str_got" != "$str_want" ]; then
        print_status "error" "$str_desc -> $str_got (expected $str_want): $str_out"
        int_failures=$((int_failures + 1))
    elif [ -n "$str_needle" ] && ! printf '%s' "$str_out" | grep -qF -- "$str_needle"; then
        print_status "error" "$str_desc -> never said '$str_needle': $str_out"
        int_failures=$((int_failures + 1))
    fi
}

expect_absent() {
    local str_desc="$1" str_root="$2" str_needle="$3" str_out
    str_out="$(python3 "$GATE" --root "$str_root" 2>&1)" || true
    if printf '%s' "$str_out" | grep -qF -- "$str_needle"; then
        print_status "error" "$str_desc -> reported '$str_needle': $str_out"
        int_failures=$((int_failures + 1))
    fi
}

test_clean_project_passes_strict() {
    local str_root
    str_root="$(make_project)"
    expect "every util reachable" pass "$str_root" "0 unreachable" --strict
    rm -rf "$str_root"
}

test_template_placeholder_fails() {
    local str_root
    str_root="$(make_project)"
    use_placeholder "$str_root"
    expect "template placeholder main.py" fail "$str_root" "placeholder"
    rm -rf "$str_root"
}

test_reformatted_placeholder_fails() {
    local str_root
    str_root="$(make_project)"
    use_placeholder "$str_root"
    sed "s/\"Hello from lib-minimal!\"/\"Hello from \" 'lib-minimal!'/" "$PLACEHOLDER" \
        > "$str_root/src/pkg/main.py"
    if grep -qF 'Hello from lib-minimal!' "$str_root/src/pkg/main.py"; then
        print_status "error" "reformat fixture still holds the contiguous literal"
        int_failures=$((int_failures + 1))
    fi
    expect "split, requoted placeholder main.py" fail "$str_root" "placeholder"
    rm -rf "$str_root"
}

test_placeholder_does_not_root_the_walk() {
    local str_root
    str_root="$(make_project)"
    use_placeholder "$str_root"
    expect "placeholder's own import" fail "$str_root" "pkg._internal.utils.typing"
    rm -rf "$str_root"
}

test_unreachable_util_is_reported_not_failed() {
    local str_root
    str_root="$(make_project)"
    add_unused_util "$str_root"
    expect "unreachable util, report-only" pass "$str_root" "pkg._internal.utils.unused"
    expect "dep only the unreachable util uses" pass "$str_root" "import: numpy"
    expect_absent "dep a reachable module also uses" "$str_root" "dateutil"
    expect_absent "stdlib import" "$str_root" "json"
    rm -rf "$str_root"
}

test_unreachable_util_fails_strict() {
    local str_root
    str_root="$(make_project)"
    add_unused_util "$str_root"
    expect "unreachable util, --strict" fail "$str_root" "pkg._internal.utils.unused" --strict
    rm -rf "$str_root"
}

test_allowlisted_util_passes_strict() {
    local str_root
    str_root="$(make_project)"
    add_unused_util "$str_root"
    printf 'pkg._internal.utils.unused | loaded by importlib\n' > "$str_root/.unreachable-modules.txt"
    expect "allowlisted util, --strict" pass "$str_root" "0 unreachable" --strict
    rm -rf "$str_root"
}

test_allowlisted_util_imports_count_as_live() {
    local str_root
    str_root="$(make_project)"
    add_unused_util "$str_root"
    printf 'pkg._internal.utils.unused | loaded by importlib\n' > "$str_root/.unreachable-modules.txt"
    printf 'import dateutil\n' > "$str_root/src/pkg/_internal/utils/other.py"
    expect "non-allowlisted residue still reported" pass "$str_root" "pkg._internal.utils.other"
    expect_absent "allowlisted util's own import" "$str_root" "numpy"
    rm -rf "$str_root"
}

test_allowlist_only_failure_prints_summary() {
    local str_root
    str_root="$(make_project)"
    printf 'pkg._internal.utils.gone | loaded by importlib\n' > "$str_root/.unreachable-modules.txt"
    expect "allowlist-only failure, --strict" fail "$str_root" "❌ 1 allowlist problem(s)" --strict
    rm -rf "$str_root"
}

test_dep_shared_with_dead_module_is_reported() {
    local str_root
    str_root="$(make_project)"
    add_unused_util "$str_root"
    printf 'import numpy\n' > "$str_root/src/pkg/_internal/dead_config.py"
    expect "dep shared only with another dead module" pass "$str_root" "import: numpy"
    rm -rf "$str_root"
}

test_allowlist_entry_without_reason_fails_strict() {
    local str_root
    str_root="$(make_project)"
    add_unused_util "$str_root"
    printf 'pkg._internal.utils.unused\n' > "$str_root/.unreachable-modules.txt"
    expect "reasonless allowlist entry, report-only" pass "$str_root" "has no reason"
    expect "reasonless allowlist entry, --strict" fail "$str_root" "has no reason" --strict
    rm -rf "$str_root"
}

test_stale_allowlist_entry_fails_strict() {
    local str_root
    str_root="$(make_project)"
    printf 'pkg._internal.utils.gone | loaded by importlib\n' > "$str_root/.unreachable-modules.txt"
    expect "stale allowlist entry, --strict" fail "$str_root" "matches no unreachable module" --strict
    rm -rf "$str_root"
}

test_empty_src_fails() {
    local str_root
    str_root="$(mktemp -d -p "$TMP_ROOT")"
    expect "no module under src" fail "$str_root" "no module"
    rm -rf "$str_root"
}

make_agents() {
    printf '# A\n\n```\n    main.py                # library core / entry point — rename\n```\n\n- Do not dump everything into `main.py`.\n\n## Placeholder files (remove before 1.0.0)\n\nDelete `main.py`.\n' \
        > "$1/AGENTS.md"
}

test_legitimate_placeholder_heading_passes() {
    local str_root
    str_root="$(make_project)"
    drop_main "$str_root"
    printf '# A\n\n## Placeholder files\n\nThe `.gitkeep` files keep domain.py folders.\n\n## Layout\n\n`main.py` is gone.\n' \
        > "$str_root/AGENTS.md"
    expect "heading over other files" pass "$str_root" "0 unreachable" --strict
    rm -rf "$str_root"
}

test_placeholder_heading_naming_main_fails() {
    local str_root
    str_root="$(make_project)"
    drop_main "$str_root"
    printf '# A\n\n## Placeholder files: delete main.py\n' > "$str_root/AGENTS.md"
    expect "main.py in the heading" fail "$str_root" "AGENTS.md:3" --strict
    rm -rf "$str_root"
}

test_fenced_comment_does_not_end_the_placeholder_section() {
    local str_root
    str_root="$(make_project)"
    drop_main "$str_root"
    printf '# A\n\n## Placeholder files\n\n~~~bash\n# remove the example\nrm main.py\n~~~\n' \
        > "$str_root/AGENTS.md"
    expect "comment inside a fence" fail "$str_root" "AGENTS.md:3" --strict
    rm -rf "$str_root"
}

test_inline_backticks_open_no_fence() {
    local str_root
    str_root="$(make_project)"
    drop_main "$str_root"
    printf '# A\n\n## Placeholder files\n\n```x```\n\n    ~~~\n\n## Layout\n\n`main.py` is gone.\n' \
        > "$str_root/AGENTS.md"
    expect "inline backticks and indented code" pass "$str_root" "0 unreachable" --strict
    rm -rf "$str_root"
}

drop_main() {
    rm "$1/src/pkg/main.py"
    printf 'from ._internal.utils.used import used\n' > "$1/src/pkg/__init__.py"
}

test_stale_agents_md_fails_strict_after_main_removed() {
    local str_root
    str_root="$(make_project)"
    drop_main "$str_root"
    make_agents "$str_root"
    expect "layout line named" fail "$str_root" "AGENTS.md:4" --strict
    expect "bullet named" fail "$str_root" "AGENTS.md:7" --strict
    expect "placeholder heading named" fail "$str_root" "AGENTS.md:9" --strict
    rm -rf "$str_root"
}

test_agents_md_with_real_main_passes() {
    local str_root
    str_root="$(make_project)"
    make_agents "$str_root"
    expect "main.py present, AGENTS.md untouched" pass "$str_root" "0 unreachable" --strict
    rm -rf "$str_root"
}

test_unrelated_main_mention_passes() {
    local str_root
    str_root="$(make_project)"
    drop_main "$str_root"
    printf '# A\n\nRun the app through `main.py` at the repo root.\n' > "$str_root/AGENTS.md"
    expect "unrelated main.py mention" pass "$str_root" "0 unreachable" --strict
    rm -rf "$str_root"
}

test_other_package_main_does_not_hide_stale_agents_md() {
    local str_root
    str_root="$(make_project)"
    drop_main "$str_root"
    printf '[tool.poetry]\npackages = [{ include = "pkg", from = "src" }]\n' >> "$str_root/pyproject.toml"
    mkdir -p "$str_root/src/cli"
    : > "$str_root/src/cli/__init__.py"
    printf 'def main() -> None:\n    return None\n' > "$str_root/src/cli/main.py"
    make_agents "$str_root"
    expect "unrelated cli/main.py, stale AGENTS.md" fail "$str_root" "AGENTS.md:4" --strict
    rm -rf "$str_root"
}

test_path_include_still_finds_the_kept_main() {
    local str_root
    str_root="$(make_project)"
    printf '[tool.poetry]\npackages = [{ include = "pkg/**/*.py", from = "src" }]\n' >> "$str_root/pyproject.toml"
    make_agents "$str_root"
    expect "glob include, pkg/main.py kept" pass "$str_root" "" --strict
    rm -rf "$str_root"
}

test_unfilled_boundary_block_fails() {
    local str_root
    str_root="$(make_project)"
    printf '# A\n\n### Boundary\n\n- Direction: TODO(boundary): read or write.\n' > "$str_root/README.md"
    expect "unfilled boundary block" fail "$str_root" "README.md:5"
    rm -rf "$str_root"
}

test_filled_boundary_block_passes() {
    local str_root
    str_root="$(make_project)"
    printf '# A\n\n### Boundary\n\n- Direction: read.\n' > "$str_root/README.md"
    expect "filled boundary block" pass "$str_root" "0 unreachable" --strict
    rm -rf "$str_root"
}

main() {
    local str_fn
    for str_fn in $(declare -F | awk '$3 ~ /^test_/ {print $3}'); do
        "$str_fn"
    done
    if [ "$int_failures" -gt 0 ]; then
        print_status "error" "$int_failures check(s) failed"
        exit 1
    fi
    print_status "success" "template residue gate: all checks passed"
}

main "$@"
