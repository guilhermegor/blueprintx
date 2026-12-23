"""Example service-style model.

Demonstrates the MVC model pattern with native drivers: take a DB-API connection, issue raw
SQL, and hand the cursor to the frame seam. Copy this file per domain entity and adapt the
table name and columns.

Note what this file does NOT do: it never calls the pandas API. ``pandas`` appears only as
the return **annotation**, which is the vocabulary the layers agree on — the construction
lives in ``utils.frames``. Copying this file therefore propagates the boundary rather than a
direct vendor call, which is the point of a reference example.
"""

from __future__ import annotations

import re

import pandas as pd

from utils.dbapi import DbConnection
from utils.frames import from_cursor
from utils.typing import TypeChecker


_DICT_DTYPES: dict[str, str] = {"id": "int64", "title": "str"}

RE_SQL_IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


class ExampleEntity(metaclass=TypeChecker):
    """Read/write access to a single example table.

    Parameters
    ----------
    cls_connection : DbConnection
        An open DB-API 2.0 connection (see :func:`config.connection_db.build_connection`).
    str_table : str, optional
        Table name to operate on, by default ``"example"``.

    Raises
    ------
    ValueError
        When ``str_table`` is not ``[A-Za-z_][A-Za-z0-9_]*``.
    """

    def __init__(self, cls_connection: DbConnection, *, str_table: str = "example") -> None:
        """Validate the table name and keep the connection.

        Parameters
        ----------
        cls_connection : DbConnection
            An open DB-API 2.0 connection.
        str_table : str
            Table name to operate on.

        Raises
        ------
        ValueError
            When ``str_table`` is not ``[A-Za-z_][A-Za-z0-9_]*``.
        """
        if not RE_SQL_IDENTIFIER.fullmatch(str_table):
            raise ValueError(f"str_table must match [A-Za-z_][A-Za-z0-9_]* (got {str_table!r})")
        self.cls_connection = cls_connection
        self.str_table = str_table

    def ensure_table(self) -> None:
        """Create the example table if it does not already exist."""
        cls_cursor = self.cls_connection.cursor()
        # noqa justified: str_table was validated against RE_SQL_IDENTIFIER in __init__.
        cls_cursor.execute(  # noqa: S608
            f"CREATE TABLE IF NOT EXISTS {self.str_table} "
            "(id INTEGER PRIMARY KEY, title TEXT NOT NULL)"
        )
        self.cls_connection.commit()
        cls_cursor.close()

    def insert(self, str_title: str) -> None:
        """Insert one row into the example table.

        Parameters
        ----------
        str_title : str
            Value for the ``title`` column.
        """
        cls_cursor = self.cls_connection.cursor()
        # noqa justified: str_table was validated against RE_SQL_IDENTIFIER in __init__.
        cls_cursor.execute(
            f"INSERT INTO {self.str_table} (title) VALUES (?)",  # noqa: S608
            (str_title,),
        )
        self.cls_connection.commit()
        cls_cursor.close()

    def fetch_all(self) -> pd.DataFrame:
        """Read every row from the example table into a DataFrame.

        Returns
        -------
        pd.DataFrame
            One row per record, every declared column typed.
        """
        cls_cursor = self.cls_connection.cursor()
        try:
            cls_cursor.execute(f"SELECT * FROM {self.str_table}")  # noqa: S608
            return from_cursor(cls_cursor, dict_dtypes=_DICT_DTYPES)
        finally:
            cls_cursor.close()
