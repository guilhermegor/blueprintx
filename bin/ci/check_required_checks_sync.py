#!/usr/bin/env python3
"""Fail when `main`'s required status checks and the PR jobs drift apart (blueprintx#535).

Default mode needs no token. It compares the committed expected contexts
(.github/required-checks.json, per layer) with the workflow jobs, both directions:

1. a REQUIRED context no unconditional PR job emits -> every PR waits forever;
2. an unconditional PR job that is neither required nor listed in the policy file -> a
   failing gate that cannot block a merge.

Policy data: bin/ci/required_checks_policy.txt, `kind|name|reason` per line, kind being
`optional` (deliberately not required) or `external` (required, emitted by an app or a
dynamic workflow that has no file here). A line without a reason is rejected.

A local input that cannot be read fails.

`--live` compares the JSON with the live protection and ruleset API instead (read-only token;
runs only on main). Unreadable API: fail with REQUIRED_CHECKS_SYNC_REQUIRED=1,
skip loudly otherwise. Explanation: docs/required-status-checks.md.
"""

import argparse
import functools
import itertools
import json
import os
import pathlib
import re
import subprocess
import sys


try:
    import yaml
except ImportError:
    yaml = None

PR_TYPES = {"opened", "reopened", "synchronize"}
POLICY_FIELDS = 3
PR_EVENTS = ("pull_request", "pull_request_target")
WORKFLOW_SUFFIXES = (".yml", ".yaml")
FILTERS = ("branches", "branches-ignore", "paths", "paths-ignore")
BASE_BRANCH = "main"
CHECK_RUN_CONTEXTS = ("Review threads answered",)
MAX_RELAY_LEVELS = 3
RE_STATUS_CALL = re.compile(r"\b(always|cancelled|failure|success)\s*\(", re.I)
STATUS_ON_A_CLEAN_RUN = {"always()": True, "cancelled()": False, "failure()": False}
RE_TOKEN = re.compile(r"'[^']*'|\|\||&&|[()]")
RE_GROUP_OR_CALL = re.compile(r"^[A-Za-z]*\(")
RE_COMPARISON = re.compile(r"^(github\.[a-z_.]+)\s*(==|!=)\s*'([^']*)'$")
RE_STARTS_WITH = re.compile(r"^startsWith\(\s*(github\.[a-z_.]+)\s*,\s*'([^']*)'\s*\)$")


def split_top(str_expr: str, *, str_op: str) -> list:
    """Split an expression on an operator, outside quotes and parentheses.

    Parameters
    ----------
    str_expr : str
        A GitHub Actions expression.
    str_op : str
        ``||`` or ``&&``.

    Returns
    -------
    list
        The operands; the whole expression when the operator is absent.
    """
    list_parts, int_depth, int_start = [], 0, 0
    for cls_match in RE_TOKEN.finditer(str_expr):
        str_piece = cls_match.group()
        int_depth += (str_piece == "(") - (str_piece == ")")
        if str_piece == str_op and int_depth == 0:
            list_parts.append(str_expr[int_start : cls_match.start()])
            int_start = cls_match.end()
    return [*list_parts, str_expr[int_start:]]


def all_of(list_values: list) -> bool | None:
    """Return the conjunction of values that may be unknown.

    Parameters
    ----------
    list_values : list
        Items: ``True``, ``False`` or ``None``.

    Returns
    -------
    bool or None
        ``False`` when one is false, else ``None`` when one is unknown.
    """
    if False in list_values:
        return False
    return None if None in list_values else True


def eval_atom(str_atom: str, *, dict_context: dict) -> bool | None:
    """Return the value of a literal or of one comparison on a known context field.

    Parameters
    ----------
    str_atom : str
        An expression without ``||``, ``&&``, ``!`` or outer parentheses.
    dict_context : dict
        Context field to its value, e.g. ``github.event_name``.

    Returns
    -------
    bool or None
        ``None`` when the value cannot be known from the workflow files.
    """
    if str_atom in {"true", "false"}:
        return str_atom == "true"
    if str_atom == "success()" or str_atom in STATUS_ON_A_CLEAN_RUN:
        return (STATUS_ON_A_CLEAN_RUN | dict_context).get(str_atom)
    if cls_match := RE_COMPARISON.match(str_atom):
        str_value = dict_context.get(cls_match.group(1))
        return (
            None
            if str_value is None
            else (str_value.casefold() == cls_match[3].casefold()) == (cls_match[2] == "==")
        )
    if cls_match := RE_STARTS_WITH.match(str_atom):
        str_value = dict_context.get(cls_match.group(1))
        return (
            None if str_value is None else str_value.casefold().startswith(cls_match[2].casefold())
        )
    return None


def closes_last(str_expr: str) -> bool:
    """Return whether the first parenthesis of an expression closes at its last character.

    Parameters
    ----------
    str_expr : str
        An expression that is a group or a call, or only looks like one.

    Returns
    -------
    bool
        ``False`` also when no parenthesis closes.
    """
    int_depth = 0
    for cls_match in RE_TOKEN.finditer(str_expr):
        int_depth += (cls_match.group() == "(") - (cls_match.group() == ")")
        if cls_match.group() == ")" and int_depth == 0:
            return cls_match.end() == len(str_expr)
    return False


