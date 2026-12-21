"""Startup: logger and runtime constants.

All module-level names are initialised once at import time. Import this module
early (before any feature code) so every consumer shares the same instances.
"""

from collections.abc import Mapping
from datetime import datetime
from getpass import getuser
import os
from pathlib import Path
from socket import gethostname
import sys
import tempfile
from typing import TYPE_CHECKING

from dotenv import load_dotenv
import yaml

from config.env_config import resolve_config_path
from utils.logs import CreateLog
from utils.paths import is_windows_path


if TYPE_CHECKING:
    from typing import TypeVar

    _F = TypeVar("_F")

    def type_checker(fn: _F) -> _F:
        """Type-only stub — see src/utils/CLAUDE.md.

        Parameters
        ----------
        fn : _F
            The callable the runtime decorator would wrap.

        Returns
        -------
        _F
            ``fn`` unchanged; the runtime decorator is imported in the ``else`` branch.
        """
else:
    try:
        from utils.typing import type_checker
    except ModuleNotFoundError:
        from chassis.typing import type_checker


load_dotenv(override=True)

cls_create_log = CreateLog()

_CONFIG_DIR = Path(__file__).parent

USER: str = getuser()
HOSTNAME: str = gethostname()
ENVIRONMENT: str = os.getenv("ENV", "development").lower()
APP_NAME: str = os.getenv("APP_NAME", "app")

_dt_now = datetime.now()
_str_date = _dt_now.strftime("%Y%m%d")
_str_date_folder = _dt_now.strftime("%Y-%m-%d")
_str_time = _dt_now.strftime("%H%M%S")

_DICT_FALLBACK_OUTPUTS: dict[str, str] = {
    "log_name": "{app_name}_{environment}_{date}_{time}.log",
    "json_name": "{app_name}_{environment}_{date}_{time}.json",
    "txt_name": "{app_name}_{environment}_{date}_{time}.txt",
}

_str_config_error: str | None = None
YAML_OUTPUTS: dict[str, str] = {}
YAML_INPUTS: dict[str, object] = {}


@type_checker
def _require_mapping(str_label: str, *, obj_loaded: object) -> dict[object, object]:
    """Return a parsed YAML document, rejecting one that is not a mapping.

    Parameters
    ----------
    str_label : str
        The config's name, used in the error message.
    obj_loaded : object
        The value ``yaml.safe_load`` returned.

    Returns
    -------
    dict
        ``obj_loaded``, narrowed to the mapping it was checked to be.

    Raises
    ------
    TypeError
        If ``obj_loaded`` is not a ``dict``.
    """
    if not isinstance(obj_loaded, dict):
        raise TypeError(
            f"{str_label} config must be a YAML mapping, got {type(obj_loaded).__name__}"
        )
    return obj_loaded


@type_checker
def _require_string_template(dict_outputs: dict[object, object], *, str_key: str) -> None:
    """Reject an outputs mapping whose ``str_key`` is not a string.

    Parameters
    ----------
    dict_outputs : dict
        The parsed ``outputs`` mapping.
    str_key : str
        The filename-template key that must hold a string.

    Returns
    -------
    None

    Raises
    ------
    TypeError
        If the value under ``str_key`` is not a string.
    """
    if not isinstance(dict_outputs.get(str_key), str):
        raise TypeError(f"outputs config must define {str_key!r} as a string")


@type_checker
def _validate_outputs_templates(dict_outputs: dict[object, object]) -> None:
    """Require every filename template the run reads to be a string.

    Parameters
    ----------
    dict_outputs : dict
        The parsed ``outputs`` mapping.

    Returns
    -------
    None
    """
    for str_key in ("log_name", "json_name", "txt_name"):
        _require_string_template(dict_outputs, str_key=str_key)


@type_checker
def _validate_config(obj_outputs: object, *, obj_inputs: object) -> None:
    """Reject YAML documents that are not mappings or lack a filename template.

    Parameters
    ----------
    obj_outputs : object
        The parsed ``outputs`` document.
    obj_inputs : object
        The parsed ``inputs`` document.

    Returns
    -------
    None
    """
    dict_checked = _require_mapping("outputs", obj_loaded=obj_outputs)
    _require_mapping("inputs", obj_loaded=obj_inputs)
    _validate_outputs_templates(dict_checked)


try:
    YAML_OUTPUTS = yaml.safe_load(
        resolve_config_path(ENVIRONMENT, str_kind="outputs", path_dir=_CONFIG_DIR).read_text(
            encoding="utf-8"
        )
    )
    YAML_INPUTS = yaml.safe_load(
        resolve_config_path(ENVIRONMENT, str_kind="inputs", path_dir=_CONFIG_DIR).read_text(
            encoding="utf-8"
        )
    )
    _validate_config(YAML_OUTPUTS, obj_inputs=YAML_INPUTS)
