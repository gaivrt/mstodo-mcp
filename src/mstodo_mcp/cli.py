"""Command line entry point: run the MCP server, or manage the signed-in account."""

import argparse
import sys
from dataclasses import replace
from functools import partial

from mstodo_mcp.auth import Auth, AuthError
from mstodo_mcp.config import load_config, save_client_id


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command in (None, "serve"):
        from mstodo_mcp.server import local_server, run  # deferred: other commands stay light

        try:
            server = local_server()
        except (ValueError, OSError) as exc:  # a setting or a file that cannot be used
            print(f"error: {exc}", file=sys.stderr)
            return 1
        # not guarded: a crash while serving keeps its traceback
        port = getattr(args, "http", None)
        run(server, port) if port else run(server)
        return 0
    try:
        if args.command == "login":
            return _login(args.client_id, args.device)
        if args.command == "logout":
            return _logout()
        return _status()
    except (AuthError, ValueError, OSError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("Cancelled.", file=sys.stderr)
        return 130


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="mstodo-mcp", description="Microsoft To Do MCP server (stdio)."
    )
    commands = parser.add_subparsers(dest="command", metavar="COMMAND")
    serve = commands.add_parser("serve", help="run the MCP server on stdio (the default)")
    serve.add_argument(
        "--http",
        type=int,
        metavar="PORT",
        help="serve over HTTP on 127.0.0.1:PORT/mcp instead of stdio, for a reverse proxy",
    )
    login = commands.add_parser("login", help="sign in to your Microsoft account")
    login.add_argument(
        "--client-id",
        metavar="ID",
        help="application (client) ID of your app registration; saved for later runs",
    )
    login.add_argument(
        "--device",
        action="store_true",
        help="sign in with a device code instead of a browser on this machine",
    )
    commands.add_parser("logout", help="sign out and remove the cached account")
    commands.add_parser("status", help="show the signed-in account and the configuration")
    return parser


def _login(client_id: str | None, device: bool) -> int:
    config = load_config()
    if client_id:
        save_client_id(config.data_dir, client_id)
        # The argument applies to this run even if MSTODO_CLIENT_ID says otherwise.
        config = replace(config, client_id=client_id)
    auth = Auth(config)
    if device:
        username = auth.login_device(partial(print, flush=True))
    else:
        print("Waiting for you to sign in in the browser (Ctrl+C to cancel)...", flush=True)
        username = auth.login_interactive()
    print(f"Signed in as {username}")
    return 0


def _logout() -> int:
    removed = Auth(load_config()).logout()
    print("Signed out." if removed else "No account was signed in.")
    return 0


def _status() -> int:
    config = load_config()
    not_configured = "not configured (run `mstodo-mcp login --client-id <ID>`)"
    print(f"Client ID: {config.client_id or not_configured}")
    print(f"Data dir:  {config.data_dir}")
    print(f"Timezone:  {config.timezone or 'system default'}")
    print(f"Read-only: {'yes' if config.read_only else 'no'}")
    # Last, because looking up the account needs the network and can fail.
    print(f"Account:   {Auth(config).username() or 'not signed in'}")
    return 0
