"""MySQL implementation of the database handler using mysql-connector-python."""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
from typing import cast
from urllib.parse import unquote_plus, urlparse


try:
    import mysql.connector as mysql_connector
except ImportError:  # pragma: no cover - optional dependency
    mysql_connector = None  # type: ignore[assignment]

from chassis.db.domain.ports import DatabaseHandler, Record
from chassis.db.infrastructure.helpers import (
    DsnParts,
    decode_record,
    ensure_id,
    validate_not_flag,
    validate_sql_identifier,
)
from utils.dbapi import DbManagedConnection


class MySQLDatabaseHandler(DatabaseHandler):
    """MySQL handler using mysql-connector-python.

    Parameters
    ----------
    dsn : str
        Connection string for mysql-connector.
    table : str, optional
        Table name used for storage, by default ``"records"``.
    id_field : str, optional
        Identifier field name, by default ``"id"``.

    Raises
    ------
    ImportError
        If ``mysql-connector-python`` is not installed when instantiating the handler.
    """

    def __init__(self, *, dsn: str, table: str = "records", id_field: str = "id") -> None:
        """Validate the identifiers, parse the DSN and create the backing table.

        Parameters
        ----------
        dsn : str
            Connection string for mysql-connector.
        table : str
            Table name used for storage (default ``"records"``).
        id_field : str
            Identifier field name (default ``"id"``).

        Raises
        ------
        ImportError
            If ``mysql-connector-python`` is not installed.
        """
        if mysql_connector is None:
            raise ImportError(
                "mysql-connector-python is required for MySQLDatabaseHandler; "
                "install it to use this backend."
            )
        self.dsn = dsn
        validate_sql_identifier(table, label="table")
        validate_sql_identifier(id_field, label="id_field")
        self.table = table
        self.id_field = id_field
        parsed = self._parse_dsn(dsn)
        self.connection_kwargs: DsnParts = {
            "user": parsed.get("user"),
            "password": parsed.get("password"),
            "host": parsed.get("host", "localhost"),
            "port": parsed.get("port", 3306),
            "database": parsed.get("database"),
        }
        self.host = self.connection_kwargs["host"] or "localhost"
        self.port = int(self.connection_kwargs["port"] or 3306)
        self.user = self.connection_kwargs["user"] or "root"
        self.password = self.connection_kwargs["password"] or ""
        self.dbname = self.connection_kwargs["database"] or "app"
        validate_not_flag(self.dbname, label="database name")
        self._ensure_table()

    def create(self, record: Record) -> str:
        """Insert or update a record using an upsert.

        Parameters
        ----------
        record : Record
            Data to persist.

        Returns
        -------
        str
            Identifier assigned to the stored record.
        """
        record = ensure_id(record, id_field=self.id_field)
        payload = json.dumps(record)
        with self._connect() as conn:
            cur = conn.cursor()
            cur.execute(
                f"INSERT INTO {self.table} ({self.id_field}, data) VALUES (%s, %s) "  # noqa: S608
                f"ON DUPLICATE KEY UPDATE data = VALUES(data)",
                (record[self.id_field], payload),
            )
            conn.commit()
        return str(record[self.id_field])

    def read(self, record_id: str) -> Record | None:
        """Fetch a record by identifier.

        Parameters
        ----------
        record_id : str
            Identifier to look up.

        Returns
        -------
        Record or None
            Stored record when present, otherwise ``None``.
        """
        with self._connect() as conn:
            cur = conn.cursor()
            cur.execute(
                f"SELECT data FROM {self.table} WHERE {self.id_field} = %s",  # noqa: S608
                (record_id,),
            )
            row = cur.fetchone()
        if not row:
            return None
        return decode_record(row[0])

    def update(self, *, record_id: str, updates: Record) -> Record | None:
        """Update an existing record atomically.

        The read and the write share one transaction and the row is held by
        ``SELECT … FOR UPDATE``, so a concurrent update cannot be lost. See
        ``templates/python-common/CLAUDE.md`` → "DatabaseHandler contract".

        Parameters
        ----------
        record_id : str
            Identifier of the record to update.
        updates : Record
            Fields to merge into the existing record.

        Returns
        -------
        Record or None
            Updated record when it exists, otherwise ``None``.
        """
        with self._connect() as cls_conn:
            cls_cur = cls_conn.cursor()
            cls_cur.execute(
                f"SELECT data FROM {self.table} WHERE {self.id_field} = %s FOR UPDATE",  # noqa: S608
                (record_id,),
            )
            tuple_row = cls_cur.fetchone()
            if tuple_row is None:
                return None
            dict_updated = {**decode_record(tuple_row[0]), **updates, self.id_field: record_id}
            cls_cur.execute(
                f"UPDATE {self.table} SET data = %s WHERE {self.id_field} = %s",  # noqa: S608
                (json.dumps(dict_updated), record_id),
            )
            cls_conn.commit()
        return dict_updated

    def delete(self, record_id: str) -> bool:
        """Delete a record by identifier.

        Parameters
        ----------
        record_id : str
            Identifier of the record to remove.

        Returns
        -------
        bool
            ``True`` when a record was deleted, ``False`` otherwise.
        """
        with self._connect() as conn:
            cur = conn.cursor()
            cur.execute(
                f"DELETE FROM {self.table} WHERE {self.id_field} = %s",  # noqa: S608
                (record_id,),
            )
            deleted = cur.rowcount > 0
            conn.commit()
        return deleted

    def backup(self, target_path: str | Path) -> Path:  # complexity-ok: dump + error translation
        """Create a MySQL backup using mysqldump.

        Parameters
        ----------
        target_path : str | Path
            Destination file; its parent directory is created.

        Returns
        -------
        Path
            The path of the written dump.

        Raises
        ------
        RuntimeError
            If ``mysqldump`` is not on ``PATH`` or exits non-zero.
        """
        target = Path(target_path)
        target.parent.mkdir(parents=True, exist_ok=True)

        env = os.environ.copy()
        if self.password:
            env["MYSQL_PWD"] = self.password

        command = [
            "mysqldump",
            "-h",
            self.host,
            "-P",
            str(self.port),
            "-u",
            self.user,
            self.dbname,
        ]

        try:
            with target.open("w", encoding="utf-8") as handle:
                subprocess.run(command, stdout=handle, check=True, env=env)  # noqa: S603
        except FileNotFoundError as err:
            raise RuntimeError(
                "mysqldump is required for MySQL backups but was not found in PATH"
            ) from err
        except subprocess.CalledProcessError as err:
            raise RuntimeError(f"mysqldump failed with exit code {err.returncode}") from err

        return target

    def close(self) -> None:
        """No-op because connections are created per call."""

    def _connect(self) -> DbManagedConnection:
        """Create a mysql-connector connection using the parsed DSN.

        Returns
        -------
        DbManagedConnection
            An open connection; the caller closes it.
        """
        return cast(DbManagedConnection, mysql_connector.connect(**self.connection_kwargs))

    def _ensure_table(self) -> None:
        """Create the backing table when it does not exist."""
        with self._connect() as conn:
            cur = conn.cursor()
            cur.execute(
                f"""
                CREATE TABLE IF NOT EXISTS {self.table} (
                    {self.id_field} VARCHAR(255) PRIMARY KEY,
                    data JSON NOT NULL
                )
                """
            )
            conn.commit()

    @staticmethod
    def _parse_dsn(dsn: str) -> DsnParts:
        """Parse a MySQL DSN into keyword arguments for mysql-connector.

        Parameters
        ----------
        dsn : str
            The connection string, e.g. ``mysql://user:pw@host:3306/db``.

        Returns
        -------
        DsnParts
            ``user``, ``password``, ``host``, ``port`` and ``database``, each falling back
            to its ``DB_*`` variable.
        """
        parsed = urlparse(dsn)
        return {
            "user": unquote_plus(parsed.username) if parsed.username else os.getenv("DB_USER"),
            "password": unquote_plus(parsed.password)
            if parsed.password
            else os.getenv("DB_PASSWORD"),
            "host": parsed.hostname or os.getenv("DB_HOST", "localhost"),
            "port": parsed.port or int(os.getenv("DB_PORT", "3306")),
            "database": parsed.path.lstrip("/") or os.getenv("DB_NAME"),
        }
