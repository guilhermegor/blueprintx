#!/bin/bash

set -uo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"

while IFS= read -r str_var; do unset "$str_var"; done < <(compgen -e | grep '^GIT_')
export GIT_AUTHOR_NAME=ci-bot GIT_COMMITTER_NAME=ci-bot GIT_AUTHOR_EMAIL=ci-bot@example.com GIT_COMMITTER_EMAIL=ci-bot@example.com

WORK_DIR="$(mktemp -d)"
trap 'rm -rf "$WORK_DIR"' EXIT
int_failures=0

pass() { echo "ok: $1"; }
fail() {
    echo "FAIL ($1): $2"
    int_failures=$((int_failures + 1))
}

command_not_found_handle() {
    case "$1" in
        test_*)
            echo "FAIL (undefined test): $1" >&2
            kill -TERM "$$"
            ;;
        *)
            echo "$1: command not found" >&2
            return 127
            ;;
    esac
}

write_spec() {
    local name="$1" skeleton="$2"
    local file="$WORK_DIR/$name.spec"
    shift 2
    {
        local str_desc=probe
        [[ " $* " == *" docs_locale=pt-BR "* ]] && str_desc="Biblioteca de sondagem para os testes"
        printf 'project_name=spec-probe\nproject_description=%s\nlanguage=%s\n' "$str_desc" "${SPEC_LANGUAGE:-python}"
        printf 'skeleton=%s\nlicense=MIT\ngithub_username=ci-bot\n' "$skeleton"
        [[ " $* " == *" docs_locale="* || -n "${SPEC_NO_DOCS_LOCALE:-}" ]] || printf 'docs_locale=en\n'
        printf '%s\n' "$@"
    } >"$file"
    echo "$file"
}

rm_temp_root() {
    [[ "$1" == "$WORK_DIR"/?* ]] && rm -rf "$1"
    return 0
}

run_blueprintx() {
    (cd "$WORK_DIR" && TMPDIR="$WORK_DIR" bash "$REPO_ROOT/bin/blueprintx.sh" "$@" 2>&1 </dev/null)
}

yn_in_subshell() {
    bash -c 'source "$1/bin/lib/common.sh"; source "$1/bin/lib/spec.sh"
        out="$(spec_yn "$2" "$3" "$4" 2>"$5")"; echo "$out|$?|$(cat "$5")"' _ \
        "$REPO_ROOT" "$1" "$2" "$3" "$WORK_DIR/yn.err"
}

test_spec_yn_accepts_the_documented_forms() {
    local file="$WORK_DIR/forms.spec" str_form bool_bad=0
    for str_form in y Y yes YES Yes true TRUE; do
        printf 'flag=%s\n' "$str_form" >"$file"
        [ "$(yn_in_subshell "$file" flag n | cut -d'|' -f1-2)" = "y|0" ] || bool_bad=1
    done
    for str_form in n N no NO false FALSE; do
        printf 'flag=%s\n' "$str_form" >"$file"
        [ "$(yn_in_subshell "$file" flag y | cut -d'|' -f1-2)" = "n|0" ] || bool_bad=1
    done
    : >"$file"
    [ "$(yn_in_subshell "$file" flag y | cut -d'|' -f1-2)" = "y|0" ] || bool_bad=1
    if [ "$bool_bad" -eq 0 ]; then
        pass "spec_yn accepts y/yes/true and n/no/false in any case, empty means the default"
    else
        fail "spec_yn forms" "a documented value was not normalised correctly"
    fi
}

test_spec_yn_rejects_a_typo_naming_the_key() {
    local file="$WORK_DIR/typo.spec" str_res
    printf 'webhook=yse\n' >"$file"
    str_res="$(yn_in_subshell "$file" webhook n)"
    if [[ "$str_res" == "|1|"*"'webhook'"*"'yse'"* ]]; then
        pass "spec_yn rejects 'yse' with the key and value named, and prints no answer"
    else
        fail "spec_yn typo" "got: $str_res"
    fi
}

test_validate_answers_reports_every_bad_key() {
    local file out
    file="$(write_spec multi-bad lib-minimal "otel=maybe" "docker_compose=yse")"
    out="$(bash -c 'source "$1/bin/lib/common.sh"; source "$1/bin/lib/spec.sh"
        spec_validate_answers lib-minimal "$2"' _ "$REPO_ROOT" "$file" 2>&1)"
    if [[ "$out" == *"'otel'"* && "$out" == *"'docker_compose'"* ]]; then
        pass "spec_validate_answers names every bad key, not only the first"
    else
        fail "validate all bad keys" "got: $out"
    fi
}

test_bad_yn_stops_before_anything_is_created() {
    local file root out int_rc
    root="$WORK_DIR/bad-yn-root"
    file="$(write_spec bad-yn lib-minimal "project_root=$root" "otel=yse")"
    out="$(run_blueprintx new --spec "$file")"
    int_rc=$?
    if [ "$int_rc" -ne 0 ] && [[ "$out" == *"'otel' must be"* && ! -e "$root" ]]; then
        pass "a bad y/n value refuses the run and creates nothing"
    else
        fail "bad y/n refusal" "rc=$int_rc, root exists or message missing: ${out: -300}"
    fi
}

test_unmapped_skeleton_is_refused_before_creating_anything() {
    local file root out int_rc
    root="$WORK_DIR/unmapped-root"
    file="$(SPEC_LANGUAGE=typescript write_spec unmapped react-spa-webpack "project_root=$root")"
    out="$(run_blueprintx new --spec "$file")"
    int_rc=$?
    if [ "$int_rc" -ne 0 ] && [[ "$out" == *"has no named-key prompt map"* && ! -e "$root" ]]; then
        pass "a skeleton with no prompt map is refused before any directory is made"
    else
        fail "unmapped skeleton" "rc=$int_rc, root exists or message missing: ${out: -300}"
    fi
}

prompt_sequence() {
    grep -E '^    (prompt_[a-z_]+|scaffold_prompt_review_bot_roster)$' "$1" | tr -d ' '
}

test_api_service_asks_the_same_prompts_as_the_ddd_tiers() {
    local str_api str_ddd
    str_api="$(prompt_sequence "$REPO_ROOT/bin/scaffold/python_api_service.sh")"
    str_ddd="$(prompt_sequence "$REPO_ROOT/bin/scaffold/python_ddd_service.sh")"
    if [ -n "$str_api" ] && [ "$str_api" = "$str_ddd" ]; then
        pass "api-service and DDD scaffolds ask the same prompts in the same order"
    else
        fail "prompt order" "api: [$(echo "$str_api" | tr '\n' ' ')] ddd: [$(echo "$str_ddd" | tr '\n' ' ')]"
    fi
}

test_api_service_storage_answer_reaches_the_storage_prompt() {
    local file str_stream
    file="$(write_spec api-storage api-service-native-db "storage=y")"
    str_stream="$(bash -c 'source "$1/bin/lib/common.sh"; source "$1/bin/lib/spec.sh"
        spec_skeleton_supported api-service-native-db && spec_stdin_for_skeleton api-service-native-db "$2"' \
        _ "$REPO_ROOT" "$file" | sed -n 2p)"
    if [ "$str_stream" = "y" ]; then
        pass "storage=y is the second answer emitted for api-service-native-db"
    else
        fail "api storage answer" "second stdin line was '$str_stream', expected 'y'"
    fi
}

