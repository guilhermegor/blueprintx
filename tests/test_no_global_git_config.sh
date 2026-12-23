#!/usr/bin/env bash

set -euo pipefail
while IFS= read -r str_var; do unset "$str_var"; done < <(compgen -e | grep '^GIT_')

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SELF="tests/test_no_global_git_config.sh"
WORK_DIR="$(mktemp -d)"
trap 'rm -rf "$WORK_DIR"' EXIT
int_failures=0

global_writes() {
    awk '
        FNR == 1 { int_safe = 0 }
        /^[[:space:]]*#/ { next }
        /^[[:space:]]*export[[:space:]](.*[[:space:]])?(HOME|GIT_CONFIG_GLOBAL)=/ { int_safe = 1 }
        int_safe || /(^|[[:space:]])(HOME|GIT_CONFIG_GLOBAL)=[^;&|]*git[[:space:]]+config/ { next }
        {
            str_rest = $0
            while (match(str_rest, /git([[:space:]]+-C[[:space:]]+[^[:space:]]+)?[[:space:]]+config([[:space:]]+(set|unset|get|list|rename-section|remove-section|edit))?([[:space:]]+-[^[:space:]]+)*[[:space:]]+--global/)) {
                str_cmd = substr(str_rest, RSTART, RLENGTH)
                str_rest = substr(str_rest, RSTART + RLENGTH)
                str_args = str_rest
                while (match(str_args, /^[[:space:]]+-[^[:space:]]+/)) {
                    str_cmd = str_cmd substr(str_args, 1, RLENGTH)
                    str_args = substr(str_args, RLENGTH + 1)
                }
                if (str_cmd ~ /--(get|list)|config[[:space:]]+(get|list)[[:space:]]/ || str_args ~ /^[[:space:]]+(get|list)([[:space:]]|$)/) continue
                int_write = str_cmd ~ /--(add|unset|replace-all|rename-section|remove-section|edit)/ \
                    || str_cmd ~ /config[[:space:]]+(set|unset|rename-section|remove-section|edit)[[:space:]]/ \
                    || str_args ~ /^[[:space:]]+(set|unset|rename-section|remove-section|edit)([[:space:]]|$)/
                if (!int_write && match(str_args, /^[[:space:]]+[^[:space:]|;&<>)]+[[:space:]]+/))
                    int_write = substr(str_args, RLENGTH + 1) !~ /^($|[0-9]*[<>]|[|;&#)])/
                if (int_write) { print FILENAME ":" FNR ": " $0; break }
            }
        }
    ' "$@"
}

expect() {
    local str_want="$1" str_got=quiet
    printf '%s\n' "${@:2}" >"$WORK_DIR/fixture.sh"
    [ -z "$(global_writes "$WORK_DIR/fixture.sh")" ] || str_got=flagged
    if [ "$str_got" = "$str_want" ]; then
        echo "PASS: $str_want: ${*:2}"
    else
        echo "FAIL: want $str_want, got $str_got: ${*:2}"
        int_failures=$((int_failures + 1))
    fi
}

expect flagged 'git config --global user.name "ci-bot"'
expect flagged 'git config --global user.email >/dev/null 2>&1 || git config --global user.email "a@b.c"'
expect flagged 'git config --global gc.auto 0'
expect flagged 'git config --global --add safe.directory /srv/x'
expect flagged 'git -C "$dir" config --global --unset user.name'
expect flagged 'git config set --global user.name x'
expect flagged 'git config unset --global user.name'

expect quiet 'git config --global user.name >/dev/null 2>&1'
expect quiet 'str_email="$(git config --global user.email)"'
expect quiet 'git config --global --get user.email || true'
expect quiet 'git config get --global user.name'
expect quiet 'echo "Set yours: git config --global user.name/user.email" >&2'
expect quiet '# git config --global user.name x'
expect quiet 'HOME="$tmp" git config --global user.name t'
expect quiet 'GIT_CONFIG_GLOBAL="$tmp/c" git config --global user.name t'
expect quiet 'export GIT_CONFIG_GLOBAL="$tmp/c"' 'git config --global user.name t'

list_scripts=()
while IFS= read -r str_path; do
    [ "$str_path" = "$SELF" ] || list_scripts+=("$str_path")
done < <(git -C "$REPO_ROOT" ls-files 'bin/*.sh' 'tests/*.sh')
[ "${#list_scripts[@]}" -gt 0 ] || { echo "ERROR: no tracked scripts found, nothing was checked" >&2; exit 1; }

str_found="$(cd "$REPO_ROOT" && global_writes "${list_scripts[@]}")"
if [ -n "$str_found" ]; then
    echo "FAIL: global git config written outside a throwaway HOME or GIT_CONFIG_GLOBAL:"
    echo "$str_found"
    echo "Export GIT_AUTHOR_NAME, GIT_AUTHOR_EMAIL, GIT_COMMITTER_NAME and GIT_COMMITTER_EMAIL instead."
    int_failures=$((int_failures + 1))
else
    echo "PASS: ${#list_scripts[@]} tracked scripts leave the global git config alone"
fi

[ "$int_failures" -eq 0 ] || { echo "$int_failures failure(s)" >&2; exit 1; }
