#!/usr/bin/env bash

scaffold_stamp_provenance() {
	local str_tier="$1"
	local str_project_path="$2"

	local str_version=""
	local str_commit=unknown
	if [[ -e "$BLUEPRINTX_ROOT/.git" ]]; then
		str_version="$(git -C "$BLUEPRINTX_ROOT" describe --tags --always 2>/dev/null || true)"
		str_commit="$(git -C "$BLUEPRINTX_ROOT" rev-parse HEAD 2>/dev/null || echo unknown)"
	fi
	[[ -n "$str_version" ]] || str_version="$(sed -n 's/^BLUEPRINTX_VERSION="\(.*\)"$/\1/p' "$BLUEPRINTX_ROOT/bin/blueprintx.sh" 2>/dev/null || true)"
	[[ -n "$str_version" ]] || str_version=unknown
	local str_scaffolded_at
	str_scaffolded_at="$(date -u +%Y-%m-%dT%H:%M:%SZ)"

	cat >"$str_project_path/.blueprintx-provenance.yaml" <<-EOF
	tier: ${str_tier}
	review_bot_roster: $([[ "${INCLUDE_REVIEW_BOT_ROSTER:-true}" == "true" ]] && echo true || echo false)
	blueprintx_version: ${str_version#v}
	blueprintx_commit: ${str_commit}
	scaffold_commit: ${str_commit}
	scaffolded_at: ${str_scaffolded_at}
	EOF
}

scaffold_append() {
	cat "$1" >>"$2"
}

scaffold_rewrite_tree() {
	local str_dir="$1" str_file str_expr
	local -a arr_args=()
	shift
	for str_expr in "$@"; do
		arr_args+=(-e "$str_expr")
	done
	while IFS= read -r str_file; do
		sed_inplace -E "${arr_args[@]}" "$str_file"
	done < <(grep -rlI '' "$str_dir")
}

scaffold_list_offline() {
	[[ "${SCAFFOLD_LIST_OFFLINE:-}" == true ]] || return 0
	declare -F apply_offline_mode >/dev/null || return 0
	commit_offline_artifacts() { :; }
	scaffold_append_offline_contributing() { :; }
	apply_offline_mode "$1"
}

scaffold_dry_cp() {
	local str_project_path="$1"
	shift
	while [[ "${1:-}" == -* ]]; do shift; done
	local str_dst="${!#}" str_src str_kind str_rel_dst
	for str_src in "${@:1:$#-1}"; do
		str_rel_dst="${str_dst#"$str_project_path"}"
		if [[ "$str_src" != */. && ($# -gt 2 || "$str_dst" == */) ]]; then
			str_rel_dst="${str_rel_dst%/}/${str_src##*/}"
		fi
		str_kind="file"
		[[ -d "$str_src" ]] && str_kind=dir
		str_src="${str_src%/.}"
		printf 'COPY\t%s\t%s\t%s\n' "$str_kind" "${str_src#"$BLUEPRINTX_ROOT"/}" "${str_rel_dst#/}"
	done
}

scaffold_dry_rm() {
	local str_project_path="$1" str_arg
	shift
	for str_arg in "$@"; do
		[[ "$str_arg" == -* ]] && continue
		printf 'RM\t%s\n' "${str_arg#"$str_project_path"/}"
	done
}

scaffold_dry_run() {
	local str_fn="$1" str_project_path int_status=0
	str_project_path="$(mktemp -d)"
	(
		set -e
		print_status() { :; }
		envsubst() { cat >/dev/null; }
		mkdir() {
			local str_dir
			for str_dir in "$@"; do
				[[ "$str_dir" == "$str_project_path" || "$str_dir" == "$str_project_path"/* ]] && command mkdir -p "$str_dir"
			done
			return 0
		}
		touch() { :; }
		chmod() { :; }
		cp() { scaffold_dry_cp "$str_project_path" "$@"; }
		rm() { scaffold_dry_rm "$str_project_path" "$@"; }
		scaffold_append() { printf 'APPEND\t%s\t%s\n' "${1#"$BLUEPRINTX_ROOT"/}" "${2#"$str_project_path"/}"; }
		scaffold_rewrite_tree() {
			local str_rel="${1#"$str_project_path"/}" str_expr
			shift
			for str_expr in "$@"; do
				printf 'SED\t%s\t%s\n' "$str_rel" "$str_expr"
			done
		}
		"$str_fn" "$str_project_path"
		scaffold_list_offline "$str_project_path"
	) &
	wait $! || int_status=$?
	rm -rf "$str_project_path"
	return "$int_status"
}

scaffold_list_comment_budget() {
	python3() { :; }
	scaffold_comment_budget "$1"
	unset -f python3
}

scaffold_list_step_with_budget() {
	"$SCAFFOLD_LIST_STEP_FN" "$1"
	scaffold_list_comment_budget "$1"
}

scaffold_cli_list_copies() {
	local str_step_fn="$1" str_roster=true
	shift 2
	while [[ $# -gt 0 ]]; do
		case "$1" in
		--roster)
			str_roster="${2:?--roster needs a value}"
			[[ "$str_roster" == true || "$str_roster" == false ]] || {
				print_status "error" "--roster takes true or false, got: $str_roster"
				return 2
			}
			;;
		*)
			print_status "error" "unknown argument: $1"
			return 2
			;;
		esac
		shift 2
	done
	export PROJECT_NAME=project
	add_poe_include() { :; }
	GITGUARDIAN_API_KEY="" INCLUDE_REVIEW_BOT_ROSTER="$str_roster" SCAFFOLD_LIST_STEP_FN="$str_step_fn" scaffold_dry_run scaffold_list_step_with_budget
}