def is_operand(str_expr: str) -> bool:
    """Return whether ``!`` before an expression applies to all of it, as GitHub binds it.

    Parameters
    ----------
    str_expr : str
        What follows the ``!``.

    Returns
    -------
    bool
        ``True`` for a literal, a group or a call, each maybe negated; ``!`` binds tighter
        than a comparison.
    """
    str_expr = str_expr.strip()
    if str_expr.startswith("!"):
        return is_operand(str_expr[1:])
    if str_expr in {"true", "false"}:
        return True
    return RE_GROUP_OR_CALL.match(str_expr) is not None and closes_last(str_expr)


def eval_if(str_expr: str, *, dict_context: dict) -> bool | None:
    """Return the value of a job `if:` expression in one triggering event.

    Parameters
    ----------
    str_expr : str
        The expression, without ``${{ }}``.
    dict_context : dict
        Context field to its value.

    Returns
    -------
    bool or None
        ``None`` when it depends on something the workflow files do not say.
    """
    str_expr = str_expr.strip()
    for str_op, bool_settles in (("||", True), ("&&", False)):
        list_parts = split_top(str_expr, str_op=str_op)
        if len(list_parts) > 1:
            set_values = {eval_if(str_part, dict_context=dict_context) for str_part in list_parts}
            if bool_settles in set_values:
                return bool_settles
            return None if None in set_values else not bool_settles
    if str_expr.startswith("!"):
        bool_doubtful = "success()" in str_expr and dict_context.get("success()") is not True
        if bool_doubtful or not is_operand(str_expr[1:]):
            return None
        bool_value = eval_if(str_expr[1:], dict_context=dict_context)
        return None if bool_value is None else not bool_value
    if str_expr.startswith("(") and closes_last(str_expr):
        return eval_if(str_expr[1:-1], dict_context=dict_context)
    return eval_atom(str_expr, dict_context=dict_context)


def eval_job_if(obj_if: object, *, dict_context: dict) -> bool | None:
    """Return the value of a job's `if:` as YAML loaded it; a job without one always runs.

    Parameters
    ----------
    obj_if : object
        The job's ``if:`` value, ``None`` when it has none.
    dict_context : dict
        Context field to its value.

    Returns
    -------
    bool or None
        ``None`` when it cannot be known from the workflow files.
    """
    if obj_if is None or isinstance(obj_if, bool):
        return obj_if is not False
    str_expr = re.sub(r"^\$\{\{\s*(.*?)\s*\}\}$", r"\1", str(obj_if).strip(), flags=re.S)
    str_code = re.sub(r"'[^']*'", "", str_expr)
    if "${{" in str_code or "}}" in str_code:
        return None
    return eval_if(str_expr, dict_context=dict_context)


class UnsupportedError(Exception):
    """A workflow shape this gate cannot expand; reported per workflow, never fatal."""


def pr_event_keys(dict_on: object) -> list:
    """Return the pull_request / pull_request_target keys a workflow's `on:` carries.

    Parameters
    ----------
    dict_on : object
        A workflow's ``on:`` value: a string, a list or a mapping.

    Returns
    -------
    list
        The pull request event names present, empty for any other shape.
    """
    if isinstance(dict_on, str):
        dict_on = {dict_on: None}
    elif isinstance(dict_on, list):
        dict_on = dict.fromkeys(dict_on)
    if not isinstance(dict_on, dict):
        return []
    return [str_event for str_event in PR_EVENTS if str_event in dict_on]


def event_configs(obj_on: object) -> dict:
    """Return a workflow's `on:` as a mapping of event name to configuration.

    Parameters
    ----------
    obj_on : object
        A workflow's ``on:`` value: a string, a list or a mapping.

    Returns
    -------
    dict
        Event name to its configuration (``None`` for a bare event), empty for any other shape.
    """
    if isinstance(obj_on, str):
        return {obj_on: None}
    if isinstance(obj_on, list):
        return dict.fromkeys(obj_on)
    return obj_on if isinstance(obj_on, dict) else {}


def pr_trigger_unfiltered(dict_on: object) -> bool:
    """Return whether `pull_request` has no filter and `types:` covering new pushes.

    A workflow that only `pull_request_target` triggers is judged but conditional: its checks
    may not attach to the PR head, so it is never classed as running on every PR.

    Parameters
    ----------
    dict_on : object
        A workflow's ``on:`` value, already known to carry a PR event.

    Returns
    -------
    bool
        ``True`` when every PR into the base runs the workflow.
    """
    if isinstance(dict_on, str):
        dict_on = {dict_on: None}
    elif isinstance(dict_on, list):
        dict_on = dict.fromkeys(dict_on)
    return "pull_request" in dict_on and event_unfiltered(dict_on["pull_request"])


