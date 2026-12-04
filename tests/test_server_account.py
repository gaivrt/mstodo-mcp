"""The account tool through the real server and the real Auth, over a stand-in for MSAL."""

import contextlib
import threading
from importlib.metadata import version

import anyio
import pytest
from anyio import to_thread
from auth_helpers import ME, account, make_config
from auth_helpers import app as app
from fake_graph import FakeGraph
from msal.oauth2cli.oauth2 import BrowserInteractionTimeoutError
from server_harness import NOW, call, failed, ok, text_of

from mstodo_mcp.auth import NOT_SIGNED_IN, Auth
from mstodo_mcp.config import Config
from mstodo_mcp.ids import IdStore, UnknownTask
from mstodo_mcp.server import create_server

pytestmark = pytest.mark.anyio

ERROR = "Error executing tool account: "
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
STORED = (
    "A sign-in is stored for {}. No request was made to check it: if it no longer works, the "
    'task tools answer "Not signed in".'
)
REST = ["Time zone: Asia/Shanghai", "Mode: read and write", f"Version: {version('mstodo-mcp')}"]
UNKNOWN = "{0}: Unknown task '{0}'. Run find_tasks to look it up first."
WAIT = 5  # seconds a test waits for the other thread before it gives up


@pytest.fixture
def fake() -> FakeGraph:
    return FakeGraph(now=NOW)


def serve(tmp_path, fake: FakeGraph, **overrides):
    """The real server over the real Auth; Graph is the fake, which these tests never reach."""
    config = make_config(tmp_path, timezone="Asia/Shanghai", **overrides)
    server = create_server(config, Auth(config), transport=fake.transport, clock=lambda: fake.now)
    return config, server


def held_up(app) -> tuple[threading.Event, threading.Event]:
    """Make the next login wait in the browser: (it has got there, let it finish)."""
    waiting, finish = threading.Event(), threading.Event()
    interactive = app.acquire_token_interactive

    def wait_for_the_user(scopes, **options):
        waiting.set()
        assert finish.wait(WAIT), "nobody let the sign-in finish"
        return interactive(scopes, **options)

    app.acquire_token_interactive = wait_for_the_user
    return waiting, finish


def remember(config: Config) -> str:
    """Leave a handle in the store of ``config``, as find_tasks does, and return it."""
    store = IdStore(config.ids_path)
    handle = store.handle_for("a-list", "a-task")
    store.close()
    return handle


def remembered(config: Config, handle: str) -> bool:
    store = IdStore(config.ids_path)
    try:
        store.resolve(handle)
    except UnknownTask:
        return False
    finally:
        store.close()
    return True


# --- status ------------------------------------------------------------------------------


async def test_status_says_whose_sign_in_is_stored_and_how_the_server_is_set_up(
    app, fake, tmp_path
):
    app.accounts = [dict(ME)]
    _, server = serve(tmp_path, fake)
    lines = [STORED.format("me@example.com"), *REST]
    assert (await ok(server, "account")).split("\n") == lines
    assert (await ok(server, "account", action="status")).split("\n") == lines
    assert fake.requests == [] and app.calls == []  # nothing is asked of Graph or of Microsoft


async def test_status_does_not_say_that_the_stored_sign_in_works(app, fake, tmp_path):
    """It is read from this computer and nothing is asked: it may have stopped working."""
    app.accounts = [dict(ME)]
    app.silent = [None]  # what MSAL answers for an account whose sign-in has lapsed
    _, server = serve(tmp_path, fake)
    status = await ok(server, "account")
    assert status.split("\n")[0] == STORED.format("me@example.com")
    assert "Signed in" not in status
    assert await failed(server, "find_tasks") == f"Error executing tool find_tasks: {NOT_SIGNED_IN}"
    assert await ok(server, "account") == status  # as true after the failure as before it


async def test_status_says_how_to_sign_in_when_nobody_is(app, fake, tmp_path):
    _, server = serve(tmp_path, fake)
    assert (await ok(server, "account")).split("\n") == [f"Not signed in. {HOW_TO_SIGN_IN}", *REST]


