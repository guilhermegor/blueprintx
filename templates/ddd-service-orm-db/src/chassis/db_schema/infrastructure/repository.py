"""Generic SQLAlchemy repository implementation."""

from __future__ import annotations

import json

from sqlalchemy.orm import Session

from .base import Repository, generate_uuid
from .models import RecordModel


class SQLAlchemyRecordRepository(Repository[dict[str, object]]):
    """SQLAlchemy-based repository for Record entities.

    This repository provides CRUD operations using SQLAlchemy ORM.
    It works with any database supported by SQLAlchemy (PostgreSQL,
    MySQL, SQLite, Oracle, MSSQL, etc.).

    Parameters
    ----------
    session : Session
        SQLAlchemy session for database operations.

    Examples
    --------
    >>> from chassis.db_schema.infrastructure import DatabaseSession, SQLAlchemyRecordRepository
    >>> db = DatabaseSession(database_url="sqlite:///app.db")
    >>> db.create_tables()
    >>> with db.session() as session:
    ...     repo = SQLAlchemyRecordRepository(session)
    ...     stored = repo.add({"title": "Hello", "content": "World"})
    ...     session.commit()
    """

    def __init__(self, session: Session) -> None:
        """Bind the repository to a session.

        Parameters
        ----------
        session : Session
            SQLAlchemy session for database operations.
        """
        super().__init__(session)

    def add(self, entity: dict[str, object]) -> dict[str, object]:
        """Add a new record to the database.

        Parameters
        ----------
        entity : dict
            Dictionary containing record data.

        Returns
        -------
        dict
            Persisted record data, including the assigned ``id``.
        """
        record_id = entity.get("id") or generate_uuid()
        record = RecordModel(
            id=record_id,
            data=json.dumps(entity),
        )
        self.session.add(record)
        self.session.flush()
        return {**entity, "id": record.id}

    def get(self, entity_id: str) -> dict[str, object] | None:
        """Retrieve a record by ID.

        Parameters
        ----------
        entity_id : str
            Unique identifier of the record.

        Returns
        -------
        dict or None
            Record data if found, otherwise ``None``.
        """
        record = self.session.get(RecordModel, entity_id)
        if record is None:
            return None
        return json.loads(record.data) if record.data else {"id": record.id}

    def update(  # complexity-ok: two existence guards
        self, entity: dict[str, object]
    ) -> dict[str, object] | None:
        """Update an existing record.

        Parameters
        ----------
        entity : dict
            Dictionary containing record data with ``id`` field.

        Returns
        -------
        dict or None
            Updated record data if found, otherwise ``None``.
        """
        entity_id = entity.get("id")
        if not entity_id:
            return None

        record = self.session.get(RecordModel, entity_id)
        if record is None:
            return None

        record.data = json.dumps(entity)
        self.session.flush()
        return entity

    def delete(self, entity_id: str) -> bool:
        """Delete a record by ID.

        Parameters
        ----------
        entity_id : str
            Unique identifier of the record to delete.

        Returns
        -------
        bool
            ``True`` if record was deleted, ``False`` if not found.
        """
        record = self.session.get(RecordModel, entity_id)
        if record is None:
            return False
        self.session.delete(record)
        self.session.flush()
        return True

    def list_all(self) -> list[dict[str, object]]:
        """Retrieve all records.

        Returns
        -------
        list[dict]
            List of all record data dictionaries.
        """
        records = self.session.query(RecordModel).all()
        return [json.loads(r.data) if r.data else {"id": r.id} for r in records]