def branches_cover_base(obj_branches: object) -> bool:
    """Whether a `branches:` value always matches a PR into the base (literal, no negation).

    Anything but a string or a list of strings, or any `!` entry, stays conditional (the safe
    direction) instead of raising or being misread.

    Parameters
    ----------
    obj_branches : object
        The event's ``branches:`` value, of any YAML type.

    Returns
    -------
    bool
        ``True`` only for a string or list naming the base branch with no ``!`` entry.
    """
    list_branches = [obj_branches] if isinstance(obj_branches, str) else obj_branches
    if not isinstance(list_branches, list) or not all(
        isinstance(str_branch, str) for str_branch in list_branches
    ):
        return False
    return BASE_BRANCH in list_branches and not any(
        str_branch.startswith("!") for str_branch in list_branches
    )


def event_unfiltered(dict_event: dict | None) -> bool:
    """One event's config: no filter, and `types:` (a scalar counts as a list) complete.

    Parameters
    ----------
    dict_event : dict or None
        The event's configuration, ``None`` for a bare key.

    Returns
    -------
    bool
        ``True`` when nothing narrows which PRs or pushes trigger it.
    """
    dict_event = dict_event or {}
    set_filters = {str_filter for str_filter in FILTERS if str_filter in dict_event}
    if branches_cover_base(dict_event.get("branches")):
        set_filters.discard("branches")
    if set_filters:
        return False
    list_types = dict_event.get("types")
    if list_types is None:
        return True
    list_types = [list_types] if isinstance(list_types, str) else list_types
    return set(list_types) >= PR_TYPES


def matrix_text(obj_value: object) -> str:
    """Render a matrix value as GitHub renders it (booleans lowercase).

    Parameters
    ----------
    obj_value : object
        One matrix value as YAML loaded it.

    Returns
    -------
    str
        The text GitHub puts in the check name.
    """
    return str(obj_value).lower() if isinstance(obj_value, bool) else str(obj_value)


def expand_name(str_name: str, *, dict_job: dict) -> list:
    """Job check names; interpolates `${{ matrix.k }}` or appends GitHub's `(v1, v2)`.

    Parameters
    ----------
    str_name : str
        The job's ``name:``, or its id.
    dict_job : dict
        The job's mapping, for its ``strategy.matrix``.

    Returns
    -------
    list
        One check name per matrix combination, or just ``str_name``.

    Raises
    ------
    UnsupportedError
        When the matrix is dynamic, not a list, or uses include/exclude.
    """
    dict_strategy = dict_job.get("strategy") or {}
    dict_matrix = dict_strategy.get("matrix") if isinstance(dict_strategy, dict) else None
    if dict_matrix is None:
        return [str_name]
    if not isinstance(dict_matrix, dict):
        raise UnsupportedError(f"job '{str_name}': dynamic matrix (fromJSON) is not expandable")
    if "include" in dict_matrix or "exclude" in dict_matrix:
        raise UnsupportedError(f"job '{str_name}': matrix include/exclude is not expandable")
    list_keys = list(dict_matrix)
    if not all(isinstance(dict_matrix[str_key], list) for str_key in list_keys):
        raise UnsupportedError(f"job '{str_name}': a non-list matrix dimension is not expandable")
    if "matrix." not in str_name:
        return [
            f"{str_name} ({', '.join(map(matrix_text, tuple_vals))})"
            for tuple_vals in itertools.product(*(dict_matrix[str_key] for str_key in list_keys))
        ]
    list_names = []
    for tuple_vals in itertools.product(*(dict_matrix[str_key] for str_key in list_keys)):
        str_out = str_name
        for str_key, str_val in zip(list_keys, tuple_vals, strict=True):
            str_out = re.sub(
                r"\$\{\{\s*matrix\.%s\s*\}\}".replace("%s", re.escape(str_key)),
                matrix_text(str_val).replace("\\", r"\\"),
                str_out,
            )
        list_names.append(str_out)
    return list_names


def job_states(dict_job_map: dict, *, dict_context: dict) -> dict:
    """Return, for each job of a workflow, whether it runs in one event.

    Parameters
    ----------
    dict_job_map : dict
        The workflow's ``jobs:`` mapping.
    dict_context : dict
        Context field to its value.

    Returns
    -------
    dict
        Job id to the result of ``job_runs``.
    """
    dict_states = {}
    return {
        str_id: job_runs(
            dict_job_map, str_id=str_id, dict_context=dict_context, dict_states=dict_states
        )[0]
        for str_id in dict_job_map
    }