async def test_status_says_what_is_missing_when_no_client_id_is_configured(app, fake, tmp_path):
    _, server = serve(tmp_path, fake, client_id=None)
    assert (await ok(server, "account")).split("\n") == [f"Not signed in: {NO_CLIENT_ID}", *REST]
    assert app.created == []  # there is nothing to sign in with


@pytest.mark.parametrize(
    ("tool", "arguments"),
    [("find_tasks", {}), ("list_lists", {}), ("create_tasks", {"tasks": [{"title": "Buy milk"}]})],
)
async def test_a_task_tool_without_a_client_id_says_to_restart_the_server_after_the_login(
    app, fake, tmp_path, tool, arguments
):
    """The server reads the client ID when it starts: a login in a terminal does not reach it."""
    _, server = serve(tmp_path, fake, client_id=None)
    text = await failed(server, tool, **arguments)
    assert text == f"Error executing tool {tool}: Not signed in: {NO_CLIENT_ID}"
    assert "mstodo-mcp login --client-id <ID>" in text and "restart this server" in text
    assert app.created == [] and fake.requests == []


async def test_status_of_a_read_only_server_says_that_it_is(app, fake, tmp_path):
    app.accounts = [dict(ME)]
    _, server = serve(tmp_path, fake, read_only=True)
    assert (await ok(server, "account")).split("\n")[2] == (
        "Mode: read-only (this server cannot change lists or tasks)"
    )


async def test_status_still_answers_when_the_account_cannot_be_read(app, fake, tmp_path):
    app.persistence_error = RuntimeError("no keyring")
    _, server = serve(tmp_path, fake)
    first, *rest = (await ok(server, "account")).split("\n")
    assert first.startswith(
        "Could not tell who is signed in: Encrypted token storage is not available on this "
        "system (no keyring)."
    )
    assert rest == REST


# --- login -------------------------------------------------------------------------------


async def test_login_signs_in_through_the_browser_and_says_as_whom(app, fake, tmp_path):
    app.will_sign_in("me", "me@example.com")
    _, server = serve(tmp_path, fake)
    assert await ok(server, "account", action="login") == "Signed in as me@example.com."
    [(kind, scopes, options)] = app.calls
    assert (kind, scopes, options["timeout"]) == ("interactive", ["Tasks.ReadWrite"], 180)
    assert (await ok(server, "account")).startswith(STORED.format("me@example.com"))


async def test_the_server_keeps_answering_while_a_login_waits_for_the_user(app, fake, tmp_path):
    app.will_sign_in("me", "me@example.com")
    waiting, finish = held_up(app)
    _, server = serve(tmp_path, fake)
    answers = []

    async def login() -> None:
        answers.append(await ok(server, "account", action="login"))

    async with anyio.create_task_group() as group:
        group.start_soon(login)
        assert await to_thread.run_sync(waiting.wait, WAIT)
        answers.append((await ok(server, "account")).split("\n")[0])
        finish.set()
    assert answers == [f"Not signed in. {HOW_TO_SIGN_IN}", "Signed in as me@example.com."]


@pytest.mark.parametrize(
    ("before", "kept"),
    [
        ([dict(ME)], True),  # the same account again: its handles still mean its tasks
        ([account("other", "other@example.com")], False),
        ([], False),  # whoever left the handles there, it was not this account's sign-in
    ],
)
async def test_handles_survive_a_login_only_as_the_account_they_belong_to(
    app, fake, tmp_path, before, kept
):
    app.accounts = before
    app.will_sign_in("me", "me@example.com")
    config, server = serve(tmp_path, fake)
    handle = remember(config)
    assert await ok(server, "account", action="login") == "Signed in as me@example.com."
    assert remembered(config, handle) is kept
    assert app.accounts == [dict(ME)]
    if not kept:
        assert text_of(await call(server, "get_tasks", tasks=[handle])) == UNKNOWN.format(handle)
        assert fake.requests == []


