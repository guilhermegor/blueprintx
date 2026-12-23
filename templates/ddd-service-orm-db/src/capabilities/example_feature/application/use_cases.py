"""Domain use-cases for the example_feature capability.

Operate exclusively on domain entities and port interfaces — no DTOs, no I/O libs.
"""

from __future__ import annotations

from capabilities.example_feature.domain.entities import Note
from capabilities.example_feature.domain.ports import NoteRepository


class CreateNote:
    """Persist a new note via the repository port."""

    def __init__(self, cls_repo: NoteRepository) -> None:
        """Keep the repository the note is saved through.

        Parameters
        ----------
        cls_repo : NoteRepository
            The repository port that persists notes.
        """
        self._cls_repo = cls_repo

    def execute(self, cls_note: Note) -> Note:
        """Save and return the persisted note.

        Parameters
        ----------
        cls_note : Note
            The note to persist.

        Returns
        -------
        Note
            The note as stored by the repository.
        """
        return self._cls_repo.add(cls_note)


class ListNotes:
    """Retrieve all notes from the repository."""

    def __init__(self, cls_repo: NoteRepository) -> None:
        """Keep the repository the notes are read from.

        Parameters
        ----------
        cls_repo : NoteRepository
            The repository port that lists notes.
        """
        self._cls_repo = cls_repo

    def execute(self) -> list[Note]:
        """Return all stored notes.

        Returns
        -------
        list of Note
            Every note the repository holds.
        """
        return list(self._cls_repo.list())