def job_runs(dict_job_map: dict, *, str_id: str, dict_context: dict, dict_states: dict) -> tuple:
    """Return whether a job runs in one event, on a run where nothing fails or is cancelled.

    As on GitHub, a skip applies to the whole chain of jobs that need the skipped one, unless
    an ``if:`` calls a status function such as ``always()``.

    Parameters
    ----------
    dict_job_map : dict
        The workflow's ``jobs:`` mapping.
    str_id : str
        The job.
    dict_context : dict
        Context field to its value.
    dict_states : dict
        Results already known for this workflow and event; this one is added to it.

    Returns
    -------
    tuple
        Whether the job runs, then whether it and every ancestor run, which is what
        ``success()`` sees in the jobs that need it. ``None`` when the workflow files do not say.
    """
    if str_id not in dict_job_map:
        return False, False
    if str_id in dict_states:
        return dict_states[str_id]
    dict_states[str_id] = (None, None)
    dict_job = dict_job_map[str_id]
    list_needs = dict_job.get("needs") or []
    list_needs = [list_needs] if isinstance(list_needs, str) else list_needs
    bool_ancestors = all_of(
        [
            job_runs(
                dict_job_map, str_id=str_need, dict_context=dict_context, dict_states=dict_states
            )[1]
            for str_need in list_needs
        ]
    )
    bool_if = eval_job_if(
        dict_job.get("if"), dict_context=dict_context | {"success()": bool_ancestors}
    )
    str_code = re.sub(r"'[^']*'", "", str(dict_job.get("if")))
    bool_own_status = RE_STATUS_CALL.search(str_code) is not None
    bool_runs = bool_if if bool_own_status else all_of([bool_ancestors, bool_if])
    dict_states[str_id] = bool_runs, all_of([bool_runs, bool_ancestors])
    return dict_states[str_id]


def load_workflow(path_file: pathlib.Path) -> dict:
    """Parse one workflow file into a dict (empty for an empty file).

    Parameters
    ----------
    path_file : pathlib.Path
        The workflow file.

    Returns
    -------
    dict
        The parsed workflow, empty for an empty file.
    """
    return yaml.safe_load(path_file.read_text(encoding="utf-8")) or {}


def job_names(dict_job_map: dict, *, str_id: str) -> list:
    """Check names one job emits.

    Parameters
    ----------
    dict_job_map : dict
        The workflow's ``jobs:`` mapping.
    str_id : str
        The job to name.

    Returns
    -------
    list
        The check names, several when the job has a matrix.

    Raises
    ------
    UnsupportedError
        When the job calls a reusable workflow, whose jobs are named elsewhere.
    """
    dict_job = dict_job_map[str_id]
    if "uses" in dict_job:
        raise UnsupportedError(
            f"the check names of reusable-workflow job '{str_id}' cannot be told here; "
            "require a check that a job of this repository's PR workflows emits instead"
        )
    return expand_name(str(dict_job.get("name", str_id)), dict_job=dict_job)


def workflow_files(path_dir: pathlib.Path) -> list:
    """Return the workflow files GitHub reads: the ``.yml`` and ``.yaml`` ones.

    Parameters
    ----------
    path_dir : pathlib.Path
        The workflows directory.

    Returns
    -------
    list
        The files, sorted by path.
    """
    return sorted(
        path_file for path_file in path_dir.glob("*") if path_file.suffix in WORKFLOW_SUFFIXES
    )


def pr_jobs(path_dir: pathlib.Path) -> tuple:
    """Return ({emitted name: unconditional on every PR}, [per-job problems]).

    Parameters
    ----------
    path_dir : pathlib.Path
        The workflows directory.

    Returns
    -------
    tuple
        Check name to whether it runs on every PR, then one message per job whose
        check names could not be told.
    """
    dict_jobs, list_problems = {}, []
    dict_context = {"github.event_name": "pull_request"}
    for path_file in workflow_files(path_dir):
        dict_wf = load_workflow(path_file)
        dict_on = dict_wf.get("on", dict_wf.get(True))
        if not pr_event_keys(dict_on):
            continue
        dict_job_map = dict_wf.get("jobs") or {}
        bool_every_pr = pr_trigger_unfiltered(dict_on)
        for str_id, bool_runs in job_states(dict_job_map, dict_context=dict_context).items():
            bool_always = bool_every_pr and bool_runs is True
            try:
                list_names = job_names(dict_job_map, str_id=str_id)
            except UnsupportedError as cls_exc:
                list_problems.append(f"{path_file.name}: {cls_exc}")
                continue
            for str_name in list_names:
                dict_jobs[str_name] = dict_jobs.get(str_name, False) or bool_always
    return dict_jobs, list_problems


def posts_check_run(path_file: pathlib.Path, *, str_name: str) -> bool:
    """Return True when a PR or workflow_run workflow posts check-run `str_name`.

    Parameters
    ----------
    path_file : pathlib.Path
        The workflow file.
    str_name : str
        The check-run name looked for.

    Returns
    -------
    bool
        ``False`` also when no PR or ``workflow_run`` event triggers it.
    """
    dict_wf = load_workflow(path_file)
    set_events = trigger_events(dict_wf.get("on", dict_wf.get(True)))
    if not set_events & {"pull_request", "pull_request_target", "workflow_run"}:
        return False
    return any(
        job_posts(obj_job, str_name=str_name, dict_context={})
        for obj_job in (dict_wf.get("jobs") or {}).values()
    )


def job_posts(obj_job: object, *, str_name: str, dict_context: dict) -> bool:
    """Return True when a step that may run in one event posts check-run `str_name`.

    Parameters
    ----------
    obj_job : object
        One job, as YAML loaded it.
    str_name : str
        The check-run name looked for.
    dict_context : dict
        Context field to its value.

    Returns
    -------
    bool
        ``False`` also for a job without steps.
    """
    dict_step_context = dict_context | {"success()": True}
    list_steps = obj_job.get("steps") or [] if isinstance(obj_job, dict) else []
    return any(
        step_posts_check_run(obj_step, str_name=str_name)
        for obj_step in list_steps
        if isinstance(obj_step, dict)
        and eval_job_if(obj_step.get("if"), dict_context=dict_step_context) is not False
    )