test_dev_clean_uses_a_temp_root_and_removes_it() {
    local file root out str_temp int_rc
    root="$WORK_DIR/proot-clean"
    file="$(write_spec dev-clean lib-minimal "project_root=$root")"
    out="$(run_blueprintx new --spec "$file" --dev --clean)"
    int_rc=$?
    str_temp="$(sed -n 's/.*using temp root \(.*\)$/\1/p' <<<"$out" | tr -d '\r' | tail -1)"
    str_temp="$(sed 's/\x1b\[[0-9;]*m//g' <<<"$str_temp")"
    if [ "$int_rc" -eq 0 ] && [[ "$str_temp" == "$WORK_DIR"/* ]] && [ ! -e "$str_temp" ] && [ ! -e "$root" ] \
        && [[ "$out" == *"deleted on exit"* ]]; then
        pass "--spec --dev --clean scaffolds into a temp root, ignores project_root, cleans up, and says so"
    else
        fail "--dev --clean" "rc=$int_rc temp='$str_temp' exists=$([ -e "$str_temp" ] && echo yes || echo no) root-made=$([ -e "$root" ] && echo yes || echo no)"
    fi
}

test_dev_without_clean_preserves_the_temp_root() {
    local file root out str_temp int_rc
    root="$WORK_DIR/proot-keep"
    file="$(write_spec dev-keep lib-minimal "project_root=$root")"
    out="$(run_blueprintx new --spec "$file" --dev)"
    int_rc=$?
    str_temp="$(sed -n 's/.*using temp root \(.*\)$/\1/p' <<<"$out" | sed 's/\x1b\[[0-9;]*m//g' | tail -1)"
    if [ "$int_rc" -eq 0 ] && [[ "$str_temp" == "$WORK_DIR"/* ]] && [ -d "$str_temp/spec-probe" ] && [ ! -e "$root" ]; then
        pass "--spec --dev keeps the temp root and the project inside it"
    else
        fail "--dev" "rc=$int_rc temp='$str_temp' project-in-temp=$([ -d "$str_temp/spec-probe" ] && echo yes || echo no)"
    fi
}

test_bad_docs_locale_stops_before_anything_is_created() {
    local file root out int_rc
    root="$WORK_DIR/bad-locale-root"
    file="$(write_spec bad-locale lib-minimal "project_root=$root" "docs_locale=pt-br")"
    out="$(run_blueprintx new --spec "$file")"
    int_rc=$?
    if [ "$int_rc" -ne 0 ] && [[ "$out" == *"'docs_locale' must be en or pt-BR"* && ! -e "$root" ]]; then
        pass "an unknown docs_locale refuses the run, naming the key, and creates nothing"
    else
        fail "bad docs_locale refusal" "rc=$int_rc, root exists or message missing: ${out: -300}"
    fi
}

spec_docs_language() {
    local name="$1" file out str_temp
    shift
    file="$(write_spec "$name" lib-minimal "$@")"
    out="$(run_blueprintx new --spec "$file" --dev)"
    str_temp="$(sed -n 's/.*using temp root \(.*\)$/\1/p' <<<"$out" | sed 's/\x1b\[[0-9;]*m//g' | tail -1)"
    sed -n 's/^  language: //p' "$str_temp/spec-probe/mkdocs.yml" 2>/dev/null
    rm_temp_root "$str_temp"
}

test_docs_locale_reaches_the_scaffold() {
    local str_got
    str_got="$(spec_docs_language docs-pt "docs_locale=pt-BR")"
    if [ "$str_got" = "pt-BR" ]; then
        pass "docs_locale=pt-BR in a spec renders language: pt-BR in the generated mkdocs.yml"
    else
        fail "docs_locale pass-through" "generated mkdocs.yml language='$str_got' (expected pt-BR)"
    fi
}

test_zero_dependency_reaches_the_scaffold() {
    local str_temp str_deps str_out
    str_out="$(run_blueprintx new --spec "$(write_spec zero-dep lib-minimal "zero_dependency=y" "logs=y")" --dev)"
    str_temp="$(sed -n 's/.*using temp root \(.*\)$/\1/p' <<<"$str_out" | sed 's/\x1b\[[0-9;]*m//g' | tail -1)"
    if [[ "$str_out" == *"logs.py: included"* ]]; then
        fail "zero_dependency with logs=y" "summary claims logs.py but zero-dependency mode never copies it"
    fi
    str_deps="$(python3 -c 'import sys, tomllib; print(sorted(tomllib.load(open(sys.argv[1], "rb"))["tool"]["poetry"]["dependencies"]))' "$str_temp/spec-probe/pyproject.toml" 2>&1)"
    if [ "$str_deps" = "['python']" ] && [ ! -e "$str_temp/spec-probe/src/spec_probe/_internal/utils/dates.py" ]; then
        pass "zero_dependency=y empties the runtime dependencies and omits the vendored toolkit"
    else
        fail "zero_dependency pass-through" "dependencies='$str_deps' or dates.py present"
    fi
    rm_temp_root "$str_temp"
}

spec_scaffold_root() {
    local out
    out="$(run_blueprintx new --spec "$(write_spec "$1" lib-minimal "${@:2}")" --dev)"
    sed -n 's/.*using temp root \(.*\)$/\1/p' <<<"$out" | sed 's/\x1b\[[0-9;]*m//g' | tail -1
}

require_gate_deps() {
    python3 -c 'import pathspec, yaml' 2>/dev/null && return 0
    fail "$1" "missing test dependency, not a gate failure: pip install pathspec pyyaml"
    return 1
}

test_pt_br_scaffold_ships_translated_pages_and_passes_its_own_gate() {
    local str_temp int_marked str_gate int_rc=0
    require_gate_deps "pt-BR e2e" || return 0
    str_temp="$(spec_scaffold_root docs-pt-e2e "docs_locale=pt-BR")"
    int_marked="$(grep -rlx '<!-- docs-lang:untranslated -->' "$str_temp/spec-probe/docs" "$str_temp/spec-probe/README.md" | grep -vc '/docs/\(CLAUDE\|AGENTS\)\.md$' || true)"
    str_gate="$(python3 "$str_temp/spec-probe/bin/check_docs_language.py" --root "$str_temp/spec-probe" 2>&1)" || int_rc=$?
    if [ "$int_marked" = "0" ] && [ "$int_rc" -eq 0 ] && ! grep -q 'skipped' <<<"$str_gate" \
        && grep -Eq 'docs language is pt-BR \([1-9][0-9]* page' <<<"$str_gate"; then
        pass "pt-BR scaffold ships translated pages and its own gate checks them: $str_gate"
    else
        fail "pt-BR e2e" "marked=$int_marked gate_rc=$int_rc: $(printf %s "$str_gate" | tail -c 200)"
    fi
    rm_temp_root "$str_temp"
}

test_marker_step_uses_the_gates_page_set() {
    local str_proj="$WORK_DIR/marker-page-set" str_bin
    require_gate_deps "marker page set" || return 0
    str_bin="$REPO_ROOT/templates/python-common/bin"
    mkdir -p "$str_proj/bin" "$str_proj/docs"
    cp "$str_bin"/check_docs_language.py "$str_bin"/check_comment_language.py "$str_bin"/check_docs_gap.py "$str_proj/bin/"
    printf 'site_name: x\nexclude_docs: |\n  internal.md\n' >"$str_proj/mkdocs.yml"
    printf '# T\n' | tee "$str_proj/README.md" "$str_proj/docs/index.md" >"$str_proj/docs/internal.md"
    DOCS_LOCALE=pt-BR bash -c 'source "$1"; scaffold_mark_untranslated "$2"' _ \
        "$REPO_ROOT/bin/lib/scaffold_docs_locale.sh" "$str_proj"
    if grep -q 'docs-lang:untranslated' "$str_proj/docs/index.md" \
        && grep -q 'docs-lang:untranslated' "$str_proj/README.md" \
        && ! grep -q 'docs-lang:untranslated' "$str_proj/docs/internal.md"; then
        pass "marker step marks the gate's page set and leaves an excluded page alone"
    else
        fail "marker page set" "an excluded page was marked, or a published one was not"
    fi
}

test_marker_warning_names_the_real_gates_stdout_error() {
    local str_proj="$WORK_DIR/marker-real-gate" str_err
    require_gate_deps "real gate warning" || return 0
    mkdir -p "$str_proj/bin" "$str_proj/docs"
    cp "$REPO_ROOT/templates/python-common/bin/"check_docs_*.py "$REPO_ROOT/templates/python-common/bin/check_comment_language.py" "$str_proj/bin/"
    printf '# T\n' >"$str_proj/README.md"
    str_err="$(DOCS_LOCALE=pt-BR bash -c 'source "$1"; scaffold_mark_untranslated "$2"' _ \
        "$REPO_ROOT/bin/lib/scaffold_docs_locale.sh" "$str_proj" 2>&1 >/dev/null)"
    if [[ "$str_err" == *"with the gate ("*mkdocs.yml*")"* ]]; then
        pass "warning carries the real gate's stdout error"
    else
        fail "real gate warning" "empty reason: $str_err"
    fi
}

test_marker_step_warns_when_the_gate_cannot_list_pages() {
    local str_proj="$WORK_DIR/marker-fallback" str_err
    mkdir -p "$str_proj/bin" "$str_proj/docs"
    printf 'import sys\nprint("boom", file=sys.stderr)\nsys.exit(1)\n' >"$str_proj/bin/check_docs_language.py"
    printf '# T\n' | tee "$str_proj/README.md" >"$str_proj/docs/index.md"
    str_err="$(DOCS_LOCALE=pt-BR bash -c 'source "$1"; scaffold_mark_untranslated "$2"' _ \
        "$REPO_ROOT/bin/lib/scaffold_docs_locale.sh" "$str_proj" 2>&1 >/dev/null)"
    if [[ "$str_err" == *"with the gate ("*boom* ]] \
        && grep -q 'docs-lang:untranslated' "$str_proj/docs/index.md" \
        && grep -q 'docs-lang:untranslated' "$str_proj/README.md"; then
        pass "marker step warns, then still marks, when the gate cannot list pages"
    else
        fail "marker fallback" "no warning, or the fallback marked nothing: $(printf %s "$str_err" | tail -c 200)"
    fi
}

test_en_scaffold_leaves_pages_unmarked_and_passes_its_own_gate() {
    local str_temp int_marked str_gate int_rc=0
    require_gate_deps "en e2e" || return 0
    str_temp="$(spec_scaffold_root docs-en-e2e "docs_locale=en")"
    int_marked="$(grep -rl 'docs-lang:untranslated' "$str_temp/spec-probe/docs" | wc -l)"
    str_gate="$(python3 "$str_temp/spec-probe/bin/check_docs_language.py" --root "$str_temp/spec-probe" 2>&1)" || int_rc=$?
    if [ "$int_marked" -eq 0 ] && [ "$int_rc" -eq 0 ]; then
        pass "en scaffold leaves pages unmarked and its own gate passes"
    else
        fail "en e2e" "marked=$int_marked gate_rc=$int_rc: $(printf %s "$str_gate" | tail -c 200)"
    fi
    rm_temp_root "$str_temp"
}

test_absent_docs_locale_is_refused_on_an_mkdocs_skeleton() {
    local file root out int_rc
    root="$WORK_DIR/no-locale-root"
    file="$(SPEC_NO_DOCS_LOCALE=1 write_spec no-locale lib-minimal "project_root=$root")"
    out="$(run_blueprintx new --spec "$file")"
    int_rc=$?
    if [ "$int_rc" -ne 0 ] && [[ "$out" == *"'docs_locale' is required for the MkDocs skeleton 'lib-minimal'"* && ! -e "$root" ]]; then
        pass "a spec with no docs_locale is refused on an MkDocs skeleton and creates nothing"
    else
        fail "absent docs_locale refusal" "rc=$int_rc, root exists or message missing: ${out: -300}"
    fi
}

test_absent_docs_locale_is_refused_on_every_python_tier() {
    local meta skeleton file out int_rc str_bad="" int_tiers=0
    for meta in "$REPO_ROOT"/templates/*/skeleton.meta; do
        grep -q '^language=python$' "$meta" || continue
        int_tiers=$((int_tiers + 1))
        skeleton="$(basename "$(dirname "$meta")")"
        file="$(SPEC_NO_DOCS_LOCALE=1 write_spec "tier-$skeleton" "$skeleton" "project_root=$WORK_DIR/tier-$skeleton-root")"
        out="$(run_blueprintx new --spec "$file" --dry-run)"
        int_rc=$?
        { [ "$int_rc" -ne 0 ] && [[ "$out" == *"'docs_locale' is required"* ]]; } || str_bad="$str_bad $skeleton"
    done
    [ "$int_tiers" -gt 0 ] || str_bad=" (no Python tier found)"
    if [ -z "$str_bad" ]; then
        pass "a spec with no docs_locale is refused on every Python tier"
    else
        fail "absent docs_locale on every Python tier" "not refused:$str_bad"
    fi
}

test_absent_docs_locale_is_accepted_on_a_skeleton_without_mkdocs() {
    local file out
    file="$(SPEC_LANGUAGE=typescript SPEC_NO_DOCS_LOCALE=1 write_spec ts-no-locale ts-lib "project_root=$WORK_DIR/ts-no-locale-root")"
    out="$(run_blueprintx new --spec "$file" --dry-run)"
    local int_rc=$?
    if [ "$int_rc" -eq 0 ] && [[ "$out" == *"docs_locale=en"* && "$out" != *"'docs_locale' is required"* ]]; then
        pass "a spec with no docs_locale still resolves to en on a skeleton that ignores it"
    else
        fail "absent docs_locale on non-mkdocs" "${out: -300}"
    fi
}

test_spec_values_are_trimmed_so_a_crlf_spec_works() {
    local file="$WORK_DIR/crlf.spec" str_yn str_license
    printf 'otel=yes\r\nlicense=MIT \r\n' >"$file"
    str_yn="$(yn_in_subshell "$file" otel n | cut -d'|' -f1-2)"
    str_license="$(bash -c 'source "$1/bin/lib/common.sh"; source "$1/bin/lib/spec.sh"
        printf "<%s>" "$(spec_get "$2" license)"' _ "$REPO_ROOT" "$file")"
    if [ "$str_yn" = "y|0" ] && [ "$str_license" = "<MIT>" ]; then
        pass "a CRLF spec: 'yes\\r' reads as y and 'MIT \\r' as MIT"
    else
        fail "CRLF trim" "yn=$str_yn license=$str_license"
    fi
}

test_yn_keys_read_by_callers_match_the_key_map() {
    local str_called str_mapped str_unparsed
    str_unparsed="$(grep -n 'spec_yn "\$' "$REPO_ROOT/bin/lib/spec.sh" \
        | grep -vE '^[0-9]+:[[:space:]]*#' \
        | grep -v '"\$key" "\$default"' \
        | grep -vE '^[0-9]+:[^#]*spec_yn "\$[a-z0-9]*" [a-z_]+ [yn]([^a-z_]|$)' \
        ; grep -n 'spec_yn .*spec_yn ' "$REPO_ROOT/bin/lib/spec.sh")" || true
    if [ -n "$str_unparsed" ]; then
        fail "key map vs callers" "call site(s) the check cannot parse: $str_unparsed"
        return
    fi
    str_called="$(sed -n '/^[[:space:]]*#/d; s/.*spec_yn "\$[a-z0-9]*" \([a-z_]*\) \([yn]\).*/\1:\2/p' "$REPO_ROOT/bin/lib/spec.sh" | sort -u)"
    str_mapped="$(bash -c 'source "$1/bin/lib/common.sh"; source "$1/bin/lib/spec.sh"
        for sk in $_SPEC_SUPPORTED_SKELETONS; do _spec_key_map "$sk"; done' _ "$REPO_ROOT" \
        | grep -E ':[yn]$' | sort -u)"
    if [ -n "$str_called" ] && [ "$str_called" = "$str_mapped" ]; then
        pass "the y/n keys the emitters read are exactly the y/n entries of the key map"
    else
        fail "key map vs callers" "only in callers: $(comm -23 <(echo "$str_called") <(echo "$str_mapped") | tr '\n' ' ') only in map: $(comm -13 <(echo "$str_called") <(echo "$str_mapped") | tr '\n' ' ')"
    fi
}

test_skeleton_match_is_exact() {
    local str_res
    str_res="$(bash -c 'source "$1/bin/lib/common.sh"; source "$1/bin/lib/spec.sh"
        for n in "lib-minimal" "ddd-service-native-db ddd-service-orm-db" "lib-minimal " "lib-*" "LIB-MINIMAL" ""; do
            spec_skeleton_supported "$n" && printf "[%s] " "$n"
        done' _ "$REPO_ROOT")"
    if [ "$str_res" = "[lib-minimal] " ]; then
        pass "spec_skeleton_supported accepts a supported name only, not two joined by a space"
    else
        fail "exact skeleton match" "accepted: $str_res"
    fi
}

test_every_python_tier_has_a_prompt_map() {
    local str_res str_meta str_name str_err int_tiers=0
    for str_meta in "$REPO_ROOT"/templates/*/skeleton.meta; do
        grep -q '^language=python[[:space:]]*$' "$str_meta" || continue
        int_tiers=$((int_tiers + 1))
        str_name="$(basename "$(dirname "$str_meta")")"
        if ! str_err="$(bash -c 'source "$1/bin/lib/common.sh"; source "$1/bin/lib/spec.sh"
            spec_skeleton_supported "$2" && spec_stdin_for_skeleton "$2" /dev/null >/dev/null' \
            _ "$REPO_ROOT" "$str_name" 2>&1)"; then
            str_err="${str_err%%$'\n'*}"
            str_res+="$str_name (${str_err:-not in the supported list}) "
        fi
    done
    if [ "$int_tiers" -eq 0 ]; then
        fail "no Python tier found" "templates/*/skeleton.meta matched no language=python"
    elif [ -z "${str_res:-}" ]; then
        pass "every Python tier ($int_tiers) in templates/ has a named-key prompt map (blueprintx#691)"
    else
        fail "unmapped Python tier" "no prompt map for: $str_res"
    fi
}

test_a_failed_answer_stream_stops_the_scaffold_flow() {
    local str_res
    str_res="$(bash -c '
        str_repo="$1" str_stub="$2"
        set --
        source "$str_repo/bin/blueprintx.sh"
        mkdir -p "$str_stub/templates/fake"
        printf "scaffold=fake.sh\n" >"$str_stub/templates/fake/skeleton.meta"
        printf "touch \"%s/scaffold-ran\"\n" "$str_stub" >"$str_stub/fake.sh"
        TEMPLATES_ROOT="$str_stub/templates" BLUEPRINTX_ROOT="$str_stub"
        SKELETON_CHOICE=fake SPEC_FILE=none PROJECT_ROOT="$str_stub" PROJECT_NAME=p PROJECT_DESCRIPTION=d
        LICENSE_CHOICE=MIT DOCS_LOCALE=en
        spec_stdin_for_skeleton() { return 1; }
        scaffold_from_spec' _ "$REPO_ROOT" "$WORK_DIR/stream" 2>&1)" || true
    if [[ "$str_res" == *"could not resolve the answers for 'fake'"* ]] \
        && [ ! -e "$WORK_DIR/stream/scaffold-ran" ]; then
        pass "a failing answer stream stops the flow before the scaffold ever runs"
    else
        fail "answer stream status" "got: ${str_res: -300}"
    fi
}

ts_lib_stream() {
    local file
    file="$(SPEC_LANGUAGE=typescript write_spec "stream-$RANDOM" ts-lib "$@")"
    bash -c 'source "$1/bin/lib/common.sh"; source "$1/bin/lib/spec.sh"
        spec_stdin_for_skeleton ts-lib "$2"' _ "$REPO_ROOT" "$file" | paste -sd, -
}

test_ts_lib_answer_stream_order() {
    local str_def str_remote str_full str_priv
    str_def="$(ts_lib_stream)"
    str_remote="$(ts_lib_stream git_remote=y)"
    str_priv="$(ts_lib_stream git_remote=y create_repo=y)"
    str_full="$(ts_lib_stream review_bot_roster=y otel=n git_remote=y create_repo=y \
        repo_visibility=public kanban=y kanban_visibility=private protect_branch=y human_reviewers=y)"
    if [ "$str_def" = "y,n,n" ] && [ "$str_remote" = "y,n,y,n" ] \
        && [ "$str_priv" = "y,n,y,y,2,n,n" ] && [ "$str_full" = "y,n,y,y,1,y,3,y,y" ]; then
        pass "ts-lib answer stream: roster, otel, git_remote, create_repo, visibility, kanban, protect, reviewers"
    else
        fail "ts-lib stream" "default=$str_def remote=$str_remote private=$str_priv full=$str_full"
    fi
}

mvc_stream() {
    local file
    file="$(write_spec "stream-$1-$RANDOM" mvc-service-native-db "pipeline_intent=$1")"
    env -u MULTI_PIPELINE_OPTIN ${2:+MULTI_PIPELINE_OPTIN="$2"} \
        bash -c 'source "$1/bin/lib/common.sh"; source "$1/bin/lib/spec.sh"
        spec_stdin_for_skeleton mvc-service-native-db "$2"' _ "$REPO_ROOT" "$file"
}

test_multi_pipeline_env_drops_the_pipeline_intent_answer() {
    local str_asked str_env
    str_asked="$(diff <(mvc_stream y) <(mvc_stream n) | sed -n '1s/[acd].*//p')"
    str_asked="$(mvc_stream y | sed "${str_asked:-0}d" | paste -sd, -)"
    str_env="$(mvc_stream y true | paste -sd, -)"
    if [ -n "$str_env" ] && [ "$str_asked" = "$str_env" ]; then
        pass "MULTI_PIPELINE_OPTIN=true drops the pipeline_intent answer the scaffold never asks"
    else
        fail "multi-pipeline stream" "asked=$str_asked env=$str_env"
    fi
}

test_ts_lib_scaffold_asks_the_prompts_the_stream_assumes() {
    local str_got
    str_got="$(sed -n '/^main() {/,/^}/p' "$REPO_ROOT/bin/scaffold/ts_lib.sh" \
        | grep -E '^    (prompt_[a-z_]+|scaffold_prompt_review_bot_roster)( |$)' \
        | awk '{print $1}' | paste -sd' ' -)"
    if [ "$str_got" = "scaffold_prompt_review_bot_roster prompt_otel prompt_git_remote_setup" ]; then
        pass "ts_lib.sh main() asks roster, otel, git remote in the order the stream is built for"
    else
        fail "ts-lib prompt order" "main() asks: $str_got"
    fi
}

test_ts_lib_remote_keys_defaults() {
    local file str_got
    file="$(SPEC_LANGUAGE=typescript write_spec ts-defaults ts-lib)"
    str_got="$(bash -c 'source "$1/bin/lib/common.sh"; source "$1/bin/lib/spec.sh"
        spec_describe_skeleton ts-lib "$2"' _ "$REPO_ROOT" "$file" | grep -E '^(git_remote|create_repo|repo_visibility|kanban|protect_branch|human_reviewers)=' | paste -sd' ' -)"
    if [ "$str_got" = "git_remote=n create_repo=n repo_visibility=private kanban=n protect_branch=n human_reviewers=n" ]; then
        pass "ts-lib remote keys default to no remote, private, no kanban, no protection"
    else
        fail "ts-lib remote defaults" "got: $str_got"
    fi
}

make_gh_stub() {
    mkdir -p "$WORK_DIR/stubbin"
    echo '#!/bin/bash' >"$WORK_DIR/stubbin/gh"
    cat >>"$WORK_DIR/stubbin/gh" <<'STUB'
echo "$*" >>"$STUB_STATE/calls.log"
case "$1 $2" in
    "auth status") [ "${STUB_AUTH:-ok}" = ok ] || exit 1 ;;
    "config get") echo "${STUB_PROTOCOL:-https}" ;;
    "api user") echo ci-bot ;;
    "api graphql") echo "5000 2099-01-01T00:00:00Z" ;;
    "api repos/"*) echo true ;;
    "api users/"*) echo User ;;
    "repo view")
        case "$*" in *isPrivate*) echo false; exit 0 ;; esac
        case "$*" in *--json*) echo ci-bot/spec-probe; exit 0 ;; esac
        [ "${STUB_REPO_EXISTS:-0}" = 1 ] || [ -e "$STUB_STATE/created" ] && exit 0
        [ "${STUB_VIEW_ERROR:-0}" = 1 ] && { echo "HTTP 502: Bad Gateway" >&2; exit 1; }
        echo "GraphQL: Could not resolve to a Repository with the name '$3'. (repository)" >&2
        exit 1 ;;
    "project list")
        [ "${STUB_PROJECT:-none}" = fail ] && exit 1
        [ "${STUB_PROJECT:-none}" = exists ] && echo 7
        exit 0 ;;
    "project create") echo 7 ;;
    "project field-list") case "$*" in *options*) ;; *) echo PVTSSF_status ;; esac ;;
    "repo create") touch "$STUB_STATE/created" ;;
    "api graphql") case "$*" in *--input*) cat >/dev/null ;; esac ;;
    "api -X") case "$*" in *rulesets*) cat >"$STUB_STATE/protection.json" ;; esac ;;
