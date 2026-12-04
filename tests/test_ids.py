"""Tests for the short-handle store."""

from collections.abc import Iterator
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from mstodo_mcp import ids
from mstodo_mcp.ids import IdStore, UnknownTask

LETTERS = set("abcdefghjkmnpqrstuvwxyz")  # no i, l, o
ALLOWED = LETTERS | set("23456789")  # no 0, 1
LIST_A = "AQMkADAwATM0MDAAMS1iNTcxLWI2listA-AAAA="
LIST_B = "AQMkADAwATM0MDAAMS1iNTcxLWI2listB-AAAA="


def task_id(n: int) -> str:
    """A fake Graph task id: long, mixed case, with the punctuation real ids carry."""
    return (
        "AAMkAGVmMDEzMTM4LTZmYWUtNDdkNC1hMDZiLTU1OGY5OTZhYmY4OABGAAAAAAAiQ8W967B7TKBjgx9rVEURBwAi"
        f"IsqMbYjsT5e_{n:04d}-T7KzowPTAAAYbvZDAAA="
    )


TASK_1, TASK_2 = task_id(1), task_id(2)


@pytest.fixture
def store() -> Iterator[IdStore]:
    store = IdStore(":memory:")
    yield store
    store.close()


# --- handles -------------------------------------------------------------------------------


def test_same_task_keeps_its_handle(store: IdStore) -> None:
    handle = store.handle_for(LIST_A, TASK_1)
    assert store.handle_for(LIST_A, TASK_1) == handle
    assert store.resolve(handle) == (LIST_A, TASK_1)


def test_handles_are_short_and_start_with_a_letter(store: IdStore) -> None:
    handles = [store.handle_for(LIST_A, task_id(n)) for n in range(500)]
    assert len(set(handles)) == 500
    for handle in handles:
        assert len(handle) == 5
        assert handle[0] in LETTERS
        assert set(handle) <= ALLOWED


def test_initial_handle_depends_only_on_the_task_id(store: IdStore) -> None:
    # Pinned on purpose: a different derivation would re-letter tasks users already know.
    assert store.handle_for(LIST_A, "task-1") == "hcjj4"
    elsewhere = IdStore(":memory:")
    assert elsewhere.handle_for(LIST_B, "task-1") == "hcjj4"
    elsewhere.close()


def test_list_change_is_recorded(store: IdStore) -> None:
    handle = store.handle_for(LIST_A, TASK_1)
    assert store.handle_for(LIST_B, TASK_1) == handle
    assert store.resolve(handle) == (LIST_B, TASK_1)


def test_taken_handle_is_lengthened_until_free(
    store: IdStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ids, "_spell", lambda task_id: "abcdefghjk")
    handles = [store.handle_for(LIST_A, task_id(n)) for n in (1, 2, 3)]
    assert handles == ["abcde", "abcdef", "abcdefg"]
    assert store.resolve("abcdef") == (LIST_A, TASK_2)
    assert store.handle_for(LIST_A, TASK_2) == "abcdef"


# --- batches -------------------------------------------------------------------------------


def test_batch_answers_in_input_order(store: IdStore) -> None:
    pairs = [(LIST_B, task_id(7)), (LIST_A, task_id(3)), (LIST_B, task_id(9))]
    handles = store.handles_for(iter(pairs))  # any iterable will do
    assert [store.resolve(handle) for handle in handles] == pairs


def test_batch_matches_one_call_per_task(store: IdStore) -> None:
    pairs = [(LIST_A, task_id(n)) for n in range(200)]
    one_by_one = IdStore(":memory:")
    expected = [one_by_one.handle_for(*pair) for pair in pairs]
    one_by_one.close()
    assert store.handles_for(pairs) == expected  # first sight
    assert store.handles_for(pairs) == expected  # already known
    assert [store.handle_for(*pair) for pair in pairs] == expected


def test_batch_repeats_the_handle_of_a_task_listed_twice(store: IdStore) -> None:
    first, other, again = store.handles_for([(LIST_A, TASK_1), (LIST_A, TASK_2), (LIST_A, TASK_1)])
    assert first == again
    assert first != other


def test_batch_records_list_changes(store: IdStore) -> None:
    moved_earlier = store.handle_for(LIST_A, TASK_1)
    handles = store.handles_for([(LIST_B, TASK_1), (LIST_A, TASK_2), (LIST_B, TASK_2)])
    assert handles == [moved_earlier, handles[1], handles[1]]
    assert store.resolve(moved_earlier) == (LIST_B, TASK_1)
    assert store.resolve(handles[1]) == (LIST_B, TASK_2)  # the later entry of the batch wins


