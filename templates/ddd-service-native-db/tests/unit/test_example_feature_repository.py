"""``InMemoryNoteRepository.list`` hands out a snapshot, not a live view (#1411)."""

from __future__ import annotations

from capabilities.example_feature.domain.entities import Note
from capabilities.example_feature.infrastructure.repositories import InMemoryNoteRepository


def test_adding_a_note_while_iterating_list_does_not_raise() -> None:
    """Adding a note mid-iteration of ``list()`` leaves the iteration intact.

    A live ``dict_values`` view raises ``RuntimeError: dictionary changed size during
    iteration`` here.
    """
    cls_repo = InMemoryNoteRepository()
    cls_repo.add(Note(title="first"))
    list_seen = []
    for cls_note in cls_repo.list():
        cls_repo.add(Note(title="second"))
        list_seen.append(cls_note.title)
    assert list_seen == ["first"]