esac
exit 0
STUB
    chmod +x "$WORK_DIR/stubbin/gh" || fail "gh stub" "could not make the stub executable"
}

run_ts_lib_with_gh_stub() {
    local str_name="$1" file
    shift
    local -a list_env=()
    while [ "$#" -gt 0 ] && [ "$1" != "--" ]; do list_env+=("$1"); shift; done
    shift
    STUB_STATE="$WORK_DIR/$str_name-state"
    mkdir -p "$STUB_STATE" "$WORK_DIR/$str_name-remote"
    git init -q --bare "$WORK_DIR/$str_name-remote/spec-probe.git"
    file="$(SPEC_LANGUAGE="${E2E_LANGUAGE:-typescript}" write_spec "$str_name" "${E2E_SKELETON:-ts-lib}" "project_root=$WORK_DIR/$str_name-root" "$@")"
    make_gh_stub
    (cd "$WORK_DIR" && env TMPDIR="$WORK_DIR" PATH="$WORK_DIR/stubbin:$PATH" STUB_STATE="$STUB_STATE" \
        GIT_ALLOW_PROTOCOL=file GIT_CONFIG_COUNT=2 \
        GIT_CONFIG_KEY_0="url.$WORK_DIR/$str_name-remote/.insteadOf" GIT_CONFIG_VALUE_0="git@github.com:ci-bot/" \
        GIT_CONFIG_KEY_1="url.$WORK_DIR/$str_name-remote/.insteadOf" GIT_CONFIG_VALUE_1="https://github.com/ci-bot/" \
        GIT_AUTHOR_NAME=t GIT_AUTHOR_EMAIL=t@t \
        GIT_COMMITTER_NAME=t GIT_COMMITTER_EMAIL=t@t GH_PAT_REVIEW_TRIGGER= GITGUARDIAN_API_KEY= \
        "${list_env[@]}" bash "$REPO_ROOT/bin/blueprintx.sh" new --spec "$file" 2>&1 </dev/null) \
        >"$WORK_DIR/$str_name.out"
    INT_RUN_RC=$?
}

