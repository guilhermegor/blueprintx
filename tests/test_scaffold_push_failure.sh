#!/bin/bash
# End-to-end `new --spec` runs where the first push after `gh repo create` fails (blueprintx#1415).

set -uo pipefail
while IFS= read -r str_var; do unset "$str_var"; done < <(compgen -e | grep '^GIT_')

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
WORK_DIR="$(mktemp -d)"
trap 'rm -rf "$WORK_DIR"' EXIT
int_failures=0

make_stubs() {
    mkdir -p "$WORK_DIR/bin"
    cat >"$WORK_DIR/bin/gh" <<'STUB'
#!/bin/bash
case "$1 $2" in
"repo view") echo "Could not resolve to a Repository" >&2; exit 1 ;;
"api graphql") case "$*" in *rateLimit*) echo "5000 2099-01-01T00:00:00Z" ;; esac ;;
"api user") echo octo ;;
"api repos/"*) echo true ;;
"secret set") cat >/dev/null ;;
esac
exit 0
STUB
    printf '#!/bin/bash\nexit 0\n' >"$WORK_DIR/bin/poetry"
    chmod +x "$WORK_DIR/bin/gh" "$WORK_DIR/bin/poetry"
    printf '[user]\n\tname = T\n\temail = t@example.com\n' >"$WORK_DIR/gitconfig"
}

# GIT_SSH_COMMAND=false makes every push to git@github.com fail without touching the network.
run_spec() {
    local str_name="$1" str_skeleton="$2" str_language="$3" str_remote="$4"
    cat >"$WORK_DIR/$str_name.spec" <<SPEC
project_name=$str_name
language=$str_language
skeleton=$str_skeleton
docs_locale=en
github_username=octo
project_root=$WORK_DIR/out
git_remote=$str_remote
create_repo=$str_remote
SPEC
    env PATH="$WORK_DIR/bin:$PATH" GIT_SSH_COMMAND=false GIT_CONFIG_NOSYSTEM=1 \
        GIT_CONFIG_GLOBAL="$WORK_DIR/gitconfig" GITGUARDIAN_API_KEY= GH_PAT_REVIEW_TRIGGER= \
        bash "$REPO_ROOT/bin/blueprintx.sh" new --spec "$WORK_DIR/$str_name.spec" \
        </dev/null >"$WORK_DIR/$str_name.out" 2>&1
}

check() {
    if [ "$2" = "$3" ]; then
        echo "PASS: $1"
    else
        echo "FAIL: $1 (want '$2', got '$3')"
        int_failures=$((int_failures + 1))
    fi
}

has() {
    if grep -qF -- "$2" "$1"; then echo yes; else echo no; fi
}

# lib-minimal calls the remote prompt under `|| true`, etcher-chromeos under `if`.
test_failed_push_stops_the_run() {
    local str_name="$1" str_skeleton="$2" str_language="$3" rc out proj
    run_spec "$str_name" "$str_skeleton" "$str_language" y
    rc=$?
    out="$WORK_DIR/$str_name.out" proj="$WORK_DIR/out/$str_name"
    check "$str_skeleton: a failed push exits non-zero" yes "$([ "$rc" -ne 0 ] && echo yes || echo no)"
    check "$str_skeleton: .github survives" yes "$([ -d "$proj/.github" ] && echo yes || echo no)"
    check "$str_skeleton: offline mode is not applied" no "$(has "$out" 'switching to offline mode')"
    check "$str_skeleton: no success is reported" no "$(has "$out" 'scaffold complete')"
    check "$str_skeleton: the message names the repo" yes "$(has "$out" 'octo/'"$str_name"' exists on GitHub')"
    check "$str_skeleton: the message says how to push" yes "$(has "$out" 'push -u origin HEAD:main')"
}

test_no_remote_still_goes_offline() {
    local rc proj="$WORK_DIR/out/local_only"
    run_spec local_only lib-minimal python n
    rc=$?
    check "no remote asked: exit 0" 0 "$rc"
    check "no remote asked: offline mode applied" yes "$(has "$WORK_DIR/local_only.out" 'switching to offline mode')"
    check "no remote asked: .github removed" no "$([ -d "$proj/.github" ] && echo yes || echo no)"
}

make_stubs
test_failed_push_stops_the_run lib_demo lib-minimal python
test_failed_push_stops_the_run etcher_demo etcher-chromeos bash
test_no_remote_still_goes_offline

[ "$int_failures" -eq 0 ] || { echo "$int_failures failure(s)"; exit 1; }
echo "all passed"