def step_posts_check_run(dict_step: dict, *, str_name: str) -> bool:
    """Return True when one step's `run:` calls the check-runs API naming `str_name`.

    Parameters
    ----------
    dict_step : dict
        One workflow step.
    str_name : str
        The check-run name looked for.

    Returns
    -------
    bool
        ``True`` when a non-comment command both posts and names it.
    """
    str_run = "\n".join(
        str_line
        for str_line in str(dict_step.get("run", "")).splitlines()
        if not str_line.lstrip().startswith("#")
    )
    str_esc = re.escape(str_name)
    re_name = re.compile(rf"""(?<!\w)name=(["']){str_esc}\1|"name={str_esc}\"""")
    return any(
        "check-runs" in str_cmd and re_name.search(str_cmd)
        for str_cmd in re.sub(r"\\[ \t]*\n", " ", str_run).splitlines()
    )


def trigger_events(obj_on: object) -> set:
    """Return the event names a workflow's `on:` value listens to.

    Parameters
    ----------
    obj_on : object
        A workflow's ``on:`` value.

    Returns
    -------
    set
        Event names, empty for any other shape.
    """
    if isinstance(obj_on, str):
        return {obj_on}
    if isinstance(obj_on, (list, dict)):
        return {str(obj_event) for obj_event in obj_on}
    return set()


def emitting_files(path_dir: pathlib.Path) -> tuple:
    """Return ({emitted name: {file}}, [per-workflow problems]) over every workflow.

    Parameters
    ----------
    path_dir : pathlib.Path
        The workflows directory.

    Returns
    -------
    tuple
        Check name to the file names emitting it, then one message per
        workflow that could not be expanded.
    """
    dict_files, list_problems = {}, []
    for path_file in workflow_files(path_dir):
        dict_job_map = load_workflow(path_file).get("jobs") or {}
        try:
            for str_id, dict_job in dict_job_map.items():
                if "uses" in dict_job:
                    continue
                for str_name in job_names(dict_job_map, str_id=str_id):
                    dict_files.setdefault(str_name, set()).add(path_file.name)
        except UnsupportedError as cls_exc:
            list_problems.append(f"{path_file.name}: {cls_exc}")
        for str_name in CHECK_RUN_CONTEXTS:
            if posts_check_run(path_file, str_name=str_name):
                dict_files.setdefault(str_name, set()).add(path_file.name)
    return dict_files, list_problems


def inactive_emitters(set_req: set, *, dict_files: dict, dict_states: dict) -> list:
    """List required contexts whose emitting workflow file is not `active` in the Actions UI.

    Parameters
    ----------
    set_req : set
        The required check names.
    dict_files : dict
        Check name to emitting file names.
    dict_states : dict
        Workflow file name to its Actions state.

    Returns
    -------
    list
        One message per emitter that is not ``active``.
    """
    list_err = []
    for str_name in sorted(set_req & set(dict_files)):
        for str_file in sorted(dict_files[str_name]):
            str_state = dict_states.get(str_file, "missing")
            if str_state != "active":
                list_err.append(
                    f"required '{str_name}' is emitted by {str_file}, state {str_state}"
                )
    return list_err


def read_policy(path_file: pathlib.Path) -> dict:
    """{kind: {name: reason}}; a malformed or reason-less line aborts.

    Parameters
    ----------
    path_file : pathlib.Path
        The policy file.

    Returns
    -------
    dict
        ``optional`` and ``external``, each mapping a check name to its reason.
    """
    dict_policy = {"optional": {}, "external": {}}
    for int_no, str_line in enumerate(path_file.read_text(encoding="utf-8").splitlines(), 1):
        if not str_line.strip() or str_line.lstrip().startswith("#"):
            continue
        list_parts = [str_part.strip() for str_part in str_line.split("|", 2)]
        if (
            len(list_parts) != POLICY_FIELDS
            or list_parts[0] not in dict_policy
            or not list_parts[2]
        ):
            sys.exit(
                f"::error file={path_file},line={int_no}::need `optional|external|name|reason`"
            )
        if any(list_parts[1] in dict_policy[str_kind] for str_kind in dict_policy):
            sys.exit(
                f"::error file={path_file},line={int_no}::duplicate or conflicting "
                f"policy line for '{list_parts[1]}'"
            )
        dict_policy[list_parts[0]][list_parts[1]] = list_parts[2]
    return dict_policy


def gh_json(str_path: str) -> object:
    """Return the parsed JSON of one `gh api` call.

    Parameters
    ----------
    str_path : str
        The API endpoint.

    Returns
    -------
    object
        The decoded response.
    """
    str_out = subprocess.run(  # noqa: S603 - fixed argv, no shell; str_path is a repo-controlled endpoint
        ["gh", "api", str_path],  # noqa: S607 - gh is resolved from PATH on purpose
        capture_output=True,
        text=True,
        encoding="utf-8",
        check=True,
    ).stdout
    return json.loads(str_out)


