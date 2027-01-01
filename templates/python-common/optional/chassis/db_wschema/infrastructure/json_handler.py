"""JSON-file implementation of the storage handler for local storage."""

from __future__ import annotations

import json
from pathlib import Path
import shutil

from chassis.db.domain.ports import DatabaseHandler, Record
from chassis.db.infrastructure.helpers import ensure_id
from chassis.db_wschema.infrastructure.row_ops import apply_update, find_row


class JSONDatabaseHandler(DatabaseHandler):
    """Simple JSON-file storage for development and demos.

    Parameters
    ----------
    file_path : str or Path
        Location of the JSON file.
    id_field : str, optional
        Identifier field name, by default ``"id"``.
    """

    def __init__(self, *, file_path: str | Path, id_field: str = "id") -> None:
        """Open the store, creating it on first use.

        Parameters
        ----------
        file_path : str or Path
            Location of the JSON file.
        id_field : str, optional
            Identifier field name, by default ``"id"``.
        """
        self.file_path = Path(file_path)
        self.file_path.parent.mkdir(parents=True, exist_ok=True)
        self.id_field = id_field
        if not self.file_path.exists():
            self.file_path.write_text("[]", encoding="utf-8")

    def create(self, record: Record) -> str:
        """Persist a record to the JSON store.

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
        list_rows = self._read_all()
        list_rows.append(record)
        self._write_all(list_rows)
        return str(record[self.id_field])

    def read(self, record_id: str) -> Record | None:
        """Fetch a record by its identifier.

        Parameters
        ----------
        record_id : str
            Identifier to look up.

        Returns
        -------
        Record or None
            Stored record when present, otherwise ``None``.
        """
        return find_row(self._read_all(), str_id_field=self.id_field, record_id=record_id)

    def update(self, *, record_id: str, updates: Record) -> Record | None:
        """Update an existing record.

        Parameters
        ----------
        record_id : str
            Identifier of the record to update.
        updates : Record
            Partial payload containing fields to merge.

        Returns
        -------
        Record or None
            Updated record when found, otherwise ``None``.
        """
        list_rows, dict_updated = apply_update(
            self._read_all(), str_id_field=self.id_field, record_id=record_id, dict_updates=updates
        )
        if dict_updated is not None:
            self._write_all(list_rows)
        return dict_updated

    def delete(self, record_id: str) -> bool:
        """Delete a record from the JSON file.

        Parameters
        ----------
        record_id : str
            Identifier of the record to remove.

        Returns
        -------
        bool
            ``True`` when a record was deleted, ``False`` otherwise.
        """
        list_rows = self._read_all()
        list_remaining = [r for r in list_rows if str(r.get(self.id_field)) != str(record_id)]
        if len(list_remaining) == len(list_rows):
            return False
        self._write_all(list_remaining)
        return True

    def backup(self, target_path: str | Path) -> Path:
        """Create a file copy as a backup artifact.

        Parameters
        ----------
        target_path : str or Path
            Where to copy the store.

        Returns
        -------
        Path
            The copy's path.
        """
        path_target = Path(target_path)
        path_target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(self.file_path, path_target)
        return path_target

    def close(self) -> None:
        """No-op for file-based storage."""

    def _read_all(self) -> list[Record]:
        """Load all records from disk.

        Returns
        -------
        list of Record
            Records contained in the JSON file.
        """
        if not self.file_path.exists():
            return []
        str_content = self.file_path.read_text(encoding="utf-8")
        return list(json.loads(str_content)) if str_content.strip() else []

    def _write_all(self, rows: list[Record]) -> None:
        """Write all records to disk, replacing existing content.

        Parameters
        ----------
        rows : list of Record
            Records to persist.
        """
        self.file_path.write_text(json.dumps(rows, indent=2, ensure_ascii=False), encoding="utf-8")