def test_batch_lengthens_handles_that_collide_inside_it(
    store: IdStore, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(ids, "_spell", lambda task_id: "abcdefghjk")
    batch = [(LIST_A, task_id(n)) for n in (1, 2, 1, 3)]
    assert store.handles_for(batch) == ["abcde", "abcdef", "abcde", "abcdefg"]


def test_empty_batch_gives_no_handles(store: IdStore) -> None:
    assert store.handles_for([]) == []


def test_failed_batch_registers_nothing(store: IdStore, monkeypatch: pytest.MonkeyPatch) -> None:
    # With a single five-character spelling the second new task finds no handle left to take.
    monkeypatch.setattr(ids, "_spell", lambda task_id: "abcde")
    with pytest.raises(RuntimeError, match="already taken"):
        store.handles_for([(LIST_A, TASK_1), (LIST_A, TASK_2)])
    with pytest.raises(UnknownTask):
        store.resolve(TASK_1)
    assert store.handle_for(LIST_A, TASK_2) == "abcde"  # the store still works, and kept nothing


# --- resolve -------------------------------------------------------------------------------


def test_resolve_accepts_the_full_graph_id(store: IdStore) -> None:
    store.handle_for(LIST_A, TASK_1)
    assert store.resolve(TASK_1) == (LIST_A, TASK_1)
    assert store.resolve(f" {TASK_1}\n") == (LIST_A, TASK_1)


def test_resolve_ignores_case_and_surrounding_whitespace(store: IdStore) -> None:
    handle = store.handle_for(LIST_A, TASK_1)
    assert store.resolve(f"  {handle.upper()}\n") == (LIST_A, TASK_1)


def test_unknown_reference_says_what_to_do(store: IdStore) -> None:
    with pytest.raises(UnknownTask) as error:
        store.resolve("abcde")
    assert str(error.value) == "Unknown task 'abcde'. Run find_tasks to look it up first."
    assert isinstance(error.value, LookupError)


# --- rebind and forget ---------------------------------------------------------------------


def test_rebind_points_the_old_handle_at_the_new_task(store: IdStore) -> None:
    handle = store.handle_for(LIST_A, TASK_1)
    store.rebind(handle, LIST_B, TASK_2)
    assert store.resolve(handle) == (LIST_B, TASK_2)
    assert store.handle_for(LIST_B, TASK_2) == handle
    with pytest.raises(UnknownTask):
        store.resolve(TASK_1)


def test_rebind_wins_over_a_handle_the_new_task_already_had(store: IdStore) -> None:
    handle = store.handle_for(LIST_A, TASK_1)
    stray = store.handle_for(LIST_B, TASK_2)  # the copy got listed before the rebind
    store.rebind(handle.upper(), LIST_B, TASK_2)
    assert store.handle_for(LIST_B, TASK_2) == handle
    assert store.resolve(handle) == (LIST_B, TASK_2)
    with pytest.raises(UnknownTask):
        store.resolve(stray)


def test_rebind_of_an_unknown_handle_changes_nothing(store: IdStore) -> None:
    known = store.handle_for(LIST_A, TASK_1)
    with pytest.raises(UnknownTask, match="zzzzz"):
        store.rebind("zzzzz", LIST_B, TASK_1)
    assert store.resolve(known) == (LIST_A, TASK_1)


def test_forget_drops_the_handle(store: IdStore) -> None:
    handle = store.handle_for(LIST_A, TASK_1)
    store.forget(f" {handle.upper()} ")
    for ref in (handle, TASK_1):
        with pytest.raises(UnknownTask):
            store.resolve(ref)
    store.forget(handle)  # already gone: nothing to do


def test_clear_drops_every_handle_and_the_store_goes_on_working(store: IdStore) -> None:
    first, second = store.handles_for([(LIST_A, TASK_1), (LIST_B, TASK_2)])
    store.clear()
    for ref in (first, second, TASK_1, TASK_2):
        with pytest.raises(UnknownTask):
            store.resolve(ref)
    assert store.handle_for(LIST_A, TASK_1) == first  # a handle depends only on the task id
    store.clear()
    store.clear()  # nothing left: nothing to do


# --- the file ------------------------------------------------------------------------------


def test_mappings_survive_a_reopen(tmp_path: Path) -> None:
    path = tmp_path / "ids.db"
    first = IdStore(path)
    handle = first.handle_for(LIST_A, TASK_1)
    first.close()
    second = IdStore(str(path))
    assert second.resolve(handle) == (LIST_A, TASK_1)
    assert second.handle_for(LIST_A, TASK_1) == handle
    second.close()


def test_missing_parent_directories_are_created(tmp_path: Path) -> None:
    path = tmp_path / "state" / "mstodo" / "ids.db"
    IdStore(path).close()
    assert path.is_file()


def test_stores_on_the_same_file_see_each_other(tmp_path: Path) -> None:
    # Two server processes, one per Claude session, share the file.
    one, two = IdStore(tmp_path / "ids.db"), IdStore(tmp_path / "ids.db")
    handle = one.handle_for(LIST_A, TASK_1)
    assert two.resolve(handle) == (LIST_A, TASK_1)
    assert two.handle_for(LIST_A, TASK_1) == handle
    two.forget(handle)
    with pytest.raises(UnknownTask):
        one.resolve(handle)
    one.close()
    two.close()


def test_concurrent_writers_agree_on_handles(tmp_path: Path) -> None:
    tasks = [task_id(n) for n in range(100)]

    def register_all(_: int) -> list[str]:
        store = IdStore(tmp_path / "ids.db")  # its own connection, as another process has
        try:
            return [store.handle_for(LIST_A, task) for task in tasks]
        finally:
            store.close()

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(register_all, range(4)))
    assert all(result == results[0] for result in results)
    assert len(set(results[0])) == len(tasks)


def test_one_store_can_be_shared_by_worker_threads(tmp_path: Path) -> None:
    # The MCP SDK runs synchronous tool functions on worker threads.
    store = IdStore(tmp_path / "ids.db")
    tasks = [task_id(n) for n in range(100)]
    with ThreadPoolExecutor(max_workers=8) as pool:
        handles = list(pool.map(lambda task: store.handle_for(LIST_A, task), tasks * 4))
    assert handles[:100] == handles[100:200] == handles[200:300] == handles[300:]
    assert len(set(handles)) == 100
    store.close()