@functools.cache
def current_repo() -> str:
    """Return the `owner/name` to read: `GITHUB_REPOSITORY`, else the checkout's remote.

    Returns
    -------
    str
        The ``owner/name`` slug, cached for the process.
    """
    if str_repo := os.environ.get("GITHUB_REPOSITORY", ""):
        return str_repo
    return gh_json("repos/{owner}/{repo}")["full_name"]


def classic_required() -> set:
    """Read classic contexts from the public branch view; an unreadable one raises.

    Returns
    -------
    set
        Contexts required by classic protection, empty when it is disabled.
    """
    dict_prot = gh_json(f"repos/{current_repo()}/branches/main")["protection"]
    if not dict_prot["enabled"]:
        return set()
    return set(dict_prot["required_status_checks"]["contexts"])


def live_required() -> dict:
    """{"classic": set, "ruleset": set} read from the API (the rules in effect on main).

    Returns
    -------
    dict
        ``classic`` and ``ruleset``, each the set of required contexts.
    """
    dict_live = {"classic": classic_required(), "ruleset": set()}
    for dict_rule in gh_json(f"repos/{current_repo()}/rules/branches/main"):
        if dict_rule["type"] == "required_status_checks":
            list_chk = dict_rule["parameters"]["required_status_checks"]
            dict_live["ruleset"] |= {dict_check["context"] for dict_check in list_chk}
    return dict_live


def live_workflow_states() -> dict:
    """{workflow file name: state} as the Actions API reports it, every page.

    Returns
    -------
    dict
        Workflow file name to its state.
    """
    dict_states = {}
    int_page = 1
    while list_wf := gh_json(
        f"repos/{current_repo()}/actions/workflows?per_page=100&page={int_page}"
    )["workflows"]:
        for dict_wf in list_wf:
            dict_states[pathlib.PurePosixPath(dict_wf["path"]).name] = dict_wf["state"]
        int_page += 1
    return dict_states


def read_expected(path_file: pathlib.Path) -> dict:
    """Read the committed {"classic": set, "ruleset": set}; any other shape aborts.

    Parameters
    ----------
    path_file : pathlib.Path
        The committed JSON file.

    Returns
    -------
    dict
        ``classic`` and ``ruleset``, each a set of contexts.
    """
    dict_raw = json.loads(path_file.read_text(encoding="utf-8"))
    if set(dict_raw) != {"classic", "ruleset"}:
        sys.exit(f"::error file={path_file}::need exactly the keys classic and ruleset")
    return {str_layer: set(list_names) for str_layer, list_names in dict_raw.items()}


def compare_live(dict_exp: dict, *, dict_live: dict) -> list:
    """Per layer, the contexts the JSON and the live settings disagree on.

    Parameters
    ----------
    dict_exp : dict
        The committed contexts per layer.
    dict_live : dict
        The live contexts per layer.

    Returns
    -------
    list
        One message per context present on only one side.
    """
    list_err = []
    for str_layer in ("classic", "ruleset"):
        for str_name in sorted(dict_exp[str_layer] - dict_live[str_layer]):
            list_err.append(f"{str_layer}: in required-checks.json, not live: {str_name}")
        for str_name in sorted(dict_live[str_layer] - dict_exp[str_layer]):
            list_err.append(f"{str_layer}: live, not in required-checks.json: {str_name}")
    return list_err


def compare(set_req: set, *, dict_jobs: dict, dict_policy: dict) -> list:
    """Every finding, as a message; empty means in sync.

    Parameters
    ----------
    set_req : set
        The required check names.
    dict_jobs : dict
        Check name to whether it runs on every PR.
    dict_policy : dict
        The ``optional`` and ``external`` entries.

    Returns
    -------
    list
        One message per disagreement.
    """
    list_err = []
    set_always = {str_name for str_name, bool_always in dict_jobs.items() if bool_always}
    for str_name in sorted(set_req - set_always - set(dict_policy["external"])):
        list_err.append(f"required but no unconditional PR job emits it: {str_name}")
    for str_name in sorted(set_always - set_req - set(dict_policy["optional"])):
        list_err.append(f"runs on every PR, not required, not in the policy file: {str_name}")
    for str_name in sorted(set(dict_policy["optional"]) - set_always):
        list_err.append(f"policy `optional` entry names no unconditional PR job: {str_name}")
    for str_name in sorted(set(dict_policy["external"]) - set_req):
        list_err.append(f"policy `external` entry is not required: {str_name}")
    return list_err


def live_read() -> dict:
    """Live layers plus the workflow states, under one key each.

    Returns
    -------
    dict
        The two live layers, plus ``states`` for the workflows.
    """
    dict_live = live_required()
    dict_live["states"] = live_workflow_states()
    return dict_live