test_create_repo_runs_gh_with_the_chosen_visibility_and_protection() {
    local str_calls str_prot int_rc=0
    run_ts_lib_with_gh_stub e2e-priv -- git_remote=y create_repo=y repo_visibility=private \
        protect_branch=y human_reviewers=y
    int_rc=$((int_rc + INT_RUN_RC))
    run_ts_lib_with_gh_stub e2e-pub -- git_remote=y create_repo=y repo_visibility=public \
        protect_branch=y human_reviewers=n
    int_rc=$((int_rc + INT_RUN_RC))
    run_ts_lib_with_gh_stub e2e-nop -- git_remote=y create_repo=y protect_branch=n
    int_rc=$((int_rc + INT_RUN_RC))
    str_calls="$(grep '^repo create' "$WORK_DIR/e2e-priv-state/calls.log" "$WORK_DIR/e2e-pub-state/calls.log" \
        "$WORK_DIR/e2e-nop-state/calls.log" | sed "s|$WORK_DIR/||" | paste -sd'|' -)"
    str_prot="$(tr -d '\n ' <"$WORK_DIR/e2e-priv-state/protection.json" 2>/dev/null)"
    if [[ "$str_calls" == *"e2e-priv-state/calls.log:repo create ci-bot/spec-probe"*"--private"* ]] \
        && [[ "$str_calls" == *"e2e-pub-state/calls.log:repo create ci-bot/spec-probe"*"--public"* ]] \
        && [[ "$str_calls" == *"e2e-nop-state/calls.log:repo create ci-bot/spec-probe"*"--private"* ]] \
        && [[ "$str_prot" == *'"required_approving_review_count":1'* ]] \
        && [[ "$(tr -d '\n ' <"$WORK_DIR/e2e-pub-state/protection.json")" == *'"required_approving_review_count":0'* ]] \
        && ! grep -qhE 'PUT .*branches/.*/protection|--method PUT' "$WORK_DIR"/e2e-*-state/calls.log \
        && [ ! -e "$WORK_DIR/e2e-nop-state/protection.json" ] \
        && [ "$int_rc" -eq 0 ] \
        && [ -d "$WORK_DIR/e2e-priv-root/spec-probe" ] && [ -d "$WORK_DIR/e2e-pub-root/spec-probe" ] \
        && [ -d "$WORK_DIR/e2e-nop-root/spec-probe" ]; then
        pass "create_repo=y: stubbed gh creates --private/--public as asked; protection and reviewers follow the answers"
    else
        fail "create_repo e2e" "calls=$str_calls priv-protection=$str_prot out=$(tail -c 300 "$WORK_DIR/e2e-priv.out")"
    fi
}

