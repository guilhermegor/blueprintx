"""Unit tests for the Databricks branch of the connection factory (fake ``pyodbc``)."""

from pathlib import Path
import shutil
import sqlite3
import sys
from unittest.mock import MagicMock

import pytest

from config import query_loader
from config.connection_db import build_connection


@pytest.fixture
def cls_pyodbc(monkeypatch: pytest.MonkeyPatch) -> MagicMock:
    """Select the Databricks backend and replace ``pyodbc`` with a fake.

    Parameters
    ----------
    monkeypatch : pytest.MonkeyPatch
        Sets the environment and the fake module.

    Returns
    -------
    MagicMock
        The fake ``pyodbc`` module.
    """
    cls_fake = MagicMock()
    cls_fake.connect.return_value = MagicMock(spec=sqlite3.Connection)
    monkeypatch.setitem(sys.modules, "pyodbc", cls_fake)
    monkeypatch.setenv("DB_BACKEND", "databricks")
    monkeypatch.setenv("DATABRICKS_DSN", "my_dsn")
    return cls_fake


def test_databricks_connects_through_the_dsn_with_autocommit(cls_pyodbc: MagicMock) -> None:
    """Only the DSN name is passed, and autocommit is on.

    Parameters
    ----------
    cls_pyodbc : MagicMock
        The fake ``pyodbc`` module.
    """
    build_connection()
    cls_pyodbc.connect.assert_called_once_with("DSN=my_dsn", autocommit=True)


@pytest.mark.parametrize("str_dsn", ["", "  ", "DSN=my_dsn", "my_dsn;PWD=x"])
def test_databricks_without_a_dsn_name_fails_before_connecting(
    cls_pyodbc: MagicMock, *, monkeypatch: pytest.MonkeyPatch, str_dsn: str
) -> None:
    """Anything but a DSN name is refused by variable name, before the driver sees it.

    Parameters
    ----------
    cls_pyodbc : MagicMock
        The fake ``pyodbc`` module.
    monkeypatch : pytest.MonkeyPatch
        Sets the value under test.
    str_dsn : str
        An empty value or a connection string.
    """
    monkeypatch.setenv("DATABRICKS_DSN", str_dsn)
    cls_pyodbc.connect.side_effect = AssertionError("the driver was reached")
    with pytest.raises(ValueError, match="DATABRICKS_DSN"):
        build_connection()


def test_databricks_loads_its_own_query(
    cls_pyodbc: MagicMock, *, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The query is found when ``queries/databricks/`` is the only engine directory.

    Parameters
    ----------
    cls_pyodbc : MagicMock
        The fake ``pyodbc`` module; the fixture also selects the backend.
    monkeypatch : pytest.MonkeyPatch
        Points the loader at the copied directory.
    tmp_path : pathlib.Path
        Receives the copy.
    """
    path_root = query_loader._PATH_QUERIES_ROOT
    shutil.copytree(path_root / "databricks", tmp_path / "databricks")
    monkeypatch.setattr(query_loader, "_PATH_QUERIES_ROOT", tmp_path)
    assert "LIMIT 1000" in query_loader.load_query("example_entity__select_active.sql")
