#!/bin/bash

set -euo pipefail

shopt -s dotglob nullglob
export LC_ALL=C

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
str_lib="$SCRIPT_DIR/lib/common.sh"
[ -f "$str_lib" ] || str_lib="$SCRIPT_DIR/../lib/common.sh"
# shellcheck source=/dev/null
source "$str_lib"

errors=0

report_error() {
	print_status error "$1"
	errors=$((errors + 1))
}

parse_args() {
	case "$(basename "$SCRIPT_DIR")" in
	ci) REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)" ;;
	*) REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)" ;;
	esac
	if [ "${1:-}" = "--root" ]; then
		[ -n "${2:-}" ] && [ -d "$2" ] || {
			print_status error "--root needs an existing directory (got '${2:-}')"
			exit 2
		}
		REPO_ROOT="$(cd "$2" && pwd)"
		shift 2
	fi
	[ "$#" -eq 0 ] || {
		print_status error "unexpected argument '$1' (usage: check_specs_structure.sh [--root <dir>])"
		exit 2
	}
	SPECS_DIR="$REPO_ROOT/.specs"
}

is_change_type() {
	case "$1" in
	feat | feature | fix | bugfix | hotfix | chore | docs | refactor | perf | test | tests | style | build | ci | revert | release)
		return 0
		;;
	*) return 1 ;;
	esac
}

check_tasks_markers() {
	local file="$1" label="$2" bad line
	bad="$(awk '
        { sub(/\r$/, "") }
        !NF { if (bare) depth--; bare = 0; para = 0; next }
        {
            while (i = index($0, "\t"))
                $0 = substr($0, 1, i - 1) sprintf("%" (4 - (i - 1) % 4) "s", "") substr($0, i + 1)
            col = match($0, /[^ ]/) - 1
        }
        fence && col >= fbase {
            if (col < fbase + 4 && match($0, /^[[:space:]]*(```+|~~~+)[[:space:]]*$/)) {
                run = $0; gsub(/[[:space:]]/, "", run)
                if (substr(run, 1, 1) == fchar && length(run) >= flen) fence = 0
            }
            next
        }
        {
            fence = 0; bare = 0
            if (para && depth && col < content[depth] &&
                substr($0, col + 1) !~ /^(([-*+]|[0-9]+[.)])( |$)|#+( |$)|>|```|~~~|<[A-Za-z\/!?]|---|___|\*\*\*)/) next
            base = depth ? content[depth] : 0
            if (para && col >= base && col < base + 4 && substr($0, col + 1) ~ /^-+ *$/) { para = 0; next }
            while (depth && col < content[depth]) depth--
            if (col >= (depth ? content[depth] : 0) + 4) next
            text = substr($0, col + 1); item = 0; para = 0
            sub(/ +$/, "", text)
            while (match(text, /^([-*+]|[0-9]+[.)]) +/)) {
                if (RLENGTH - index(text, " ") >= 4) { content[++depth] = col + index(text, " "); next }
                col += RLENGTH; content[++depth] = col; item = 1
                text = substr(text, RLENGTH + 1)
            }
            if (match(text, /^([-*+]|[0-9]+[.)]) *$/)) {
                content[++depth] = col + index(text " ", " "); bare = 1; next
            }
            para = text != "" && text !~ /^(#+( |$)|>|```|~~~|<[A-Za-z\/!?]|---|___|\*\*\*|\[[^]]+\]: *[^ ]+ *$)/
        }
        match(text, /^(```+|~~~+)/) && (text ~ /^~/ || substr(text, RLENGTH + 1) !~ /`/) {
            fence = 1; fchar = substr(text, 1, 1); flen = RLENGTH; fline = NR
            fbase = depth ? content[depth] : 0; next
        }
        item && match(text, /^\[[^]]*\]/) {
            mark = substr(text, 2, RLENGTH - 2)
            rest = substr(text, RLENGTH + 1)
            if (rest ~ /^[(\[]/) next
            if (mark != " " && mark != "~" && mark != "x") print NR ": " $0
            else if (mark == "~" && rest !~ /^[[:space:]]+[a-z]+\/[^[:space:]]+/) print NR ": " $0
        }
        END { if (fence) print fline ": unclosed code fence" }' "$file")"
	[ -n "$bad" ] || return 0
	while IFS= read -r line; do
		report_error "$label line $line — markers are [ ], [~] <branch> and [x]"
	done <<<"$bad"
}

check_top_level() {
	local entry name
	[ -f "$SPECS_DIR/CLAUDE.md" ] || report_error ".specs/ exists but .specs/CLAUDE.md is missing"
	for entry in "$SPECS_DIR"/*; do
		name="${entry##*/}"
		case "$name" in
		CLAUDE.md | AGENTS.md) ;;
		features | backlog | _lessons)
			[ -d "$entry" ] || report_error ".specs/$name is not a directory"
			;;
		*)
			report_error "unexpected top-level entry .specs/$name (only CLAUDE.md, AGENTS.md, \
features/, backlog/, _lessons/ are allowed)"
			;;
		esac
	done
}

