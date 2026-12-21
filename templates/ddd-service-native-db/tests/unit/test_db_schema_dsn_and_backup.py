"""DSN composition and SQLite backup regression tests for the ``db_schema`` chassis (#1411).

Two defects the API tier already fixed:

1. ``_compose_dsn`` built SQLAlchemy URLs for SQL Server and Oracle, but those handlers pass the
   value straight to ``pyodbc.connect`` / ``oracledb.connect``; and it put credentials into the
   URL unescaped, so a password holding ``@``, ``/`` or ``:`` broke the URL parse.
2. ``SQLiteDatabaseHandler.backup`` copied the file with ``shutil.copy2``, which misses
   committed pages that still live in the ``-wal`` file.
"""

from __future__ import annotations

from contextlib import closing
import importlib
from pathlib import Path
import sqlite3

import pytest

from chassis.db_schema.application.database_factory import _compose_dsn
from chassis.db_schema.infrastructure.sqlite_handler import SQLiteDatabaseHandler


STR_AWKWARD_VALUE = "p@ss/w:rd+ x"
STR_PLAIN_VALUE = "p"
STR_PLUS_VALUE = "a+b"
STR_RECORD_ID = "r1"


@pytest.fixture
def env_db(*, monkeypatch: pytest.MonkeyPatch) -> pytest.MonkeyPatch:
    """Pin every variable ``_compose_dsn`` reads.

    Parameters
    ----------
    monkeypatch : pytest.MonkeyPatch
        Pytest's environment patcher.

    Returns
    -------
    pytest.MonkeyPatch
        The patcher, for tests that override one more variable.
    """
    for str_key, str_value in {
        "DB_USER": "u",
        "DB_PASSWORD": STR_PLAIN_VALUE,
        "DB_HOST": "h",
        "DB_NAME": "app",
        "DB_SERVICE": "svc",
        "DB_ODBC_DRIVER": "ODBC Driver 17 for SQL Server",
    }.items():
        monkeypatch.setenv(str_key, str_value)
    monkeypatch.delenv("DB_PORT", raising=False)
    return monkeypatch


def test_mssql_dsn_is_an_odbc_connection_string(*, env_db: pytest.MonkeyPatch) -> None:
    """The SQL Server DSN is the ODBC string ``pyodbc.connect`` takes, not a URL.

    Parameters
    ----------
    env_db : pytest.MonkeyPatch
        Pinned environment.
    """
    assert _compose_dsn("mssql") == (
        "DRIVER={ODBC Driver 17 for SQL Server};SERVER=h,1433;DATABASE=app;UID={u};PWD={p}"
    )


def test_oracle_dsn_is_host_port_service(*, env_db: pytest.MonkeyPatch) -> None:
    """The Oracle DSN is the ``host:port/service`` form ``oracledb.connect`` takes.

    Parameters
    ----------
    env_db : pytest.MonkeyPatch
        Pinned environment.
    """
    assert _compose_dsn("oracle") == "h:1521/svc"


def test_mssql_dsn_escapes_semicolon_and_brace_in_password(*, env_db: pytest.MonkeyPatch) -> None:
    """A ``;`` or ``}`` in the password stays inside its braced ODBC value.

    Parameters
    ----------
    env_db : pytest.MonkeyPatch
        Pinned environment.
    """
    env_db.setenv("DB_PASSWORD", "a;b}c")
    assert _compose_dsn("mssql").endswith("UID={u};PWD={a;b}}c}")


def test_postgresql_dsn_encodes_space_as_percent_20(*, env_db: pytest.MonkeyPatch) -> None:
    """A space is written as ``%20``, because libpq decodes only ``%XX`` and not ``+``.

    Parameters
    ----------
    env_db : pytest.MonkeyPatch
        Pinned environment.
    """
    env_db.setenv("DB_PASSWORD", "a b")
    assert ":a%20b@" in _compose_dsn("postgresql")


@pytest.mark.parametrize(
    ("str_module", "str_class"),
    [
        ("postgres_handler", "PostgresDatabaseHandler"),
        ("mysql_handler", "MySQLDatabaseHandler"),
        ("mariadb_handler", "MariaDBDatabaseHandler"),
    ],
)
def test_literal_plus_in_raw_dsn_is_kept(*, str_module: str, str_class: str) -> None:
    """A ``+`` in a hand-written ``DB_DSN`` password is a plus, not a space.

    Parameters
    ----------
    str_module : str
        Handler module under ``chassis.db_schema.infrastructure``.
    str_class : str
        Handler class in that module.
    """
    cls_handler = getattr(
        importlib.import_module(f"chassis.db_schema.infrastructure.{str_module}"), str_class
    )
    dict_parts = cls_handler._parse_dsn(f"scheme://u:{STR_PLUS_VALUE}@h/db")
    assert dict_parts["password"] == STR_PLUS_VALUE