@pytest.mark.parametrize(
    ("result", "reason"),
    [
        (
            {"error": "access_denied", "error_description": "The user denied the request."},
            "Sign-in failed: The user denied the request.",
        ),
        (  # what MSAL raises when the user has not finished within the timeout
            BrowserInteractionTimeoutError("User did not complete the flow in time"),
            "Sign-in failed: BrowserInteractionTimeoutError: User did not complete the flow in "
            "time",
        ),
    ],
)
async def test_a_login_that_fails_is_an_error_with_the_reason_and_the_other_way(
    app, fake, tmp_path, result, reason
):
    app.accounts = [account("other", "other@example.com")]
    app.login_result = result
    config, server = serve(tmp_path, fake)
    handle = remember(config)
    text = await failed(server, "account", action="login")
    assert text == f"{ERROR}{reason}\n{OR_ELSE}"
    assert remembered(config, handle)  # nothing changed: the other account is still signed in
    assert (await ok(server, "account")).startswith(STORED.format("other@example.com"))


async def test_a_login_the_client_gave_up_on_still_forgets_the_handles_of_the_other_account(
    app, fake, tmp_path
):
    app.accounts = [account("other", "other@example.com")]
    app.will_sign_in("me", "me@example.com")
    waiting, finish = held_up(app)
    config, server = serve(tmp_path, fake)
    handle = remember(config)

    async def login() -> None:
        with contextlib.suppress(Exception):  # whatever a client gets that has stopped listening
            await call(server, "account", action="login")

    async with anyio.create_task_group() as group:
        group.start_soon(login)
        assert await to_thread.run_sync(waiting.wait, WAIT)
        group.cancel_scope.cancel()  # the client stops waiting for the answer,
        finish.set()  # and only then the user finishes signing in
    with anyio.fail_after(WAIT):
        while remembered(config, handle):
            await anyio.sleep(0.01)
    assert (await ok(server, "account")).startswith(STORED.format("me@example.com"))


async def test_login_without_a_client_id_says_what_to_run_once(app, fake, tmp_path):
    _, server = serve(tmp_path, fake, client_id=None)
    text = await failed(server, "account", action="login")
    assert text == f"{ERROR}Cannot sign in: {NO_CLIENT_ID}"
    assert app.created == [] and app.calls == []


# --- logout ------------------------------------------------------------------------------


async def test_logout_removes_the_sign_in_and_what_was_remembered_of_the_account(
    app, fake, tmp_path
):
    app.accounts = [dict(ME)]
    config, server = serve(tmp_path, fake)
    handle = remember(config)
    assert await ok(server, "account", action="logout") == f"Signed out. {HOW_TO_SIGN_IN}"
    assert app.accounts == [] and not remembered(config, handle)
    assert text_of(await call(server, "get_tasks", tasks=[handle])) == UNKNOWN.format(handle)
    assert (await ok(server, "account")).startswith("Not signed in. ")


@pytest.mark.parametrize("client_id", ["12345678-90ab-cdef-1234-567890abcdef", None])
async def test_logout_says_so_when_no_account_was_signed_in(app, fake, tmp_path, client_id):
    config, server = serve(tmp_path, fake, client_id=client_id)
    handle = remember(config)
    assert await ok(server, "account", action="logout") == "No account was signed in."
    assert not remembered(config, handle)  # nobody is signed in whose tasks they could be


async def test_an_action_that_does_not_exist_is_refused(app, fake, tmp_path):
    _, server = serve(tmp_path, fake)
    assert "'status', 'login' or 'logout'" in await failed(server, "account", action="whoami")


# --- stdout carries the protocol ---------------------------------------------------------


async def test_nothing_is_written_to_stdout_whatever_the_account_tool_does(
    app, fake, tmp_path, capfd
):
    _, server = serve(tmp_path, fake)
    await ok(server, "account")
    app.login_result = {"error": "access_denied"}
    await failed(server, "account", action="login")
    app.will_sign_in("me", "me@example.com")
    await ok(server, "account", action="login")
    await ok(server, "account", action="status")
    await ok(server, "account", action="logout")
    await ok(server, "account", action="logout")
    _, bare = serve(tmp_path / "bare", fake, client_id=None)
    await ok(bare, "account")
    await failed(bare, "account", action="login")
    await ok(bare, "account", action="logout")
    assert capfd.readouterr().out == ""
