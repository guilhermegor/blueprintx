#!/usr/bin/env bash

set -euo pipefail

REPO_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$REPO_ROOT"

LIST_TEMPLATE_BINS=(templates/common/bin templates/python-common/bin templates/ts-common/bin)

check_template_format() (
	str_tmp="$(mktemp -d)"
	trap 'rm -rf "$str_tmp"' EXIT
	cp templates/common/.editorconfig "$str_tmp/"
	tar -cf - "${LIST_TEMPLATE_BINS[@]}" | tar -xf - -C "$str_tmp"
	cd "$str_tmp"
	find templates -name '*.sh' -print0 | xargs -0 shfmt -d
)

find bin -name '*.sh' -print0 | xargs -0 shellcheck -x --severity=warning

find bin -name '*.sh' -print0 |
	xargs -0 shellcheck -x --severity=info --include=SC2030,SC2031

for str_dir in "${LIST_TEMPLATE_BINS[@]}"; do
	if [[ -z "$(find "$str_dir" -name '*.sh' -print)" ]]; then
		echo "no shell script found under $str_dir" >&2
		exit 1
	fi
done
find "${LIST_TEMPLATE_BINS[@]}" -name '*.sh' -print0 |
	xargs -0 shellcheck --severity=warning --exclude=SC1091

if command -v shfmt >/dev/null 2>&1; then
	check_template_format
elif [[ "${LINT_SHELL_REQUIRED:-0}" == "1" ]]; then
	echo "shfmt is required but not installed" >&2
	exit 1
fi
