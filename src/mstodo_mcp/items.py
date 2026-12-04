"""The items an agent passes to the write tools; a field they do not have is rejected."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

Importance = Literal["low", "normal", "high"]
Status = Literal["not started", "in progress", "waiting on others", "deferred", "completed"]
Texts = list[str]  # named up here: inside NewTask the field called `list` hides the builtin
# A step of a task: the number get_tasks shows for it, or its exact text. Strict, so that a
# true does not pass for step 1.
StepRef = Annotated[int, Field(strict=True)] | str

_DATES = "YYYY-MM-DD, today, tomorrow or +Nd (N days from today)"
_TIMES = "'YYYY-MM-DD HH:MM' in the user's time zone, or today, tomorrow or +Nd and then HH:MM"
_REPEATS = (
    "daily, weekdays, weekly, monthly, yearly or 'every N days|weeks|months|years', a weekly "
    "form optionally with days as in 'weekly on mon, thu'"
)


class NewLink(BaseModel):
    model_config = ConfigDict(extra="forbid")

    url: Annotated[str, Field(description="The address the link opens.")]
    name: Annotated[
        str | None, Field(description="The text shown for the link; left out, the address.")
    ] = None


Links = list[NewLink]


class NewTask(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: Annotated[str, Field(description="The title of the task.")]
    list: Annotated[
        str | None,
        Field(
            description="The list for this task, by name or id; left out, the `list` given "
            "beside `tasks`."
        ),
    ] = None
    note: Annotated[str | None, Field(description="The note of the task, as plain text.")] = None
    due: Annotated[str | None, Field(description=f"The due date: {_DATES}.")] = None
    reminder: Annotated[str | None, Field(description=f"When to remind the user: {_TIMES}.")] = None
    importance: Annotated[
        Importance | None, Field(description="low, normal (which it is when left out) or high.")
    ] = None
    categories: Annotated[
        Texts | None, Field(description="The names of the categories to give the task.")
    ] = None
    steps: Annotated[
        Texts | None, Field(description="The steps (subtasks) of the task, in their order.")
    ] = None
    links: Annotated[Links | None, Field(description="Web links to attach to the task.")] = None
    repeat: Annotated[
        str | None,
        Field(
            description=f"How the task repeats: {_REPEATS}. It is first due on `due`, or today "
            "without `due`; where days are named, on the first of them from that day on."
        ),
    ] = None


class TaskUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    task: Annotated[
        str, Field(description="The task to change: the handle that find_tasks showed for it.")
    ]
    title: Annotated[str | None, Field(description="The new title.")] = None
    note: Annotated[
        str | None,
        Field(
            description="The new note, in place of the whole old one, which the answer then "
            "shows; an empty text removes the note."
        ),
    ] = None
    append_note: Annotated[
        str | None,
        Field(
            description="Text to add on a new line after the note the task has; not together "
            "with `note`."
        ),
    ] = None
    due: Annotated[
        str | None,
        Field(
            description=f"The new due date: {_DATES}; none removes it. A task that repeats "
            "keeps its repetition, which then runs from the new date; it is left without a due "
            "date only when `repeat` is none in the same item."
        ),
    ] = None
    reminder: Annotated[
        str | None, Field(description=f"The new reminder: {_TIMES}; none removes it.")
    ] = None
    importance: Annotated[Importance | None, Field(description="low, normal or high.")] = None
    categories: Annotated[
        Texts | None,
        Field(
            description="The categories the task has from now on, in place of the old ones; "
            "an empty list removes them all."
        ),
    ] = None
    status: Annotated[
        Status | None,
        Field(
            description="not started, in progress, waiting on others, deferred or completed. "
            "Not in an item that changes the repetition of a task, or the due date of one that "
            "repeats."
        ),
    ] = None
    repeat: Annotated[
        str | None,
        Field(
            description=f"How the task repeats from now on: {_REPEATS}; none ends the "
            "repetition and the due date stays. A repetition runs from the due date of the "
            "task, or from today if it has none; where days are named, the task is due on the "
            "first of them from that date on."
        ),
    ] = None


class StepRename(BaseModel):
    model_config = ConfigDict(extra="forbid")

    step: Annotated[
        StepRef,
        Field(description="The step: the number get_tasks shows for it, or its exact text."),
    ]
    name: Annotated[str, Field(description="The new text of the step.")]
