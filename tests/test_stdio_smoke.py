"""The real server as a subprocess over stdio: it starts, keeps stdout clean and stops."""

import sys

import anyio
import pytest
from mcp import Client, StdioServerParameters, stdio_client

pytestmark = pytest.mark.anyio

SERVE = "from mstodo_mcp.cli import main; raise SystemExit(main(['serve']))"


async def test_the_server_runs_over_stdio_and_says_that_no_client_id_is_configured(tmp_path):
    # The child inherits only the SDK's safe variables, so no MSTODO_CLIENT_ID reaches it.
    parameters = StdioServerParameters(
        command=sys.executable, args=["-c", SERVE], env={"MSTODO_DATA_DIR": str(tmp_path / "data")}
    )
    not_protocol = []  # the client reports every stdout line that is not an MCP message

    async def collect(message) -> None:
        if isinstance(message, Exception):
            not_protocol.append(message)

    with (tmp_path / "stderr.log").open("w") as errlog, anyio.fail_after(60):
        transport = stdio_client(parameters, errlog=errlog)
        async with Client(transport, mode="legacy", message_handler=collect) as client:
            tools = await client.list_tools()
            result = await client.call_tool("find_tasks", {})
            status = await client.call_tool("account", {})
            login = await client.call_tool("account", {"action": "login"})
            logout = await client.call_tool("account", {"action": "logout"})

    assert [tool.name for tool in tools.tools] == [
        "list_lists",
        "find_tasks",
        "get_tasks",
        "create_tasks",
        "update_tasks",
        "complete_tasks",
        "move_tasks",
        "create_list",
        "rename_list",
        "edit_steps",
        "delete_tasks",
        "delete_list",
        "account",
    ]
    assert result.is_error
    assert "Not signed in: no client ID is configured." in result.content[0].text
    assert "restart this server afterwards" in result.content[0].text
    # The account tool, over the wire that it must keep clean; without a client ID it opens
    # no browser and asks nothing of Microsoft.
    assert not status.is_error and login.is_error and not logout.is_error
    assert status.content[0].text.startswith("Not signed in: no client ID is configured.")
    assert "mstodo-mcp login --client-id <ID>" in login.content[0].text
    assert logout.content[0].text == "No account was signed in."
    assert not_protocol == []