def read_inputs(cls_args: argparse.Namespace) -> tuple:
    """Return (expected, live-or-None, exit code or None); the API is read only under --live.

    Only an unreadable API is skipped: a local input that cannot be read always fails.

    Parameters
    ----------
    cls_args : argparse.Namespace
        The parsed command line.

    Returns
    -------
    tuple
        Expected contexts, live data (``None`` without ``--live``) and an exit
        code that is set only when reading failed.
    """
    try:
        if yaml is None:
            raise ValueError("PyYAML is not installed")
        if not pathlib.Path(cls_args.workflows).is_dir():
            raise ValueError(f"no workflows directory {cls_args.workflows}")
        dict_exp = read_expected(pathlib.Path(cls_args.expected))
    except (OSError, TypeError, ValueError) as cls_exc:
        print(f"::error::cannot read ({cls_exc}); failing closed", file=sys.stderr)
        return None, None, 1
    try:
        return dict_exp, (live_read() if cls_args.live else None), None
    except (OSError, subprocess.CalledProcessError, KeyError, ValueError) as cls_exc:
        if os.environ.get("REQUIRED_CHECKS_SYNC_REQUIRED") == "1":
            print(f"::error::cannot read ({cls_exc}); failing closed", file=sys.stderr)
            return None, None, 1
        print(f"SKIPPED (loudly): cannot read ({cls_exc}). Nothing was checked.")
        return None, None, 0


def new_pr_events(dict_wf: dict) -> list:
    """Return the events by which every new or updated PR starts this workflow.

    Parameters
    ----------
    dict_wf : dict
        The parsed workflow.

    Returns
    -------
    list
        ``pull_request`` and ``pull_request_target``, each only when nothing filters it.
    """
    dict_on = event_configs(dict_wf.get("on", dict_wf.get(True)))
    return [
        str_event
        for str_event in PR_EVENTS
        if str_event in dict_on and event_unfiltered(dict_on[str_event])
    ]


def new_pr_contexts(dict_wf: dict, *, dict_events_by_name: dict) -> list:
    """Return the event contexts in which a new or updated PR reaches this workflow.

    Parameters
    ----------
    dict_wf : dict
        The parsed workflow.
    dict_events_by_name : dict
        Workflow name to the events a new PR runs it with, for the ``workflow_run`` relays.

    Returns
    -------
    list
        One mapping of context field to value per way in, directly or through a relay. A relay
        with a branch filter is no way in: it matches the PR's own branch, which can be any.
    """
    dict_relay = event_configs(dict_wf.get("on", dict_wf.get(True))).get("workflow_run") or {}
    bool_filtered = any(str_filter in dict_relay for str_filter in FILTERS)
    list_sources = [] if bool_filtered else dict_relay.get("workflows") or []
    list_sources = [list_sources] if isinstance(list_sources, str) else list_sources
    return [{"github.event_name": str_event} for str_event in new_pr_events(dict_wf)] + [
        {"github.event_name": "workflow_run", "github.event.workflow_run.event": str_event}
        for str_source in list_sources
        for str_event in dict_events_by_name.get(str_source, [])
    ]


def reach_by_name(dict_workflows: dict) -> dict:
    """Return, for each workflow, the events a new PR runs it with, as a relay source.

    Parameters
    ----------
    dict_workflows : dict
        File name to parsed workflow.

    Returns
    -------
    dict
        Workflow name, or its path when unnamed, to the event names of every workflow so
        named, ``workflow_run`` for a relayed one. A chain is followed up to one level short of
        GitHub's limit, which its last relay then fills.
    """
    list_named = [
        (dict_wf.get("name") or f".github/workflows/{str_file}", dict_wf)
        for str_file, dict_wf in dict_workflows.items()
    ]
    dict_by_name = {}
    for _ in range(MAX_RELAY_LEVELS):
        dict_next = {}
        for str_name, dict_wf in list_named:
            list_contexts = new_pr_contexts(dict_wf, dict_events_by_name=dict_by_name)
            dict_next.setdefault(str_name, {}).update(
                dict.fromkeys(dict_context["github.event_name"] for dict_context in list_contexts)
            )
        dict_by_name = dict_next
    return dict_by_name


def new_pr_post_states(dict_wf: dict, *, str_name: str, dict_events_by_name: dict) -> set:
    """Return whether the jobs that post check-run `str_name` for a new or updated PR run.

    Parameters
    ----------
    dict_wf : dict
        The parsed workflow.
    str_name : str
        The check-run name looked for.
    dict_events_by_name : dict
        The result of ``reach_by_name``.

    Returns
    -------
    set
        ``True`` for a posting job that runs, ``None`` for one whose ``if:`` cannot be
        evaluated; empty when no such event reaches a posting job.
    """
    dict_job_map = dict_wf.get("jobs") or {}
    return {
        bool_runs
        for dict_context in new_pr_contexts(dict_wf, dict_events_by_name=dict_events_by_name)
        for str_id, bool_runs in job_states(dict_job_map, dict_context=dict_context).items()
        if bool_runs is not False
        and job_posts(dict_job_map[str_id], str_name=str_name, dict_context=dict_context)
    }


