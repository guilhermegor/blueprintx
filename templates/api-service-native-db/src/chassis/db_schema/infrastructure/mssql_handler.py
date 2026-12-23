"""Microsoft SQL Server implementation of the database handler using pyodbc."""

from __future__ import annotations

from contextlib import closing
import json
from pathlib import Path
from typing import cast


try:
    import pyodbc
except ImportError:  # pragma: no cover - optional dependency
    pyodbc = None

from chassis.db.domain.ports import DatabaseHandler, Record
from chassis.db.infrastructure.helpers import decode_record, ensure_id, validate_sql_identifier
from utils.dbapi import DbManagedConnection


class MSSQLDatabaseHandler(DatabaseHandler):
    """SQL Server handler using pyodbc.

    Parameters
    ----------
    connection_string : str
        ODBC connection string for ``pyodbc.connect``.
    table : str, optional
        Table name used for storage, by default ``"records"``.
    id_field : str, optional
        Identifier field name, by default ``"id"``.

    Raises
    ------
    ImportError
        If ``pyodbc`` is not installed when instantiating the handler.
    """

    def __init__(
        self, *, connection_string: str, table: str = "records", id_field: str = "id"
    ) -> None:
        """Validate the identifiers, keep the ODBC string and create the table.

        Parameters
        ----------
        connection_string : str
            ODBC connection string for ``pyodbc.connect``.
        table : str
            Table name used for storage (default ``"records"``).
        id_field : str
            Identifier field name (default ``"id"``).

        Raises
        ------
        ImportError
            If ``pyodbc`` is not installed.
        """
        if pyodbc is None:
            raise ImportError(
                "pyodbc is required for MSSQLDatabaseHandler; install it to use this backend."
            )
        self.connection_string = connection_string
        validate_sql_identifier(table, label="table")
        validate_sql_identifier(id_field, label="id_field")
        self.table = table
        self.id_field = id_field
        self._ensure_table()

    def create(self, record: Record) -> str:
        """Insert or update a record.

        Parameters
        ----------
        record : Record
            Data to persist; an ``id`` is generated if missing.

        Returns
        -------
        str
            Identifier assigned to the stored record.
        """
        record = ensure_id(record, id_field=self.id_field)
        payload = json.dumps(record)
        with closing(self._connect()) as conn, conn:
            cur = conn.cursor()
            cur.execute(
                f"MERGE {self.table} AS t USING (SELECT ? AS {self.id_field}, ? AS data) AS s "  # noqa: S608
                f"ON t.{self.id_field} = s.{self.id_field} "
                f"WHEN MATCHED THEN UPDATE SET data = s.data "
                f"WHEN NOT MATCHED THEN INSERT ({self.id_field}, data) "
                f"VALUES (s.{self.id_field}, s.data);",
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
            Stored record if found, else ``None``.
        """
        with closing(self._connect()) as conn, conn:
            cur = conn.cursor()
            cur.execute(f"SELECT data FROM {self.table} WHERE {self.id_field} = ?", (record_id,))  # noqa: S608
            row = cur.fetchone()
        if not row:
            return None
        return decode_record(row[0])

    def update(self, *, record_id: str, updates: Record) -> Record | None:
        """Merge updates into an existing record atomically.

        The read and the write share one transaction and the row is held by
        ``WITH (UPDLOCK, ROWLOCK)``, so a concurrent update cannot be lost. See
        ``templates/python-common/CLAUDE.md`` → "DatabaseHandler contract".

        Parameters
        ----------
        record_id : str
            Identifier of the record to update.
        updates : Record
            Partial payload containing fields to override.

        Returns
        -------
        Record or None
            Updated record when found, else ``None``.
        """
        with closing(self._connect()) as cls_conn, cls_conn:
            cls_cur = cls_conn.cursor()
            cls_cur.execute(
                f"SELECT data FROM {self.table} WITH (UPDLOCK, ROWLOCK) "  # noqa: S608
                f"WHERE {self.id_field} = ?",
                (record_id,),
            )
            tuple_row = cls_cur.fetchone()
            if tuple_row is None:
                return None
            dict_updated = {**decode_record(tuple_row[0]), **updates, self.id_field: record_id}
            cls_cur.execute(
                f"UPDATE {self.table} SET data = ? WHERE {self.id_field} = ?",  # noqa: S608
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
            ``True`` when a row was deleted, otherwise ``False``.
        """
        with closing(self._connect()) as conn, conn:
            cur = conn.cursor()
            cur.execute(f"DELETE FROM {self.table} WHERE {self.id_field} = ?", (record_id,))  # noqa: S608
            deleted = cur.rowcount > 0
            conn.commit()
        return deleted

    def backup(self, target_path: str | Path) -> Path:
        """Stream all records to a JSON file as a backup artifact.

        Parameters
        ----------
        target_path : str or Path
            Destination path for the JSON backup.

        Returns
        -------
        Path
            Path to the created backup file.
        """
        target = Path(target_path)
        target.parent.mkdir(parents=True, exist_ok=True)
        with target.open("w", encoding="utf-8") as handle, closing(self._connect()) as conn, conn:
            cur = conn.cursor()
            cur.execute(f"SELECT data FROM {self.table}")  # noqa: S608
            rows = (decode_record(row[0]) for row in cur)
            handle.write(json.dumps(list(rows), indent=2, ensure_ascii=False))
        return target

    def close(self) -> None:
        """Release resources (no-op, connections are per-call)."""

    def _connect(self) -> DbManagedConnection:
        """Create a pyodbc connection using the configured connection string.

        Returns
        -------
        DbManagedConnection
            An open connection; the caller closes it.
        """
        return cast(DbManagedConnection, pyodbc.connect(self.connection_string))

    def _ensure_table(self) -> None:
        """Create the backing table when it does not exist."""
        with closing(self._connect()) as conn, conn:
            cur = conn.cursor()
            cur.execute(
                f"""
                IF NOT EXISTS (SELECT * FROM sysobjects WHERE name='{self.table}' AND xtype='U')
                BEGIN
                    CREATE TABLE {self.table} (
                        {self.id_field} NVARCHAR(255) PRIMARY KEY,
                        data NVARCHAR(MAX) NOT NULL
                    );
                END
                """  # noqa: S608
            )
            conn.commit()
