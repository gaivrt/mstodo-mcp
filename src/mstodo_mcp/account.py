"""The account tool: whose sign-in is stored, signing in through the browser, signing out.

It is the one tool that a server in read-only mode has too. Whatever it does, nothing may go
to stdout, which carries the protocol; like ``auth`` this module only returns texts.
"""

from importlib.metadata import version
from typing import Annotated, Literal

from anyio import to_thread
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from pydantic import Field

from mstodo_mcp.auth import AuthError
from mstodo_mcp.config import Config
from mstodo_mcp.todo import Todo
from mstodo_mcp.tools import reported
from mstodo_mcp.write_tools import WRITE

ACCOUNT = (
    "The Microsoft account this server works with. status (the default) says for which account "
    "a sign-in is stored, without checking that it still works, the time zone that dates and "
    "times are given in, whether the server is read-only, and its version. login opens a "
    "browser window on the computer this server runs on and waits up to three minutes for the "
    "user to sign in there: tell the user to look for that window. Use it when a tool answers "
    '"Not signed in". logout signs the account out. After a logout, and after a login as '
    "another account, the handles from earlier calls no longer work: run find_tasks again."
)
STORED = (  # all that status knows without a request: the sign-in may have stopped working
    "A sign-in is stored for {}. No request was made to check it: if it no longer works, the "
    'task tools answer "Not signed in".'
)
NO_CLIENT_ID = (
    "no client ID is configured. Ask the user to run `mstodo-mcp login --client-id <ID>` once "
    "in a terminal, <ID> being the Application (client) ID of their app registration in the "
    "Azure portal, and to restart this server afterwards."
)
HOW_TO_SIGN_IN = (
    'To sign in, call account with action="login", which opens a browser window on the '
    "computer this server runs on, or ask the user to run `mstodo-mcp login` in a terminal."
)
OR_ELSE = (
    'Call account with action="login" again to retry, or ask the user to run '
    "`mstodo-mcp login` in a terminal."
)


def add_account_tool(server: MCPServer, config: Config, auth, todo: Todo) -> None:
    """Register the account tool for the sign-in that ``auth`` holds."""

    @server.tool(
        title="Account and sign-in",
        description=ACCOUNT,
        annotations=WRITE,  # not read-only: it changes who is signed in
        structured_output=False,
    )
    async def account(
        action: Annotated[
            Literal["status", "login", "logout"],
            Field(description="What to do: status, login or logout."),
        ] = "status",
    ) -> str:
        if action == "login":
            return await _login(config, auth, todo)
        if action == "logout":
            return await _logout(config, auth, todo)
        return await _status(config, auth, todo)


async def _status(config: Config, auth, todo: Todo) -> str:
    """Whose sign-in is stored and how this server is set up; nothing is asked of Graph."""
    if not config.client_id:
        who = f"Not signed in: {NO_CLIENT_ID}"
    else:
        try:
            name = await to_thread.run_sync(auth.username)
        except AuthError as error:
            who = f"Could not tell who is signed in: {error}"
        else:
            who = STORED.format(name) if name else f"Not signed in. {HOW_TO_SIGN_IN}"
    mode = "read and write"
    if config.read_only:
        mode = "read-only (this server cannot change lists or tasks)"
    return "\n".join(
        [who, f"Time zone: {todo.zone.key}", f"Mode: {mode}", f"Version: {version('mstodo-mcp')}"]
    )


async def _login(config: Config, auth, todo: Todo) -> str:
    """Sign in through the browser; the wait for the user is in a worker thread."""
    if not config.client_id:
        raise ToolError(f"Cannot sign in: {NO_CLIENT_ID}")

    def sign_in() -> tuple[str | None, str]:
        before = auth.username()
        return before, auth.login_interactive()

    try:
        before, name = await to_thread.run_sync(sign_in)
    except AuthError as error:
        raise ToolError(f"{error}\n{OR_ELSE}") from error
    # Nothing is awaited between the sign-in and this, so it also runs when the client has
    # given up on the call in the meantime.
    if name != before:
        todo.ids.clear()  # the handles belong to another account, or to nobody known
    return f"Signed in as {name}."


async def _logout(config: Config, auth, todo: Todo) -> str:
    """Sign out, and forget the handles: they belong to the account that was signed in."""
    with reported():
        # Without a client ID nobody can be signed in, and Auth has nothing to ask.
        signed_out = bool(config.client_id) and await to_thread.run_sync(auth.logout)
    todo.ids.clear()
    return f"Signed out. {HOW_TO_SIGN_IN}" if signed_out else "No account was signed in."
