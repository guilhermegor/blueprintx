#!/bin/bash

set -uo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
source "$REPO_ROOT/bin/lib/spec.sh"
WORK_DIR="$(mktemp -d)"
trap 'rm -rf "$WORK_DIR"' EXIT
int_failures=0

while IFS= read -r str_var; do unset "$str_var"; done < <(compgen -e | grep '^GIT_')
export GIT_AUTHOR_NAME=ci-bot GIT_COMMITTER_NAME=ci-bot
export GIT_AUTHOR_EMAIL=ci-bot@example.com GIT_COMMITTER_EMAIL=ci-bot@example.com

RE_GENERATED_ONLY='^(LICENSE|README\.md|AGENTS\.md|Makefile|pyproject\.toml|poetry\.lock|package\.json|mkdocs\.yml|docusaurus\.config\.js|ventoy-usb\.conf|comment_budget_baseline\.txt|\.blueprintx-provenance\.yaml|poe_tasks\.offline\.toml|bin/git_diff_(apply|check|export)\.sh|bin/project|tests/cli\.bats|tests/helpers/common\.bash|SECURITY\.md|src/project/(_internal/(config/)?)?__init__\.py|tests/unit/test_(main|typing|public_signatures)\.py|docs/(index|usage|contributing|examples|faq)\.md)$|(^|/)\.(keep|gitkeep)$'
RE_LISTED_ONLY='^(\.github/.*|bin/(check_pr_policy|close_linked_issues|delete_closed_pr_branch|dependabot_auto_merge)\.sh|\.review-bots\.yaml)$'

pass() { echo "ok: $1"; }
fail() {
	echo "FAIL ($1): $2"
	int_failures=$((int_failures + 1))
}

run_list() {
	local str_scaffold="$1" str_key="${2:-}"
	shift 2
	(
		cd "$WORK_DIR/cwd" || exit 1
		export HOME="$WORK_DIR/home"
		export GITGUARDIAN_API_KEY=$str_key
		bash "$REPO_ROOT/$str_scaffold" --list-copies "$@" </dev/null
	)
}

scaffold_for_real() {
	local str_name="$1" str_scaffold="$2" str_work="$3"
	if spec_skeleton_supported "$str_name"; then
		spec_stdin_for_skeleton "$str_name" "" \
			| BLUEPRINTX_STDIN_ANSWERS=1 GITHUB_USERNAME=ci-bot bash "$REPO_ROOT/$str_scaffold" \
				"$str_work" project "CI list-copies oracle" "0.0.1" >/dev/null 2>&1
	else
		GITHUB_USERNAME=ci-bot bash "$REPO_ROOT/$str_scaffold" \
			"$str_work" project "CI list-copies oracle" "0.0.1" \
			< <(printf '\n%.0s' {1..100}) >/dev/null 2>&1
	fi
}

diff_against_real() {
	local str_out="$1" str_project="$2"
	{
		(cd "$str_project" && find . -path ./.git -prune -o -type f -print | sed 's#^\./##') | sed 's/^/G\t/'
		awk -F'\t' '$1 == "COPY" && $2 == "file" { print "F\t" $4 } $1 == "COPY" && $2 == "dir" && $4 != "" { print "D\t" $4 } $1 == "RM" { print "R\t" $2 }' <<<"$str_out"
	} | RE_GEN="$RE_GENERATED_ONLY" RE_LIST="$RE_LISTED_ONLY" awk -F'\t' '
		$1 == "G" { gen[$2] = 1 }
		$1 == "F" { file[$2] = 1 }
		$1 == "D" { sub("/$", "", $2); dir[$2] = 1 }
		$1 == "R" { rm[$2] = 1 }
		END {
			for (f in rm) delete file[f]
			for (g in gen) {
				if (g in file || g ~ ENVIRON["RE_GEN"]) continue
				covered = 0
				for (d in dir) if (index(g, d "/") == 1) covered = 1
				if (!covered) print "generated but not listed: " g
			}
			for (f in file)
				if (!(f in gen) && f !~ ENVIRON["RE_LIST"]) print "listed but not generated: " f
		}' | sort
}

