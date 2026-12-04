"""The steps of a task: how they are shown and named, and what an edit of them asks of Graph."""

from collections.abc import Sequence
from dataclasses import dataclass

from mstodo_mcp.items import StepRef, StepRename
from mstodo_mcp.model import Step

# What became of a change, in the words of the answer and in the order its summary counts them.
DONE = "done"
NOT_NEEDED = "not needed"
FAILED = "failed"
UNSURE = "may or may not have happened"
SKIPPED = "not attempted"
STATES = (DONE, NOT_NEEDED, FAILED, UNSURE, SKIPPED)


@dataclass(frozen=True)
class Change:
    """One change of an edit: a request to Graph, or none when the step is already so."""

    text: str  # what it does, in the words of the answer
    method: str  # PATCH, DELETE or POST; empty when there is nothing to send
    step: Step | None = None  # the step it changes; none for a step to add
    body: dict | None = None


@dataclass(frozen=True)
class Edited:
    """An edit that was carried out as far as it got."""

    handle: str
    title: str  # of the task
    outcomes: tuple[tuple[Change, str, str], ...]  # per change its state and why, if it failed
    after: tuple[Step, ...] | str  # the steps as they are now, or the line saying why not


def mark(step: Step) -> str:
    return f"[{'x' if step.checked else ' '}] {step.name}"


def block(steps: Sequence[Step], title: str = "Steps") -> list[str]:
    """The lines that show ``steps``, each with the number it is named by; none for no steps."""
    if not steps:
        return []
    done = sum(step.checked for step in steps)
    lines = [f"{title} ({done}/{len(steps)} done):"]
    return lines + [f"  {number}. {mark(step)}" for number, step in enumerate(steps, start=1)]


def plan(
    steps: Sequence[Step],
    add: Sequence[str] = (),
    check: Sequence[StepRef] = (),
    uncheck: Sequence[StepRef] = (),
    rename: Sequence[StepRename] = (),
    remove: Sequence[StepRef] = (),
) -> list[Change]:
    """The changes that edit ``steps`` as asked, in the order they are sent.

    Every reference means the steps as they are now, and the same step twice in one list counts
    once. Raises ValueError when the call cannot be carried out as a whole: a reference names
    no step or more than one, the lists contradict each other, or a new text is empty.
    """

    def named(position: int, word: str = "step") -> str:
        return f'{word} {position + 1} "{steps[position].name}"'

    def positions(refs: Sequence[StepRef]) -> list[int]:
        return list(dict.fromkeys(_position(steps, ref) for ref in refs))

    def tick(position: int, checked: bool) -> Change:
        text = f"{'check' if checked else 'uncheck'} {named(position)}"
        method = "" if steps[position].checked == checked else "PATCH"
        return Change(text, method, steps[position], {"isChecked": checked})

    names: dict[int, str] = {}
    for item in rename:
        position = _position(steps, item.step)
        if position in names:
            raise ValueError(f"{named(position, 'Step')} is renamed twice.")
        if not item.name.strip():
            raise ValueError(f"The new text for {named(position)} is empty.")
        names[position] = item.name.strip()
    checked, unchecked, removed = positions(check), positions(uncheck), positions(remove)
    for position in checked:
        if position in unchecked:
            raise ValueError(f"{named(position, 'Step')} is in both check and uncheck.")
    groups = {"rename": names, "check": checked, "uncheck": unchecked}
    for position in removed:
        also = [word for word, group in groups.items() if position in group]
        if also:
            raise ValueError(
                f"{named(position, 'Step')} is in remove and also in {' and '.join(also)}: "
                "a step that is removed cannot be changed in the same call."
            )
    added = [name.strip() for name in add]
    if not all(added):
        raise ValueError("A step to add has no text.")
    return [
        *(
            Change(f'rename {named(at)} to "{name}"', "PATCH", steps[at], {"displayName": name})
            for at, name in names.items()
        ),
        *(tick(position, True) for position in checked),
        *(tick(position, False) for position in unchecked),
        *(Change(f"remove {named(position)}", "DELETE", steps[position]) for position in removed),
        *(Change(f'add "{name}"', "POST", None, {"displayName": name}) for name in added),
    ]


def _position(steps: Sequence[Step], ref: StepRef) -> int:
    """Where in ``steps`` the step is that ``ref`` names, counted from 0.

    A text is compared trimmed and in any case; digits that are no step's text are a number.
    """
    number = ref
    if isinstance(ref, str):
        wanted = ref.strip()
        found = [at for at, step in enumerate(steps) if _same(step.name, wanted)]
        if len(found) > 1:
            numbers = ", ".join(str(at + 1) for at in found)
            raise ValueError(
                f'{len(found)} steps have the text "{wanted}" (numbers {numbers}): '
                "name the one you mean by its number."
            )
        if found:
            return found[0]
        if not wanted.isdecimal():
            raise ValueError(f'No step has the text "{wanted}": this task has {_extent(steps)}.')
        number = int(wanted)
    if not 1 <= number <= len(steps):
        raise ValueError(f"There is no step {number}: this task has {_extent(steps)}.")
    return number - 1


def _same(name: str, wanted: str) -> bool:
    return name.strip().casefold() == wanted.casefold()


def _extent(steps: Sequence[Step]) -> str:
    return {0: "no steps", 1: "1 step"}.get(len(steps), f"{len(steps)} steps")