@pytest.mark.parametrize(
    ("str_backend", "str_module", "str_class"),
    [
        ("postgresql", "postgres_handler", "PostgresDatabaseHandler"),
        ("mysql", "mysql_handler", "MySQLDatabaseHandler"),
        ("mariadb", "mariadb_handler", "MariaDBDatabaseHandler"),
    ],
)
def test_awkward_password_survives_compose_then_parse(
    *, env_db: pytest.MonkeyPatch, str_backend: str, str_module: str, str_class: str
) -> None:
    """A password with URL metacharacters round-trips through compose and the handler parse.

    Parameters
    ----------
    env_db : pytest.MonkeyPatch
        Pinned environment.
    str_backend : str
        Backend name passed to ``_compose_dsn``.
    str_module : str
        Handler module under ``chassis.db_schema.infrastructure``.
    str_class : str
        Handler class in that module.
    """
    env_db.setenv("DB_PASSWORD", STR_AWKWARD_VALUE)
    cls_handler = getattr(
        importlib.import_module(f"chassis.db_schema.infrastructure.{str_module}"), str_class
    )
    dict_parts = cls_handler._parse_dsn(_compose_dsn(str_backend))
    assert dict_parts["password"] == STR_AWKWARD_VALUE


@pytest.fixture
def path_wal_db(*, tmp_path: Path) -> object:
    """Yield a WAL-mode database whose committed row has not been checkpointed.

    A second connection holds a read open, which stops SQLite checkpointing the ``-wal`` file
    into the main file when the writing connection closes.

    Parameters
    ----------
    tmp_path : Path
        Pytest's per-test directory.

    Yields
    ------
    Path
        Path of the database file.
    """
    path_db = tmp_path / "live.db"
    cls_handler = SQLiteDatabaseHandler(db_path=path_db)
    with closing(sqlite3.connect(path_db)) as cls_conn:
        cls_conn.execute("PRAGMA journal_mode=WAL")
    cls_holder = sqlite3.connect(path_db)
    cls_holder.execute("BEGIN")
    cls_holder.execute("SELECT count(*) FROM records").fetchall()
    cls_handler.create({"id": STR_RECORD_ID, "alpha": "committed"})
    yield path_db
    cls_holder.close()


def test_backup_contains_row_committed_only_in_wal(*, path_wal_db: Path, tmp_path: Path) -> None:
    """The backup holds a row that is committed but still sits in the ``-wal`` file.

    Parameters
    ----------
    path_wal_db : Path
        Live WAL-mode database.
    tmp_path : Path
        Pytest's per-test directory.
    """
    path_copy = SQLiteDatabaseHandler(db_path=path_wal_db).backup(tmp_path / "copy.db")
    assert SQLiteDatabaseHandler(db_path=path_copy).read(STR_RECORD_ID) == {
        "id": STR_RECORD_ID,
        "alpha": "committed",
    }


def test_backup_onto_the_live_database_is_rejected(*, path_wal_db: Path) -> None:
    """Backing up onto the live file raises instead of waiting on its own lock.

    Parameters
    ----------
    path_wal_db : Path
        Live WAL-mode database.
    """
    with pytest.raises(ValueError, match="must differ"):
        SQLiteDatabaseHandler(db_path=path_wal_db).backup(path_wal_db)


def test_backup_taken_during_open_write_transaction_passes_integrity_check(
    *, path_wal_db: Path, tmp_path: Path
) -> None:
    """A backup taken while the source holds an uncommitted write opens and is intact.

    Parameters
    ----------
    path_wal_db : Path
        Live WAL-mode database.
    tmp_path : Path
        Pytest's per-test directory.
    """
    with closing(sqlite3.connect(path_wal_db)) as cls_writer:
        cls_writer.execute("BEGIN IMMEDIATE")
        cls_writer.execute("INSERT INTO records VALUES ('r2', '{}')")
        path_copy = SQLiteDatabaseHandler(db_path=path_wal_db).backup(tmp_path / "copy.db")
        cls_writer.rollback()
    with closing(sqlite3.connect(path_copy)) as cls_conn:
        assert cls_conn.execute("PRAGMA integrity_check").fetchone() == ("ok",)