test_create_repo_and_kanban_reach_every_tier_sourcing_the_shared_remote_helpers() {
    local str_tier str_name str_got str_calls str_lang
    for str_tier in lib-minimal ddd-service-native-db mvc-service-native-db etcher-chromeos; do
        str_name="tier-$str_tier"
        str_lang=python
        [ "$str_tier" != etcher-chromeos ] || str_lang=bash
        E2E_SKELETON="$str_tier" E2E_LANGUAGE="$str_lang" run_ts_lib_with_gh_stub "$str_name" -- \
            git_remote=y create_repo=y repo_visibility=private kanban=y protect_branch=n
        str_calls="$WORK_DIR/$str_name-state/calls.log"
        if [ "$INT_RUN_RC" -eq 0 ] && grep -q '^repo create ci-bot/spec-probe.*--private' "$str_calls" \
            && grep -q '^project create' "$str_calls"; then
            pass "$str_tier: create_repo=y kanban=y creates the repo and the board"
        else
            fail "$str_tier create_repo+kanban" "out=$(tail -c 300 "$WORK_DIR/$str_name.out")"
        fi
        E2E_SKELETON="$str_tier" E2E_LANGUAGE="$str_lang" run_ts_lib_with_gh_stub "$str_name-off" -- git_remote=y
        str_got="$WORK_DIR/$str_name-off-state/calls.log"
        if [ "$INT_RUN_RC" -eq 0 ] && [ -f "$str_got" ] && ! grep -qE '^(repo create|project create)' "$str_got"; then
            pass "$str_tier: omitting the remote keys keeps today's behaviour (no repo, no board)"
        else
            fail "$str_tier default" "out=$(tail -c 300 "$WORK_DIR/$str_name-off.out")"
        fi
    done
}

test_protect_branch_yes_reaches_every_newly_mapped_tier() {
    local str_tier str_name str_lang str_want str_prot
    for str_tier in api-service-native-db mvc-service-orm-db etcher-chromeos ventoy-usb; do
        str_name="prot-$str_tier"
        str_lang=python
        [ "$str_tier" != etcher-chromeos ] && [ "$str_tier" != ventoy-usb ] || str_lang=bash
        str_want='"required_approving_review_count":1'
        [ "$str_lang" = python ] || str_want='"required_approving_review_count":0'
        E2E_SKELETON="$str_tier" E2E_LANGUAGE="$str_lang" run_ts_lib_with_gh_stub "$str_name" -- \
            git_remote=y create_repo=y protect_branch=y human_reviewers=y
        str_prot="$(tr -d '\n ' <"$WORK_DIR/$str_name-state/protection.json" 2>/dev/null)"
        if [ "$INT_RUN_RC" -eq 0 ] && [[ "$str_prot" == *"$str_want"* ]]; then
            pass "$str_tier: protect_branch=y stays in step with the prompts (approvals follow human_reviewers)"
        else
            fail "$str_tier protect_branch" "protection=$str_prot out=$(tail -c 300 "$WORK_DIR/$str_name.out")"
        fi
    done
}

