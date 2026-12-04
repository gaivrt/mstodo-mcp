"""Steps: how they are shown, how a reference names one, and what an edit asks of Graph."""

import pytest

from mstodo_mcp import steps
from mstodo_mcp.items import StepRename
from mstodo_mcp.model import Step

RECEIPTS = Step("s1", "Collect receipts", True)
FORM = Step("s2", "Fill in the form", False)
SEND = Step("s3", "Send it", False)
THREE = (RECEIPTS, FORM, SEND)
NOT_WITH_REMOVE = "a step that is removed cannot be changed in the same call."


def texts(changes: list[steps.Change]) -> list[str]:
    return [change.text for change in changes]


def refusal(current: tuple[Step, ...], **asked) -> str:
    with pytest.raises(ValueError) as refused:
        steps.plan(current, **asked)
    return str(refused.value)


# --- how steps are shown -----------------------------------------------------------------


def test_steps_are_shown_with_the_numbers_they_are_named_by():
    assert steps.block(THREE) == [
        "Steps (1/3 done):",
        "  1. [x] Collect receipts",
        "  2. [ ] Fill in the form",
        "  3. [ ] Send it",
    ]
    assert steps.block(THREE[:1], "Steps now") == [
        "Steps now (1/1 done):",
        "  1. [x] Collect receipts",
    ]
    assert steps.block(()) == []
    assert (
        steps.mark(RECEIPTS) == "[x] Collect receipts"
        and steps.mark(FORM) == "[ ] Fill in the form"
    )


# --- what an edit asks of Graph ----------------------------------------------------------


def test_the_changes_come_in_the_order_they_are_sent():
    changes = steps.plan(
        THREE,
        add=["Archive the receipts", " File it "],
        check=[2],
        uncheck=["collect receipts"],
        rename=[StepRename(step=2, name=" Fill in the online form ")],
        remove=["Send it"],
    )
    assert [(change.text, change.method, change.step, change.body) for change in changes] == [
        (
            'rename step 2 "Fill in the form" to "Fill in the online form"',
            "PATCH",
            FORM,
            {"displayName": "Fill in the online form"},
        ),
        ('check step 2 "Fill in the form"', "PATCH", FORM, {"isChecked": True}),
        ('uncheck step 1 "Collect receipts"', "PATCH", RECEIPTS, {"isChecked": False}),
        ('remove step 3 "Send it"', "DELETE", SEND, None),
        ('add "Archive the receipts"', "POST", None, {"displayName": "Archive the receipts"}),
        ('add "File it"', "POST", None, {"displayName": "File it"}),
    ]


def test_a_check_that_would_change_nothing_has_nothing_to_send():
    changes = steps.plan(THREE, check=[1, 2], uncheck=[3])
    assert [(change.text, change.method) for change in changes] == [
        ('check step 1 "Collect receipts"', ""),
        ('check step 2 "Fill in the form"', "PATCH"),
        ('uncheck step 3 "Send it"', ""),
    ]


def test_steps_with_the_same_text_may_be_added_and_keep_their_order():
    assert texts(steps.plan((), add=["Rinse", "Repeat", "Rinse"])) == [
        'add "Rinse"',
        'add "Repeat"',
        'add "Rinse"',
    ]


# --- how a reference names a step --------------------------------------------------------


@pytest.mark.parametrize("ref", [2, "2", " 2 ", "fill in the form", "  FILL IN THE FORM "])
def test_a_step_is_named_by_its_number_or_by_its_text_in_any_case(ref):
    assert texts(steps.plan(THREE, remove=[ref])) == ['remove step 2 "Fill in the form"']


def test_digits_name_the_step_that_has_them_as_its_text_before_they_count_as_a_number():
    current = (Step("a", "3", False), Step("b", "Second", False), Step("c", "Third", False))
    assert texts(steps.plan(current, remove=["3"])) == ['remove step 1 "3"']
    assert texts(steps.plan(current, remove=[3])) == ['remove step 3 "Third"']
    assert texts(steps.plan(current, remove=["2"])) == ['remove step 2 "Second"']


def test_the_same_step_twice_in_one_list_counts_once():
    changes = steps.plan(THREE, check=[2, "Fill in the form", "2"], remove=[3, "send it", 3])
    assert texts(changes) == ['check step 2 "Fill in the form"', 'remove step 3 "Send it"']


def test_a_text_that_two_steps_share_is_refused_with_a_request_for_the_number():
    twins = (Step("a", "Call", False), Step("b", "Pay", False), Step("c", " call", True))
    assert refusal(twins, check=[" CALL "]) == (
        '2 steps have the text "CALL" (numbers 1, 3): name the one you mean by its number.'
    )
    assert texts(steps.plan(twins, check=[3, 1])) == ['check step 3 " call"', 'check step 1 "Call"']


# --- calls that are refused as a whole ---------------------------------------------------


@pytest.mark.parametrize(
    ("asked", "why"),
    [
        ({"check": [4]}, "There is no step 4: this task has 3 steps."),
        ({"uncheck": [0]}, "There is no step 0: this task has 3 steps."),
        ({"remove": [-1]}, "There is no step -1: this task has 3 steps."),
        ({"remove": ["7"]}, "There is no step 7: this task has 3 steps."),
        ({"uncheck": [" Pay "]}, 'No step has the text "Pay": this task has 3 steps.'),
        (
            {"rename": [StepRename(step="Pay", name="Pay up")]},
            'No step has the text "Pay": this task has 3 steps.',
        ),
        (
            {"check": [2], "uncheck": ["fill in the form"]},
            'Step 2 "Fill in the form" is in both check and uncheck.',
        ),
        (
            {"remove": [2], "check": ["2"]},
            f'Step 2 "Fill in the form" is in remove and also in check: {NOT_WITH_REMOVE}',
        ),
        (
            {"remove": [3], "uncheck": [3]},
            f'Step 3 "Send it" is in remove and also in uncheck: {NOT_WITH_REMOVE}',
        ),
        (
            {"remove": [1], "check": [1], "rename": [StepRename(step=1, name="Scan receipts")]},
            f'Step 1 "Collect receipts" is in remove and also in rename and check: '
            f"{NOT_WITH_REMOVE}",
        ),
        (
            {"rename": [StepRename(step=2, name="A"), StepRename(step="2", name="B")]},
            'Step 2 "Fill in the form" is renamed twice.',
        ),
        (
            {"rename": [StepRename(step=2, name="  ")]},
            'The new text for step 2 "Fill in the form" is empty.',
        ),
        ({"add": ["Pay", " "]}, "A step to add has no text."),
    ],
)
def test_a_call_that_cannot_be_carried_out_as_a_whole_is_refused(asked, why):
    assert refusal(THREE, **asked) == why


@pytest.mark.parametrize(
    ("current", "extent"), [((), "no steps"), (THREE[:1], "1 step"), (THREE[:2], "2 steps")]
)
def test_a_reference_to_no_step_says_how_many_steps_there_are(current, extent):
    assert refusal(current, check=[9]) == f"There is no step 9: this task has {extent}."
    assert refusal(current, check=["Nine"]) == (
        f'No step has the text "Nine": this task has {extent}.'
    )
