"""What the server tells a client about itself in each of its modes, and how it is started."""

import logging
from importlib.metadata import version

import pytest
from fake_graph import FakeGraph
from mcp import Client
from server_harness import NOW, failed, serve

from mstodo_mcp import server as serving

pytestmark = pytest.mark.anyio

READ_TOOLS = ["list_lists", "find_tasks", "get_tasks"]
WRITE_TOOLS = [
    "create_tasks",
    "update_tasks",
    "complete_tasks",
    "move_tasks",
    "create_list",
    "rename_list",
    "edit_steps",
]
DELETE_TOOLS = ["delete_tasks", "delete_list"]
CHANGING = WRITE_TOOLS + DELETE_TOOLS  # what a server in read-only mode does not have
NEW_TASK = "title list note due reminder importance categories steps links repeat".split()
TASK_UPDATE = "task title note append_note due reminder importance categories status repeat".split()


@pytest.fixture
def fake() -> FakeGraph:
    return FakeGraph(now=NOW)


@pytest.fixture
def server(fake, tmp_path):
    return serve(fake, tmp_path)


@pytest.fixture
def read_only(fake, tmp_path):
    return serve(fake, tmp_path, read_only=True)


async def told(server) -> tuple[str, dict]:
    """The instructions and the tools by name, as a client receives them."""
    async with Client(server) as client:
        return client.instructions, {tool.name: tool for tool in (await client.list_tools()).tools}


# --- the tools ---------------------------------------------------------------------------


async def test_by_default_the_server_offers_all_thirteen_tools(server):
    _, tools = await told(server)
    assert list(tools) == [*READ_TOOLS, *CHANGING, "account"]
    for name in (*CHANGING, "account"):
        tool, hints = tools[name], tools[name].annotations
        assert tool.title and len(tool.description) > 40 and tool.output_schema is None
        assert (hints.read_only_hint, hints.destructive_hint, hints.open_world_hint) == (
            False,
            name in DELETE_TOOLS,  # signing in or out changes something too, but destroys nothing
            False,
        )
        # None is idempotent, completing neither: done twice, a repeating task moves on twice.
        assert hints.idempotent_hint is None


async def test_every_parameter_and_every_field_of_an_item_is_described(server):
    _, tools = await told(server)
    for name in (*CHANGING, "account"):
        schema = tools[name].input_schema
        for model in (schema, *schema.get("$defs", {}).values()):
            for field, about in model["properties"].items():
                assert about.get("description", "").endswith("."), f"{name}: {field}"


async def test_the_write_tools_take_what_their_schemas_say(server):
    _, tools = await told(server)
    create, update, complete = (tools[name].input_schema for name in WRITE_TOOLS[:3])
    assert list(create["properties"]) == ["tasks", "list"] and create["required"] == ["tasks"]
    assert list(update["properties"]) == update["required"] == ["updates"]
    assert list(complete["properties"]) == ["tasks", "reopen"] and complete["required"] == ["tasks"]
    assert complete["properties"]["reopen"]["default"] is False
    move = tools["move_tasks"].input_schema
    assert list(move["properties"]) == move["required"] == ["tasks", "to_list"]
    many_of = ((create, "tasks"), (update, "updates"), (complete, "tasks"), (move, "tasks"))
    for schema, many in many_of:
        assert (schema["properties"][many]["minItems"], schema["properties"][many]["maxItems"]) == (
            1,
            50,
        )
    new_task, new_link = create["$defs"]["NewTask"], create["$defs"]["NewLink"]
    task_update = update["$defs"]["TaskUpdate"]
    assert list(new_task["properties"]) == NEW_TASK
    assert list(task_update["properties"]) == TASK_UPDATE
    assert list(new_link["properties"]) == ["url", "name"]
    assert (new_task["required"], task_update["required"], new_link["required"]) == (
        ["title"],
        ["task"],
        ["url"],
    )
    for item in (new_task, new_link, task_update):  # a field that an item does not have is refused
        assert item["additionalProperties"] is False
    assert tools["create_list"].input_schema["required"] == ["name"]
    assert tools["rename_list"].input_schema["required"] == ["list", "new_name"]