test_create_repo_n_never_calls_gh_repo_create() {
    run_ts_lib_with_gh_stub e2e-nocreate -- git_remote=y create_repo=n
    if [ "$INT_RUN_RC" -eq 0 ] && [ -d "$WORK_DIR/e2e-nocreate-root/spec-probe" ] \
        && ! grep -q '^repo create' "$WORK_DIR/e2e-nocreate-state/calls.log" 2>/dev/null \
        && [ "$(git -C "$WORK_DIR/e2e-nocreate-root/spec-probe" config remote.origin.url)" = https://github.com/ci-bot/spec-probe.git ]; then
        pass "git_remote=y with create_repo=n adds origin but never asks gh to create a repo"
    else
        fail "create_repo=n" "out=$(tail -c 300 "$WORK_DIR/e2e-nocreate.out")"
    fi
}

test_create_repo_preflight_stops_before_any_file_is_written() {
    local str_cause
    for str_cause in "STUB_AUTH=fail|gh CLI" "STUB_REPO_EXISTS=1|already exists" \
        "STUB_VIEW_ERROR=1|not a not-found error"; do
        run_ts_lib_with_gh_stub "pre-${str_cause%%=*}" "${str_cause%%|*}" -- git_remote=y create_repo=y
        local str_name="pre-${str_cause%%=*}"
        if [ "$INT_RUN_RC" -ne 0 ] && [ ! -e "$WORK_DIR/$str_name-root" ] && grep -q "${str_cause##*|}" "$WORK_DIR/$str_name.out" \
            && ! grep -q '^repo create' "$WORK_DIR/$str_name-state/calls.log"; then
            pass "preflight (${str_cause%%|*}) refuses naming the cause; nothing created, no repo create"
        else
            fail "preflight ${str_cause%%|*}" "out=$(tail -c 300 "$WORK_DIR/$str_name.out")"
        fi
    done
}

test_remote_key_validation_names_the_key() {
    local file str_orphan str_vis
    file="$(SPEC_LANGUAGE=typescript write_spec bad-vis ts-lib "project_root=$WORK_DIR/bad-vis-root" \
        git_remote=y create_repo=y repo_visibility=internal)"
    str_vis="$(run_blueprintx new --spec "$file")"
    file="$(SPEC_LANGUAGE=typescript write_spec orphan ts-lib "project_root=$WORK_DIR/orphan-root" \
        create_repo=y)"
    str_orphan="$(run_blueprintx new --spec "$file")"
    if [[ "$str_vis" == *"'repo_visibility' must be public or private, got 'internal'"* ]] \
        && [[ "$str_orphan" == *"'create_repo' is y but 'git_remote' is not"* ]] \
        && [ ! -e "$WORK_DIR/bad-vis-root" ] && [ ! -e "$WORK_DIR/orphan-root" ]; then
        pass "bad repo_visibility and create_repo without git_remote stop the run naming the key"
    else
        fail "remote validation" "vis: ${str_vis: -200} orphan: ${str_orphan: -200}"
    fi
}

test_dry_run_prints_the_remote_answers_and_creates_nothing() {
    local file out
    make_gh_stub
    file="$(SPEC_LANGUAGE=typescript write_spec dry-remote ts-lib "project_root=$WORK_DIR/dry-root" \
        git_remote=y create_repo=y repo_visibility=public protect_branch=y)"
    out="$(STUB_STATE="$WORK_DIR" PATH="$WORK_DIR/stubbin:$PATH" run_blueprintx new --spec "$file" --dry-run)"
    if [[ "$out" == *"repo_slug=ci-bot/spec-probe"* && "$out" == *"repo_visibility=public"* \
        && "$out" == *"protect_branch=y"* ]] && [ ! -e "$WORK_DIR/dry-root" ] \
        && [ ! -e "$WORK_DIR/calls.log" ]; then
        pass "--dry-run prints slug, visibility and protection, creates nothing and never calls gh"
    else
        fail "dry-run remote" "got: ${out: -400}"
    fi
}

etcher_stream() {
    local file
    file="$(SPEC_LANGUAGE=bash write_spec "etcher-$RANDOM" etcher-chromeos "$@")"
    bash -c 'source "$1/bin/lib/common.sh"; source "$1/bin/lib/spec.sh"
        spec_stdin_for_skeleton etcher-chromeos "$2"' _ "$REPO_ROOT" "$file" 2>&1 | paste -sd, -
}

test_etcher_chromeos_answer_stream_and_prompt_order() {
    local str_def str_full str_bad str_got
    str_def="$(etcher_stream)"
    str_full="$(etcher_stream default_os=fydeos review_bot_roster=y git_remote=y)"
    str_bad="$(etcher_stream default_os=windows)"
    str_got="$(sed -n '/^main() {/,/^}/p' "$REPO_ROOT/bin/scaffold/etcher_chromeos.sh" \
        | grep -E '^    (prompt_default_os|scaffold_prompt_review_bot_roster|prompt_git_remote_setup)( |$)' \
        | awk '{print $1}' | paste -sd' ' -)"
    if [ "$str_def" = "chromeos-flex,y,n" ] && [ "$str_full" = "fydeos,y,y,n" ] \
        && [[ "$str_bad" == *"'default_os' must be chromeos-flex or fydeos"* ]] \
        && [ "$str_got" = "prompt_default_os scaffold_prompt_review_bot_roster prompt_git_remote_setup" ]; then
        pass "etcher-chromeos stream: default_os, roster, git_remote, create_repo; bad default_os refused"
    else
        fail "etcher-chromeos stream" "default=$str_def full=$str_full bad=$str_bad main() asks: $str_got"
    fi
}

test_kanban_yes_keeps_branch_protection_aligned() {
    run_ts_lib_with_gh_stub e2e-kanban -- git_remote=y create_repo=y repo_visibility=public \
        kanban=y protect_branch=y human_reviewers=n
    if [ -e "$WORK_DIR/e2e-kanban-state/protection.json" ] \
        && [[ "$(tr -d '\n ' <"$WORK_DIR/e2e-kanban-state/protection.json")" == *'"required_approving_review_count":0'* ]]; then
        pass "kanban=y: the visibility sub-prompt is answered, so branch protection is still sent"
    else
        fail "kanban e2e" "out=$(tail -c 300 "$WORK_DIR/e2e-kanban.out")"
    fi
}

test_kanban_lookup_skip_keeps_branch_protection_aligned() {
    local str_mode str_name
    for str_mode in fail exists; do
        str_name="e2e-kanban-$str_mode"
        STUB_PROJECT="$str_mode" run_ts_lib_with_gh_stub "$str_name" -- git_remote=y create_repo=y \
            repo_visibility=public kanban=y kanban_visibility=private protect_branch=y human_reviewers=n
        if [ "$str_mode" = fail ]; then
            if [ ! -e "$WORK_DIR/$str_name-state/protection.json" ] && grep -q 'GitHub step failed: list kanban boards' "$WORK_DIR/$str_name.out"; then
                pass "kanban lookup (fail): a failed board lookup stops the scaffold before protection (blueprintx#998)"
            else
                fail "kanban lookup fail" "out=$(tail -c 300 "$WORK_DIR/$str_name.out")"
            fi
        elif [ -e "$WORK_DIR/$str_name-state/protection.json" ]; then
            pass "kanban lookup ($str_mode): the visibility answer is consumed, so protection is still sent"
        else
            fail "kanban lookup $str_mode" "out=$(tail -c 300 "$WORK_DIR/$str_name.out")"
        fi
    done
}

test_kanban_visibility_dry_run_and_bad_value() {
    local file out str_bad
    file="$(SPEC_LANGUAGE=typescript write_spec kv-dry ts-lib "project_root=$WORK_DIR/kv-root" \
        git_remote=y create_repo=y kanban=y kanban_visibility=private)"
    make_gh_stub
    out="$(STUB_STATE="$WORK_DIR" PATH="$WORK_DIR/stubbin:$PATH" run_blueprintx new --spec "$file" --dry-run)"
    file="$(SPEC_LANGUAGE=typescript write_spec kv-bad ts-lib "project_root=$WORK_DIR/kv-bad-root" \
        git_remote=y create_repo=y kanban=y kanban_visibility=internal)"
    str_bad="$(run_blueprintx new --spec "$file")"
    if [[ "$out" == *"kanban_visibility=private"* ]] \
        && [[ "$str_bad" == *"'kanban_visibility' must be repo, public or private, got 'internal'"* ]]; then
        pass "kanban_visibility: --dry-run prints it when kanban=y; an unknown value names the key"
    else
        fail "kanban_visibility" "dry=${out: -200} bad=${str_bad: -200}"
    fi
}

ventoy_stream() {
    local file
    file="$(SPEC_LANGUAGE=bash write_spec "ventoy-$RANDOM" ventoy-usb "$@")"
    bash -c 'source "$1/bin/lib/common.sh"; source "$1/bin/lib/spec.sh"
        spec_stdin_for_skeleton ventoy-usb "$2"' _ "$REPO_ROOT" "$file" 2>&1 | paste -sd, -
}

test_ventoy_usb_answer_stream_order() {
    local str_def str_full str_remote str_bad
    str_def="$(ventoy_stream)"
    str_remote="$(ventoy_stream git_remote=y)"
    str_full="$(ventoy_stream include_windows=n include_android=no persistence_size_mb=2048 \
        review_bot_roster=y git_remote=y create_repo=y)"
    str_bad="$(ventoy_stream persistence_size_mb=1500)"
    if [ "$str_def" = "y,y,4096,y,n" ] && [ "$str_remote" = "y,y,4096,y,y,n" ] \
        && [ "$str_full" = "n,n,2048,y,y,y,2,n,n" ] \
        && [ "$(ventoy_stream git_remote=y create_repo=y repo_visibility=public kanban=y kanban_visibility=public \
            protect_branch=n)" = "y,y,4096,y,y,y,1,y,2,n" ] \
        && [[ "$str_bad" == *"'persistence_size_mb' must be a multiple of 1024"* ]]; then
        pass "ventoy-usb stream: windows, android, size, roster, git_remote, create_repo; bad size refused"
    else
        fail "ventoy-usb stream" "default=$str_def remote=$str_remote full=$str_full bad=$str_bad"
    fi
}

test_ventoy_usb_scaffold_asks_the_prompts_the_stream_assumes() {
    local str_got
    str_got="$(sed -n '/^main() {/,/^}/p' "$REPO_ROOT/bin/scaffold/ventoy_usb.sh" \
        | grep -E '^    (prompt_[a-z_]+|scaffold_prompt_review_bot_roster)( |$)' \
        | awk '{print $1}' | paste -sd' ' -)"
    if [ "$str_got" = "prompt_ventoy_options scaffold_prompt_review_bot_roster prompt_git_remote_setup" ]; then
        pass "ventoy_usb.sh main() asks options, roster, git remote in the order the stream is built for"
    else
        fail "ventoy-usb prompt order" "main() asks: $str_got"
    fi
}

test_ventoy_usb_bad_persistence_size_stops_before_anything_is_created() {
    local file root out int_rc
    root="$WORK_DIR/bad-size-root"
    file="$(SPEC_LANGUAGE=bash write_spec bad-size ventoy-usb "project_root=$root" "persistence_size_mb=1500")"
    out="$(run_blueprintx new --spec "$file")"
    int_rc=$?
    if [ "$int_rc" -ne 0 ] && [[ "$out" == *"'persistence_size_mb' must be a multiple of 1024"* && ! -e "$root" ]]; then
        pass "a persistence_size_mb that is not a multiple of 1024 refuses the run and creates nothing"
    else
        fail "ventoy-usb bad size" "rc=$int_rc, root exists or message missing: ${out: -300}"
    fi
}

test_ventoy_usb_spec_reaches_the_generated_conf() {
    local file out str_temp str_got
    file="$(SPEC_LANGUAGE=bash write_spec ventoy-conf ventoy-usb include_windows=n include_android=n persistence_size_mb=2048)"
    out="$(run_blueprintx new --spec "$file" --dev)"
    str_temp="$(sed -n 's/.*using temp root \(.*\)$/\1/p' <<<"$out" | sed 's/\x1b\[[0-9;]*m//g' | tail -1)"
    str_got="$(paste -sd' ' "$str_temp/spec-probe/ventoy-usb.conf" 2>/dev/null)"
    if [ "$str_got" = "INCLUDE_WINDOWS=n INCLUDE_ANDROID=n PERSISTENCE_SIZE_MB=2048" ]; then
        pass "ventoy-usb spec answers render into the generated ventoy-usb.conf"
    else
        fail "ventoy-usb conf pass-through" "generated ventoy-usb.conf: '$str_got' ${out: -300}"
    fi
}

test_project_root_tilde_expands_to_home() {
    local file out int_rc str_home="$WORK_DIR/tilde-home"
    mkdir -p "$str_home" "$WORK_DIR/tilde-cwd"
    file="$(write_spec tilde-root lib-minimal "project_root=~/tilde-x")"
    out="$(cd "$WORK_DIR/tilde-cwd" && HOME="$str_home" TMPDIR="$WORK_DIR" \
        bash "$REPO_ROOT/bin/blueprintx.sh" new --spec "$file" 2>&1 </dev/null)"
    int_rc=$?
    if [ "$int_rc" -eq 0 ] && [ -d "$str_home/tilde-x/spec-probe" ] && [ ! -e "$WORK_DIR/tilde-cwd/~" ]; then
        pass "a leading ~ in project_root expands to \$HOME and no literal '~' directory is made"
    else
        fail "project_root tilde" "rc=$int_rc, literal-tilde=$([ -e "$WORK_DIR/tilde-cwd/~" ] && echo yes || echo no): ${out: -300}"
    fi
}

test_project_root_naming_the_project_is_refused() {
    local file root out int_rc
    root="$WORK_DIR/nested-root/spec-probe"
    file="$(write_spec nested-root lib-minimal "project_root=$root")"
    out="$(run_blueprintx new --spec "$file")"
    int_rc=$?
    if [ "$int_rc" -ne 0 ] && [[ "$out" == *"'project_root'"*"parent directory"* && ! -e "$root" ]]; then
        pass "a project_root whose last component is the project name is refused, naming the key"
    else
        fail "project_root is project dir" "rc=$int_rc, root exists or message missing: ${out: -300}"
    fi
}

test_project_root_alternate_spellings_of_the_project_dir_are_refused() {
    local file root out int_rc
    root="$WORK_DIR/spelling-root/spec-probe"
    mkdir -p "$root"
    file="$(write_spec spelling-root lib-minimal "project_root=$root/./")"
    out="$(run_blueprintx new --spec "$file")"
    int_rc=$?
    if [ "$int_rc" -ne 0 ] && [[ "$out" == *"'project_root'"*"parent directory"* && ! -e "$root/spec-probe" ]]; then
        pass "a project_root spelled with a trailing /./ is still refused when it is the project dir"
    else
        fail "project_root alternate spelling" "rc=$int_rc, nested dir exists or message missing: ${out: -300}"
    fi
}

test_project_root_alternate_spellings_are_refused_when_the_dir_does_not_exist() {
    local file root out int_rc
    root="$WORK_DIR/spelling-missing/spec-probe"
    file="$(write_spec spelling-missing lib-minimal "project_root=$root/.")"
    out="$(run_blueprintx new --spec "$file")"
    int_rc=$?
    if [ "$int_rc" -ne 0 ] && [[ "$out" == *"'project_root'"*"parent directory"* && ! -e "$root" ]]; then
        pass "a trailing /. on a project_root that does not exist yet is refused too"
    else
        fail "project_root alternate spelling, missing dir" "rc=$int_rc, dir created or message missing: ${out: -300}"
    fi
}

test_default_project_root_inside_a_dir_named_like_the_project_is_allowed() {
    local file out int_rc cwd="$WORK_DIR/default-cwd/spec-probe"
    mkdir -p "$cwd"
    file="$(write_spec default-root lib-minimal)"
    out="$(cd "$cwd" && TMPDIR="$WORK_DIR" bash "$REPO_ROOT/bin/blueprintx.sh" new --spec "$file" 2>&1 </dev/null)"
    int_rc=$?
    if [ "$int_rc" -eq 0 ] && [ -d "$cwd/spec-probe" ] && [[ "$out" != *"'project_root'"* ]]; then
        pass "an unset project_root defaults to \$PWD without the project-name refusal, even inside a dir named like the project"
    else
        fail "default project_root" "rc=$int_rc: ${out: -300}"
    fi
}

test_explicit_empty_project_root_defaults_to_pwd() {
    local file out int_rc cwd="$WORK_DIR/empty-root-cwd"
    mkdir -p "$cwd"
    file="$(write_spec empty-root lib-minimal "project_root=")"
    out="$(cd "$cwd" && TMPDIR="$WORK_DIR" bash "$REPO_ROOT/bin/blueprintx.sh" new --spec "$file" 2>&1 </dev/null)"
    int_rc=$?
    if [ "$int_rc" -eq 0 ] && [ -d "$cwd/spec-probe" ]; then
        pass "an explicit empty project_root behaves as unset and scaffolds under \$PWD"
    else
        fail "empty project_root" "rc=$int_rc: ${out: -300}"
    fi
}

test_an_undefined_test_name_fails_the_runner() {
    local file="$WORK_DIR/undefined-probe.sh" out int_rc
    { sed '/^main$/d' "${BASH_SOURCE[0]}"
        printf 'main() { test_no_such_test_probe; [ "$int_failures" -eq 0 ]; }\nmain\n'
    } >"$file"
    out="$(bash "$file" 2>&1)"
    int_rc=$?
    if [ "$int_rc" -ne 0 ] && [[ "$out" == *"FAIL (undefined test): test_no_such_test_probe"* ]]; then
        pass "a main() entry naming an undefined test fails the runner instead of exiting 0"
    else
        fail "undefined test guard" "rc=$int_rc out: ${out: -300}"
    fi
}

test_a_missing_tool_is_not_reported_as_an_undefined_test() {
    local file="$WORK_DIR/missing-tool-probe.sh" out
    { sed '/^main$/d' "${BASH_SOURCE[0]}"
        printf 'main() { tool_no_such_probe; echo rc=$?; }\nmain\n'
    } >"$file"
    out="$(bash "$file" 2>&1)"
    if [[ "$out" == *"tool_no_such_probe: command not found"* && "$out" == *"rc=127"* && "$out" != *"undefined test"* ]]; then
        pass "a missing non-test command returns 127 and is not reported as an undefined test"
    else
        fail "missing tool report" "out: ${out: -300}"
    fi
}

test_first_commit_works_without_a_git_identity() {
    local file out int_rc str_home="$WORK_DIR/empty-home"
    mkdir -p "$str_home"
    file="$(write_spec no-identity lib-minimal "project_root=$WORK_DIR/proot-noid")"
    out="$(cd "$WORK_DIR" && env -u GIT_AUTHOR_NAME -u GIT_AUTHOR_EMAIL -u GIT_COMMITTER_NAME \
        -u GIT_COMMITTER_EMAIL -u XDG_CONFIG_HOME -u EMAIL HOME="$str_home" GIT_CONFIG_GLOBAL="$str_home/.gitconfig" GIT_CONFIG_NOSYSTEM=1 TMPDIR="$WORK_DIR" \
        bash "$REPO_ROOT/bin/blueprintx.sh" new --spec "$file" --dev 2>&1 </dev/null)"
    int_rc=$?
    if [ "$int_rc" -eq 0 ] && [[ "$out" == *"No git identity set"* ]] \
        && [ ! -e "$str_home/.gitconfig" ]; then
        pass "first commit succeeds with no git identity and writes no config"
    else
        fail "no git identity" "$(tail -3 <<<"$out") rc=$int_rc gitconfig-written=$([ -e "$str_home/.gitconfig" ] && echo yes || echo no)"
    fi
}

run_answer_stream_tests() {
    test_ventoy_usb_answer_stream_order
    test_ventoy_usb_scaffold_asks_the_prompts_the_stream_assumes
    test_ventoy_usb_bad_persistence_size_stops_before_anything_is_created
    test_ventoy_usb_spec_reaches_the_generated_conf
    test_etcher_chromeos_answer_stream_and_prompt_order
    test_an_undefined_test_name_fails_the_runner
    test_a_missing_tool_is_not_reported_as_an_undefined_test
    test_ts_lib_answer_stream_order
    test_multi_pipeline_env_drops_the_pipeline_intent_answer
    test_ts_lib_scaffold_asks_the_prompts_the_stream_assumes
    test_ts_lib_remote_keys_defaults
}

main() {
    test_marker_step_uses_the_gates_page_set
    test_marker_step_warns_when_the_gate_cannot_list_pages
    test_marker_warning_names_the_real_gates_stdout_error
    run_answer_stream_tests
    test_create_repo_runs_gh_with_the_chosen_visibility_and_protection
    test_kanban_yes_keeps_branch_protection_aligned
    test_kanban_lookup_skip_keeps_branch_protection_aligned
    test_kanban_visibility_dry_run_and_bad_value
    test_create_repo_and_kanban_reach_every_tier_sourcing_the_shared_remote_helpers
    test_protect_branch_yes_reaches_every_newly_mapped_tier
    test_create_repo_n_never_calls_gh_repo_create
    test_create_repo_preflight_stops_before_any_file_is_written
    test_remote_key_validation_names_the_key
    test_dry_run_prints_the_remote_answers_and_creates_nothing
    test_spec_yn_accepts_the_documented_forms
    test_spec_yn_rejects_a_typo_naming_the_key
    test_validate_answers_reports_every_bad_key
    test_bad_yn_stops_before_anything_is_created
    test_unmapped_skeleton_is_refused_before_creating_anything
    test_project_root_tilde_expands_to_home
    test_project_root_naming_the_project_is_refused
    test_project_root_alternate_spellings_of_the_project_dir_are_refused
    test_project_root_alternate_spellings_are_refused_when_the_dir_does_not_exist
    test_default_project_root_inside_a_dir_named_like_the_project_is_allowed
    test_explicit_empty_project_root_defaults_to_pwd
    test_api_service_asks_the_same_prompts_as_the_ddd_tiers
    test_api_service_storage_answer_reaches_the_storage_prompt
    test_dev_clean_uses_a_temp_root_and_removes_it
    test_dev_without_clean_preserves_the_temp_root
    test_first_commit_works_without_a_git_identity
    test_spec_values_are_trimmed_so_a_crlf_spec_works
    test_yn_keys_read_by_callers_match_the_key_map
    test_skeleton_match_is_exact
    test_every_python_tier_has_a_prompt_map
    test_a_failed_answer_stream_stops_the_scaffold_flow
    test_bad_docs_locale_stops_before_anything_is_created
    test_docs_locale_reaches_the_scaffold
    test_zero_dependency_reaches_the_scaffold
    test_pt_br_scaffold_ships_translated_pages_and_passes_its_own_gate
    test_en_scaffold_leaves_pages_unmarked_and_passes_its_own_gate
    test_absent_docs_locale_is_refused_on_an_mkdocs_skeleton
    test_absent_docs_locale_is_refused_on_every_python_tier
    test_absent_docs_locale_is_accepted_on_a_skeleton_without_mkdocs
    if [ "$int_failures" -eq 0 ]; then
        echo "All --spec regression tests passed."
        exit 0
    fi
    echo "$int_failures --spec regression test(s) FAILED."
    exit 1
}

main