check_scaffold() {
	local str_name="$1" str_scaffold="$2"
	local str_out str_keyed str_diff str_work
	rm -rf "${WORK_DIR:?}/cwd" "${WORK_DIR:?}/home"
	mkdir -p "$WORK_DIR/cwd" "$WORK_DIR/home"

	if ! str_out="$(run_list "$str_scaffold" "" 2>&1)"; then
		fail "$str_name" "--list-copies exited non-zero: $str_out"
		return
	fi
	[[ -n "$str_out" ]] || { fail "$str_name" "empty output"; return; }

	if [[ -n "$(find "$WORK_DIR/cwd" "$WORK_DIR/home" -mindepth 1 -print -quit)" ]]; then
		fail "$str_name" "wrote files into cwd or HOME"
		return
	fi

	str_keyed="$(run_list "$str_scaffold" sentinel-key 2>&1)"
	[[ "$str_out" == "$str_keyed" ]] || { fail "$str_name" "output depends on the API key"; return; }

	if ! run_list "$str_scaffold" "" --roster false | STR_NAME="$str_name" awk -F'\t' '
		$1 == "COPY" && $2 == "file" && $4 ~ /(^|\/)\.review-bots\.yaml$/ { last = $3 }
		$1 == "COPY" && $2 == "dir" && $4 ~ /^\.github\/?$/ { last = "dir" }
		$1 == "RM" && $2 ~ /\.review-bots\.yaml$/ { rm = 1 }
		END { exit ((last != "templates/common/review-bots-optout.yaml" && ENVIRON["STR_NAME"] != "bash-cli") || rm) }'; then
		fail "$str_name" "--roster false delivers a real roster or removes it instead of shipping adopted: false"
		return
	fi

	str_work="$(mktemp -d)"
	if ! scaffold_for_real "$str_name" "$str_scaffold" "$str_work"; then
		fail "$str_name" "the real scaffold failed"
		rm -rf "$str_work"
		return
	fi
	str_diff="$(diff_against_real "$str_out" "$str_work/project")"
	if grep -qx 'language=python' "$REPO_ROOT/templates/$str_name/skeleton.meta" \
		&& { [[ -e "$str_work/project/coverage.svg" ]] || ! grep -qx 'coverage.svg' "$str_work/project/.gitignore"; }; then
		fail "$str_name" "python scaffold must not ship coverage.svg and must gitignore it (blueprintx#949)"
		rm -rf "$str_work"
		return
	fi
	rm -rf "$str_work"
	[[ -z "$str_diff" ]] || { fail "$str_name" "--list-copies drifted from the real scaffold:"$'\n'"$str_diff"; return; }
	pass "$str_name"
}

for str_meta in "$REPO_ROOT"/templates/*/skeleton.meta; do
	str_scaffold="$(grep '^scaffold=' "$str_meta" | cut -d= -f2-)"
	check_scaffold "$(basename "$(dirname "$str_meta")")" "$str_scaffold"
done

for str_scaffold in bin/scaffold/ts_lib.sh bin/scaffold/python_lib_minimal.sh; do
	if run_list "$str_scaffold" "" --roster maybe >/dev/null 2>&1; then
		fail "roster-validation" "$str_scaffold accepted --roster maybe"
	else
		pass "roster-validation: $str_scaffold"
	fi
done

expect_listed() {
	local str_name="$1" str_want="$2" str_out="$3"
	if grep -qF -- "$str_want" <<<"$str_out"; then
		pass "$str_name"
	else
		fail "$str_name" "--list-copies did not print: $str_want"
	fi
}

for str_scaffold in "$REPO_ROOT"/bin/scaffold/python_*.sh; do
	str_rel="${str_scaffold#"$REPO_ROOT"/}"
	str_out="$(SCAFFOLD_LIST_OFFLINE=true run_list "$str_rel" "" 2>&1)"
	expect_listed "offline-copies: $str_rel" $'\ttemplates/common/poe_tasks.offline.toml\t' "$str_out"
done

for str_scaffold in bin/scaffold/python_mvc_service.sh bin/scaffold/python_mvc_service_orm.sh; do
	str_out="$(run_list "$str_scaffold" "" 2>&1)"
	expect_listed "rewrite: $str_scaffold" $'SED\tsrc/utils/typing\ts|chassis\\.typing|utils.typing|g' "$str_out"
	expect_listed "append: $str_scaffold" $'APPEND\ttemplates/python-common/ruff/mvc-service.toml\truff.toml' "$str_out"
done

for str_util in dates zip_extractor; do
	for str_scaffold in "$REPO_ROOT"/bin/scaffold/python_*.sh; do
		str_mut="$WORK_DIR/mut"
		rm -rf "$str_mut"
		mkdir -p "$str_mut"
		cp "$REPO_ROOT"/bin/scaffold/python_*.sh "$str_mut/"
		sed -i -E "/(utils|modules)=\\(/,/\\)/ s/\\b${str_util}(\\.py)?\\b//" "$str_mut/$(basename "$str_scaffold")"
		int_rc=0
		str_gate="$(python3 "$REPO_ROOT/bin/ci/check_test_copy_lists.py" "$str_mut" 2>&1)" || int_rc=$?
		if ((int_rc != 0)) && grep -q "$(basename "$str_scaffold"): no longer ships ${str_util}.py" <<<"$str_gate"; then
			pass "required-util: dropping $str_util from $(basename "$str_scaffold") is caught"
		else
			fail "required-util" "dropping $str_util from $(basename "$str_scaffold") was not caught"
		fi
	done
done

str_mut="$WORK_DIR/mut_comment"
rm -rf "$str_mut"
mkdir -p "$str_mut"
cp "$REPO_ROOT"/bin/scaffold/python_*.sh "$str_mut/"
sed -i -E "/modules=\\(/,/\\)/ s/\\bdates(\\.py)?\\b/# dates.py/" "$str_mut/python_lib_minimal.sh"
int_rc=0
str_gate="$(python3 "$REPO_ROOT/bin/ci/check_test_copy_lists.py" "$str_mut" 2>&1)" || int_rc=$?
if ((int_rc != 0)) && grep -q "python_lib_minimal.sh: no longer ships dates.py" <<<"$str_gate"; then
	pass "required-util: commenting dates out of an array is caught"
else
	fail "required-util" "a commented-out dates entry was not caught"
fi

for str_scaffold in python_api_service.sh python_ddd_service.sh; do
	str_mut="$WORK_DIR/mut_tier_tests"
	rm -rf "$str_mut"
	mkdir -p "$str_mut"
	cp "$REPO_ROOT"/bin/scaffold/python_*.sh "$str_mut/"
	sed -i '/scaffold_copy_tier_tests/d' "$str_mut/$str_scaffold"
	int_rc=0
	str_gate="$(python3 "$REPO_ROOT/bin/ci/check_test_copy_lists.py" "$str_mut" 2>&1)" || int_rc=$?
	if ((int_rc != 0)) && grep -q "$str_scaffold: never copies templates/.*/tests/ — test_db_schema_atomic_update.py" <<<"$str_gate"; then
		pass "tier-tests: dropping the tier test copy from $str_scaffold is caught"
	else
		fail "tier-tests" "dropping the tier test copy from $str_scaffold was not caught"
	fi
