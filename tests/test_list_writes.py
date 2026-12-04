"""The names a list may be given, checked without any server."""

import pytest

from mstodo_mcp.list_writes import free_name
from mstodo_mcp.model import TaskList

OTHERS = [
    TaskList(id="1", name="Tasks", wellknown="defaultList", is_shared=False, is_owner=True),
    TaskList(id="2", name="Straße", wellknown="none", is_shared=False, is_owner=True),
    TaskList(id="3", name="🛒 Groceries", wellknown="none", is_shared=True, is_owner=True),
    TaskList(id="4", name="🎉", wellknown="none", is_shared=False, is_owner=True),
]
TAKEN = 'A list called "{}" already exists; choose another name.'


def test_a_name_that_no_other_list_has_comes_back_trimmed():
    assert free_name("  Errands ", OTHERS) == "Errands"
    assert free_name("Tasks 2", OTHERS) == "Tasks 2"
    assert free_name("Tasks", []) == "Tasks"


@pytest.mark.parametrize("name", ["", "  ", "\t\n"])
def test_a_blank_name_is_refused(name):
    with pytest.raises(ValueError, match="The name of a list cannot be blank."):
        free_name(name, OTHERS)


@pytest.mark.parametrize(
    ("name", "existing"),
    [
        ("Tasks", "Tasks"),
        ("tasks", "Tasks"),
        (" TASKS ", "Tasks"),
        ("STRASSE", "Straße"),
        ("🎉", "🎉"),
    ],
)
def test_a_name_that_another_list_has_in_any_case_is_refused(name, existing):
    with pytest.raises(ValueError) as refusal:
        free_name(name, OTHERS)
    assert str(refusal.value) == TAKEN.format(existing)


@pytest.mark.parametrize(
    ("name", "existing"),
    [
        ("Groceries", "🛒 Groceries"),
        ("groceries!", "🛒 Groceries"),
        ("📦 GROCERIES", "🛒 Groceries"),
        ("✅ Tasks", "Tasks"),
        ("(strasse)", "Straße"),
    ],
)
def test_a_name_that_a_list_answers_to_without_what_is_around_it_is_refused(name, existing):
    """Else that bare name would no longer pick one list."""
    with pytest.raises(ValueError) as refusal:
        free_name(name, OTHERS)
    assert str(refusal.value) == TAKEN.format(existing)


@pytest.mark.parametrize("name", ["🎊", "🛒", "!!", "Groceries 2", "My Groceries", "Gro-ceries"])
def test_a_name_is_free_when_no_list_answers_to_it(name):
    """Two names of nothing but emoji or punctuation are the same only when they are equal."""
    assert free_name(name, OTHERS) == name
