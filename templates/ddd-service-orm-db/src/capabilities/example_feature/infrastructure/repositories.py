"""Concrete repository implementations for the example feature."""

from __future__ import annotations

from collections.abc import Iterable

from capabilities.example_feature.domain.entities import Note
from chassis.typing import TypeChecker


class InMemoryNoteRepository(metaclass=TypeChecker):
    """In-memory repository for quick starts and tests."""

    def __init__(self) -> None:
        """Start with no stored notes."""
        self._dict_items: dict[str, Note] = {}

    def add(self, cls_note: Note) -> Note:
        """Persist a note and return it.

        Parameters
        ----------
        cls_note : Note
            The note to store, keyed by its id.

        Returns
        -------
        Note
            The stored note.
        """
        self._dict_items[cls_note.id] = cls_note
        return cls_note

    def get(self, str_note_id: str) -> Note | None:
        """Return the note with the given id, or None.

        Parameters
        ----------
        str_note_id : str
            The id of the note to fetch.

        Returns
        -------
        Note or None
            The note, or ``None`` when no note has that id.
        """
        return self._dict_items.get(str_note_id)

    def list(self) -> Iterable[Note]:
        """Return a SNAPSHOT of all stored notes.

        ⚠️ A live ``dict_values`` view is iterated by the caller AFTER this returns, so a
        concurrent ``add`` raises ``RuntimeError: dictionary changed size during
        iteration``. Returning a tuple copy makes iteration safe against later adds.

        Returns
        -------
        Iterable of Note
            A tuple copy of the stored notes, safe to iterate while others are added.
        """
        return tuple(self._dict_items.values())