done

for str_scaffold in python_api_service.sh python_ddd_service.sh python_ddd_service_orm.sh \
	python_mvc_service.sh python_mvc_service_orm.sh; do
	str_mut="$WORK_DIR/mut_tier_tests_main"
	rm -rf "$str_mut"
	mkdir -p "$str_mut"
	cp "$REPO_ROOT"/bin/scaffold/python_*.sh "$str_mut/"
	sed -i -E '/^main\(\)/,/^}/{/^[[:space:]]*(scaffold_copy_tier_tests|copy_tests) /d;}' "$str_mut/$str_scaffold"
	int_rc=0
	str_gate="$(python3 "$REPO_ROOT/bin/ci/check_test_copy_lists.py" "$str_mut" 2>&1)" || int_rc=$?
	if ((int_rc != 0)) && grep -q "$str_scaffold: never copies templates/.*/tests/" <<<"$str_gate"; then
		pass "tier-tests: dropping the copy from main() only in $str_scaffold is caught"
	else
		fail "tier-tests" "dropping the copy from main() only in $str_scaffold was not caught"
	fi
done

while IFS='|' read -r str_label str_sed str_file str_scaffold; do
	str_mut="$WORK_DIR/mut_copy"
	rm -rf "$str_mut"
	mkdir -p "$str_mut"
	cp -r "$REPO_ROOT/bin" "$str_mut/"
	ln -s "$REPO_ROOT/templates" "$str_mut/templates"
	sed -i "$str_sed" "$str_mut/bin/$str_file"
	int_rc=0
	str_gate="$(python3 "$str_mut/bin/ci/check_test_copy_lists.py" 2>&1)" || int_rc=$?
	if cmp -s "$REPO_ROOT/bin/$str_file" "$str_mut/bin/$str_file"; then
		fail "tier-tests" "$str_label: the mutation changed nothing"
	elif ((int_rc != 0)) && grep -q "$str_scaffold: never copies templates/.*/tests/" <<<"$str_gate"; then
		pass "tier-tests: $str_label is caught"
	else
		fail "tier-tests" "$str_label was not caught"
	fi
done <<'CASES'
helper cp removed|/cp -R "$str_tests_dir/d|lib/scaffold_python_templates.sh|python_api_service.sh
helper copies elsewhere|/cp -R "$str_tests_dir/s#/tests"$#/assets"#|lib/scaffold_python_templates.sh|python_api_service.sh
helper called on a subdirectory|/scaffold_copy_tier_tests/s#"$PROJECT_PATH"#"$PROJECT_PATH/assets"#|scaffold/python_api_service.sh|python_api_service.sh
MVC copies elsewhere|/mvc-service-native-db.tests/s#/tests"$#/assets"#|scaffold/python_mvc_service.sh|python_mvc_service.sh
CASES

((int_failures == 0)) || { echo "$int_failures failure(s)"; exit 1; }
echo "all list-copies checks passed"