async def test_the_step_delete_and_account_tools_take_what_their_schemas_say(server):
    _, tools = await told(server)
    steps, tasks, a_list, account = (
        tools[name].input_schema for name in ("edit_steps", *DELETE_TOOLS, "account")
    )
    changes = ["add", "check", "uncheck", "rename", "remove"]
    assert list(steps["properties"]) == ["task", *changes] and steps["required"] == ["task"]
    for change in changes:  # each may be left out; given, it is a list of at most 50
        some, none = steps["properties"][change]["anyOf"]
        assert (some["type"], some["maxItems"], none) == ("array", 50, {"type": "null"})
    rename = steps["$defs"]["StepRename"]
    assert list(rename["properties"]) == rename["required"] == ["step", "name"]
    assert rename["additionalProperties"] is False
    numbers_and_texts = [{"type": "integer"}, {"type": "string"}]
    assert rename["properties"]["step"]["anyOf"] == numbers_and_texts
    assert steps["properties"]["remove"]["anyOf"][0]["items"]["anyOf"] == numbers_and_texts
    assert list(tasks["properties"]) == tasks["required"] == ["tasks"]
    assert (tasks["properties"]["tasks"]["minItems"], tasks["properties"]["tasks"]["maxItems"]) == (
        1,
        50,
    )
    assert list(a_list["properties"]) == ["list", "force"] and a_list["required"] == ["list"]
    assert a_list["properties"]["force"]["default"] is False
    assert list(account["properties"]) == ["action"] and "required" not in account
    action = account["properties"]["action"]
    assert (action["enum"], action["default"]) == (["status", "login", "logout"], "status")


async def test_in_read_only_mode_the_server_offers_the_read_tools_and_the_account_tool(
    fake, read_only
):
    _, tools = await told(read_only)
    assert list(tools) == [*READ_TOOLS, "account"]
    for tool in CHANGING:
        assert "Unknown tool" in await failed(read_only, tool, tasks=["zzzzz"])
    assert fake.requests == []
    assert tools["account"].annotations.read_only_hint is False  # it changes who is signed in


# --- the instructions --------------------------------------------------------------------


async def test_the_instructions_say_how_to_write_or_else_that_the_server_cannot(server, read_only):
    writing, _ = await told(server)
    reading, _ = await told(read_only)
    assert writing == serving.instructions(read_only=False)
    assert reading == serving.instructions(read_only=True)
    sign_in = ("Not signed in", 'account with action="login"', "mstodo-mcp login")
    for needed in (*READ_TOOLS, *sign_in):
        assert needed in writing and needed in reading
    for needed in (
        *CHANGING,
        "one line per item",
        "YYYY-MM-DD",
        "+Nd",
        "none",
        "note replaces",
        "append_note adds",
        "default list",
        "cannot undo a deletion",
    ):
        assert needed in writing
    assert not any(name in reading for name in CHANGING)
    # Not "cannot change anything": the account tool, which it has too, changes the sign-in.
    assert "read-only" in reading and "cannot change them" in reading
    assert "read-only" not in writing
    assert len(reading) < len(writing) <= 1800


async def test_the_server_introduces_itself_by_name_and_installed_version(server):
    async with Client(server) as client:
        assert client.server_info.name == "mstodo"
        assert client.server_info.version == version("mstodo-mcp") != ""


def test_running_serves_over_stdio_and_keeps_httpx_from_logging_every_request():
    class Served:
        transport = None

        def run(self, transport: str) -> None:
            self.transport = transport

    logger, served = logging.getLogger("httpx"), Served()
    before = logger.level
    logger.setLevel(logging.INFO)  # where the SDK's logging setup leaves it: a line per request
    try:
        serving.run(served)
        assert served.transport == "stdio"
        assert logger.level == logging.WARNING
    finally:
        logger.setLevel(before)