def check_run_producers(set_req: set, *, path_workflows: pathlib.Path) -> list:
    """Fail each required check-run context that a new PR would wait for forever.

    Parameters
    ----------
    set_req : set
        The required check names.
    path_workflows : pathlib.Path
        The workflows directory.

    Returns
    -------
    list
        One message per required check-run that no workflow posts for every new PR. A
        notice is printed when only jobs with an unevaluable ``if:`` post it.
    """
    dict_workflows = {
        path_file.name: load_workflow(path_file) for path_file in workflow_files(path_workflows)
    }
    dict_events_by_name = reach_by_name(dict_workflows)
    list_err = []
    for str_name in sorted(set_req.intersection(CHECK_RUN_CONTEXTS)):
        set_states = set().union(
            *(
                new_pr_post_states(
                    dict_wf, str_name=str_name, dict_events_by_name=dict_events_by_name
                )
                for dict_wf in dict_workflows.values()
            )
        )
        if not set_states:
            list_err.append(
                f"required check-run '{str_name}' is posted by no workflow in "
                f"{path_workflows} that every new PR reaches"
            )
        elif True not in set_states:
            print(
                f"::notice::required check-run '{str_name}' is posted only by jobs whose "
                "`if:` cannot be evaluated; they are assumed to run",
                file=sys.stderr,
            )
    return list_err


def check_required_list(cls_args: argparse.Namespace) -> int:
    """Generated-project mode: every name in a plain list must be emitted unconditionally.

    A job whose names cannot be told fails nothing by itself: if it was the producer of a
    required name, that name is reported as missing, and the job beside it.

    Parameters
    ----------
    cls_args : argparse.Namespace
        The parsed command line, with ``required_list``.

    Returns
    -------
    int
        1 on a finding or without PyYAML, else 0.
    """
    if yaml is None:
        print("::error::PyYAML is not installed", file=sys.stderr)
        return 1
    if not pathlib.Path(cls_args.workflows).is_dir():
        print(f"::error::no workflows directory {cls_args.workflows}", file=sys.stderr)
        return 1
    list_lines = pathlib.Path(cls_args.required_list).read_text(encoding="utf-8").splitlines()
    set_req = {
        str_line.strip()
        for str_line in list_lines
        if str_line.strip() and not str_line.lstrip().startswith("#")
    }
    dict_jobs, list_problems = pr_jobs(pathlib.Path(cls_args.workflows))
    list_err = compare(
        set_req,
        dict_jobs=dict_jobs,
        dict_policy={
            "optional": {
                str_name: "" for str_name, bool_always in dict_jobs.items() if bool_always
            },
            "external": {str_name: "" for str_name in CHECK_RUN_CONTEXTS if str_name in set_req},
        },
    )
    list_err += check_run_producers(set_req, path_workflows=pathlib.Path(cls_args.workflows))
    str_level = "error" if list_err else "notice"
    for str_msg in list_problems:
        print(f"::{str_level}::not checked: {str_msg}", file=sys.stderr)
    for str_msg in list_err:
        print(f"::error::{str_msg}", file=sys.stderr)
    print(f"findings={len(list_err)}")
    print(f"Compared {cls_args.required_list} with the workflow files, not with the live ruleset.")
    return 1 if list_err else 0


def main() -> int:
    """Entry point.

    Returns
    -------
    int
        The exit code: 0 in sync or skipped, 1 otherwise.
    """
    cls_parser = argparse.ArgumentParser()
    cls_parser.add_argument("--workflows", default=".github/workflows")
    cls_parser.add_argument("--policy", default="bin/ci/required_checks_policy.txt")
    cls_parser.add_argument("--expected", default=".github/required-checks.json")
    cls_parser.add_argument("--live", action="store_true", help="compare the JSON with the API")
    cls_parser.add_argument(
        "--required-list",
        help="generated-project mode: bin/required-checks.txt; only direction 1 is checked",
    )
    cls_args = cls_parser.parse_args()
    if cls_args.required_list:
        return check_required_list(cls_args)
    dict_exp, dict_live, int_rc = read_inputs(cls_args)
    if int_rc is not None:
        return int_rc
    if cls_args.live:
        dict_files, list_problems = emitting_files(pathlib.Path(cls_args.workflows))
        list_err = (
            compare_live(dict_exp, dict_live=dict_live)
            + inactive_emitters(
                dict_exp["classic"] | dict_exp["ruleset"],
                dict_files=dict_files,
                dict_states=dict_live["states"],
            )
            + list_problems
        )
    else:
        dict_jobs, list_problems = pr_jobs(pathlib.Path(cls_args.workflows))
        set_req = dict_exp["classic"] | dict_exp["ruleset"]
        list_err = (
            list_problems
            + compare(
                set_req,
                dict_jobs=dict_jobs,
                dict_policy=read_policy(pathlib.Path(cls_args.policy)),
            )
            + check_run_producers(set_req, path_workflows=pathlib.Path(cls_args.workflows))
        )
    for str_msg in list_err:
        print(f"::error::{str_msg}", file=sys.stderr)
    print(f"findings={len(list_err)}")
    return 1 if list_err else 0


if __name__ == "__main__":
    sys.exit(main())
