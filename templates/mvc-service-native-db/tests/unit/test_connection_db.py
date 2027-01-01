"""Unit tests for the Databricks branch of the connection factory (fake ``pyodbc``)."""

import sqlite3
import sys
from unittest.mock import MagicMock

import pytest

from config.connection_db import build_connection
from config.query_loader import load_query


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


def test_databricks_without_a_dsn_name_fails_before_connecting(
    cls_pyodbc: MagicMock, *, monkeypatch: pytest.MonkeyPatch
) -> None:
    """An empty ``DATABRICKS_DSN`` names the variable instead of reaching the driver.

    Parameters
    ----------
    cls_pyodbc : MagicMock
        The fake ``pyodbc`` module.
    monkeypatch : pytest.MonkeyPatch
        Empties the DSN name.
    """
    monkeypatch.setenv("DATABRICKS_DSN", "")
    with pytest.raises(ValueError, match="DATABRICKS_DSN"):
        build_connection()


def test_databricks_loads_its_own_query(cls_pyodbc: MagicMock) -> None:
    """The query is read from ``queries/databricks/``.

    Parameters
    ----------
    cls_pyodbc : MagicMock
        The fake ``pyodbc`` module; the fixture also selects the backend.
    """
    assert "LIMIT 1000" in load_query("example_entity__select_active.sql")