check_pr_bodies() {
	local entry="$1" name="$2" member member_name
	for member in "$entry"/[pP][rR].md "$entry"/[pP][rR][!a-zA-Z]*.md; do
		if [ ! -f "$member" ]; then
			report_error ".specs/features/$name/$(basename "$member") is not a file"
			continue
		fi
		member_name="${member##*/}"
		[[ "$member_name" =~ ^pr(-[0-9]+-[a-z0-9]+(-[a-z0-9]+)*)?\.md$ ]] ||
			report_error ".specs/features/$name/$member_name is not pr.md or pr-<N>-<kebab-slug>.md"
	done
}

check_feature() {
	local entry="$1" name="${1##*/}"
	if [ ! -d "$entry" ]; then
		report_error ".specs/features/$name is not a directory"
		return 0
	fi
	if [[ ! "$name" =~ ^[a-z0-9]+(-[a-z0-9]+)*$ || ! "$name" =~ [a-z] ]]; then
		report_error ".specs/features/$name is not kebab-case — .specs/CLAUDE.md requires \
lowercase words joined by single hyphens (e.g. 'specs-directory', not '447' or 'Specs_Directory')"
	fi
	if is_change_type "$name"; then
		report_error ".specs/features/$name is a change type, not a feature — features/ splits on \
lifecycle; the type already lives in the branch name and the commit prefix (dotfiles-dev#442)"
	fi
	if [ ! -f "$entry/design.md" ] && [ ! -f "$entry/plan.md" ] && [ ! -f "$entry/tasks.md" ]; then
		report_error ".specs/features/$name has none of design.md, plan.md or tasks.md \
(pr.md alone is not a feature)"
	fi
	check_pr_bodies "$entry" "$name"
	if [ -f "$entry/tasks.md" ]; then
		check_tasks_markers "$entry/tasks.md" ".specs/features/$name/tasks.md"
	fi
}

check_features() {
	local entry
	[ -d "$SPECS_DIR/features" ] || return 0
	for entry in "$SPECS_DIR/features"/*; do
		[ -e "$entry" ] || continue
		[ "${entry##*/}" = ".gitkeep" ] && [ -f "$entry" ] && continue
		check_feature "$entry"
	done
}

check_backlog() {
	local entry name
	[ -d "$SPECS_DIR/backlog" ] || return 0
	for entry in "$SPECS_DIR/backlog"/*; do
		[ -e "$entry" ] || continue
		name="${entry##*/}"
		[ "$name" = ".gitkeep" ] && [ -f "$entry" ] && continue
		if [ ! -f "$entry" ]; then
			report_error ".specs/backlog/$name is not a file — .specs/backlog/ is flat"
			continue
		fi
		[[ "$name" =~ ^[a-z0-9]+(-[a-z0-9]+)*_[0-9]{8}_[0-9]{6}\.md$ ]] ||
			report_error ".specs/backlog/$name does not match <kebab-topic>_YYYYMMDD_HHMMSS.md — \
.specs/CLAUDE.md"
	done
}

main() {
	parse_args "$@"
	if [ ! -d "$SPECS_DIR" ]; then
		print_status info "check_specs_structure: no .specs/ directory — nothing to check."
		return 0
	fi
	check_top_level
	check_features
	check_backlog
	if [ "$errors" -gt 0 ]; then
		print_status error "check_specs_structure: $errors error(s) found."
		return 1
	fi
	print_status success "check_specs_structure: .specs/ layout is valid."
}

main "$@"