except Exception as cls_exc:  # noqa: BLE001
    _str_config_error = f"{type(cls_exc).__name__}: {cls_exc}"
    YAML_OUTPUTS = dict(_DICT_FALLBACK_OUTPUTS)
    YAML_INPUTS = {}


@type_checker
def _resolve_out_dir() -> Path:
    r"""Resolve the run's output directory with a temp-dir fallback.

    Two safety nets keep import-time singletons from exploding off the production
    host: (1) a configured Windows network path (``A:\\...``) on a POSIX box
    (dev/CI) is unreachable, so write under the temp dir instead; (2) any
    ``mkdir`` failure (permissions, missing mount) also falls back to the temp dir.

    Returns
    -------
    Path
        An existing directory the process can write to.
    """
    str_base = str(YAML_INPUTS.get("daily_infos_base_path", "logs"))
    bool_dated = bool(YAML_INPUTS.get("daily_infos_dated", False))
    path_temp_root = Path(tempfile.gettempdir()) / (APP_NAME or "app")

    bool_unreachable = is_windows_path(str_base) and os.name != "nt"
    path_root = path_temp_root if bool_unreachable else Path(str_base).expanduser()

    path_dir = path_root / _str_date_folder if bool_dated else path_root
    try:
        path_dir.mkdir(parents=True, exist_ok=True)
    except OSError:
        path_dir = path_temp_root / _str_date_folder if bool_dated else path_temp_root
        path_dir.mkdir(parents=True, exist_ok=True)
    return path_dir


_out_dir = _resolve_out_dir()


@type_checker
def output_path(str_name_key: str) -> Path:
    """Build an output file path from an ``outputs.yaml`` filename template.

    Parameters
    ----------
    str_name_key : str
        Key in ``outputs.yaml`` (e.g. ``"log_name"``, ``"json_name"``, ``"xlsx_name"``).

    Returns
    -------
    Path
        Fully-qualified path under the run's output directory, timestamped to import time.
    """
    return _out_dir / YAML_OUTPUTS[str_name_key].format(
        environment=ENVIRONMENT, app_name=APP_NAME, user=USER, date=_str_date, time=_str_time
    )


@type_checker
def resolve_reference_spec(
    dict_inputs: Mapping[str, object], *, str_source: str
) -> Mapping[object, object] | None:
    """Resolve ``str_source``'s reference ("golden copy") spec, override-first then real-input.

    Generalises the ``_input_spec_for_source`` pattern (lesson
    ``config-reference-optional-override.md``, blueprintx#225) into a domain-neutral seam.
    ``inputs.yaml``'s ``reference_files`` block is an OPTIONAL OVERRIDE: it lists only the
    sources whose reference copy lives somewhere OTHER than the real input. Every other
    source's reference IS its real input, resolved by looking up the SAME ``str_source`` key
    at the top level of ``dict_inputs`` — so a project never restates a ``{dir, pattern}`` it
    already declared for the real file. A path is therefore declared exactly once: change the
    real input's spec and every source with no override follows automatically, instead of
    silently drifting out of step with a second, hand-mirrored copy.

    Parameters
    ----------
    dict_inputs : dict
        The loaded ``inputs.yaml`` mapping (``YAML_INPUTS`` at runtime).
    str_source : str
        The input's top-level key in ``inputs.yaml`` (e.g. ``"example_source"``).

    Returns
    -------
    Mapping or None
        The override spec when ``str_source`` is listed under ``reference_files``; otherwise
        the source's own real-input spec, when that key holds a mapping; otherwise ``None`` —
        the source has neither an override nor a real spec to fall back to.
    """
    dict_source = dict_inputs.get(str_source)
    dict_real = dict_source if isinstance(dict_source, dict) else None
    dict_overrides = dict_inputs.get("reference_files")
    if not isinstance(dict_overrides, dict):
        return dict_real
    dict_override = dict_overrides.get(str_source)
    return dict_override if isinstance(dict_override, dict) else dict_real


PATH_LOG: Path = output_path("log_name")
PATH_JSON: Path = output_path("json_name")
PATH_TXT: Path = output_path("txt_name")

DIR_PARENT: str = str(_out_dir)
LOGGER = cls_create_log.basic_conf(complete_path=str(PATH_LOG), basic_level="info")

if _str_config_error is not None:
    LOGGER.critical("Configuration could not be read: %s", _str_config_error)
    LOGGER.critical("Falling back to default output names; the run is aborted.")
    print(f"FATAL: configuration could not be read: {_str_config_error}", file=sys.stderr)
    print(f"Details were written to: {PATH_LOG}", file=sys.stderr)
    raise SystemExit(2)
