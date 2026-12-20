#!/usr/bin/env python3
# AgentMetrics server command. With no arguments it serves in the foreground; `reset-key` replaces a
# lost main key; `install`, `uninstall`, `start`, `stop`, `restart` and `status` manage an OS service.

import os
import sys
import webbrowser


# The database URL can carry a password, and the startup lines end up in service logs.
def _masked_url(url: str) -> str:
    from sqlalchemy.engine import make_url
    from sqlalchemy.exc import ArgumentError

    try:
        return make_url(url).render_as_string(hide_password=True)
    except ArgumentError:
        return "(not a valid database URL)"


def _do_serve(host: str, port: int, db: str | None, open_browser: bool) -> None:
    if db:
        os.environ["DATABASE_URL"] = db

    # With no --db and no DATABASE_URL, app.config falls back to the persistent per-user
    # data directory, so the database does not depend on the directory the server was
    # launched from.
    from app.config import settings

    db_url = settings.DATABASE_URL
    print("\n  AgentMetrics Server")
    print(f"  Database : {_masked_url(db_url)}")
    print(f"  API      : http://{host}:{port}")
    if settings.ENVIRONMENT == "development":
        print(f"  Docs     : http://{host}:{port}/docs")
    print()

    if open_browser:
        import threading

        threading.Timer(2.0, lambda: webbrowser.open(f"http://localhost:{port}")).start()

    try:
        import uvicorn
    except ImportError:
        print("Error: uvicorn is required. Run: pip install uvicorn[standard]")
        sys.exit(1)

    uvicorn.run("app.main:app", host=host, port=port, reload=False)


# Exit codes: 0 done, 1 could not or declined, 2 needs a person at a terminal (or --yes).
def _do_reset_key(db_url: str | None, assume_yes: bool, revoke_access_keys: bool) -> int:
    if db_url:
        os.environ["DATABASE_URL"] = db_url

    from app.config import settings

    shown = _masked_url(settings.DATABASE_URL)
    print(f"\n  Database : {shown}", file=sys.stderr)
    print(
        "  This replaces the main key. The current one stops working at once, so every agent",
        file=sys.stderr,
    )
    print("  and the dashboard sign-in that use it need the new key.", file=sys.stderr)
    if revoke_access_keys:
        print("  Every access key made under Account is revoked too.", file=sys.stderr)
    else:
        print(
            "  Access keys made under Account are not changed (add --revoke-access-keys to revoke them).",
            file=sys.stderr,
        )
    print("", file=sys.stderr)

    if not assume_yes:
        # Never wait for an answer that cannot come, for example in a script or a container.
        if not sys.stdin.isatty():
            print(
                "  This is not a terminal, so nothing was changed. Add --yes to confirm.",
                file=sys.stderr,
            )
            return 2
        # Some systems call a closed or empty input a terminal; no answer is the same as "no".
        try:
            answer = input("  Continue? [y/N] ")
        except (EOFError, KeyboardInterrupt):
            answer = ""
            print("", file=sys.stderr)
        if answer.strip().lower() not in ("y", "yes"):
            print("  Nothing was changed.", file=sys.stderr)
            return 1

    from app.database import SessionLocal
    from app.services.key_file import write_key_file
    from app.services.key_reset import NoWorkspaceError, reset_main_key

    db = SessionLocal()
    try:
        raw_key, revoked = reset_main_key(db, revoke_access_keys=revoke_access_keys)
    except NoWorkspaceError:
        print(
            "  This database has no workspace yet. Start the server once so it creates one,",
            file=sys.stderr,
        )
        print("  or point --db at the database your server uses.", file=sys.stderr)
        return 1
    except Exception as error:
        db.rollback()
        print(f"  Could not reset the key in {shown}: {error}", file=sys.stderr)
        print(
            "  Check that --db (or DATABASE_URL) names the database your server uses.",
            file=sys.stderr,
        )
        return 1
    finally:
        db.close()

    key_file = write_key_file(raw_key)
    sep = "=" * 60
    print(f"\n{sep}", file=sys.stderr)
    print("  The main key was reset", file=sys.stderr)
    print("", file=sys.stderr)
    print(f"  New key   : {raw_key}", file=sys.stderr)
    if key_file:
        print(f"  Key saved : {key_file}", file=sys.stderr)
    else:
        print("  ^ Save this key. It is shown only once.", file=sys.stderr)
    if revoked:
        print(f"  Revoked   : {revoked} access key(s)", file=sys.stderr)
    print(f"{sep}\n", file=sys.stderr)
    return 0


def serve() -> None:
    import argparse

    parser = argparse.ArgumentParser(
        prog="agentmetrics-server",
        description="Start the AgentMetrics API server",
    )
    parser.add_argument(
        "--host",
        default="127.0.0.1",
        help="Host to bind (default: 127.0.0.1; use 0.0.0.0 behind a reverse proxy)",
    )
    parser.add_argument("--port", default=8099, type=int, help="Port to bind (default: 8099)")
    parser.add_argument(
        "--db",
        default=None,
        metavar="URL",
        help="Database URL. Defaults to SQLite in the per-user data directory",
    )
    parser.add_argument(
        "--open",
        action="store_true",
        dest="open_browser",
        help="Open the dashboard in a browser after starting",
    )
    sub = parser.add_subparsers(dest="command", metavar="COMMAND")
    reset = sub.add_parser(
        "reset-key",
        help="Replace a lost main key (run on the machine that hosts the server)",
    )
    reset.add_argument("--db", default=None, metavar="URL", dest="reset_db", help="Database URL")
    reset.add_argument("-y", "--yes", action="store_true", help="Do not ask for confirmation")
    reset.add_argument(
        "--revoke-access-keys",
        action="store_true",
        help="Also revoke every access key made under Account",
    )
    args = parser.parse_args()
    if args.command == "reset-key":
        sys.exit(_do_reset_key(args.reset_db, args.yes, args.revoke_access_keys))
    _do_serve(args.host, args.port, args.db, args.open_browser)


def main() -> None:
    import argparse

    parser = argparse.ArgumentParser(
        prog="agentmetrics",
        description="AgentMetrics — AI agent observability",
    )
    sub = parser.add_subparsers(dest="command", metavar="COMMAND")

    p_run = sub.add_parser("run", help="Start server in foreground")
    p_run.add_argument("--host", default="127.0.0.1")
    p_run.add_argument("--port", default=8099, type=int)
    p_run.add_argument("--db", default=None, metavar="URL")
    p_run.add_argument("--open", action="store_true", dest="open_browser")

    p_install = sub.add_parser(
        "install",
        help="Install as OS service — auto-starts on boot/login, restarts on crash",
    )
    p_install.add_argument("--port", default=8099, type=int, help="Port to bind (default: 8099)")
    p_install.add_argument(
        "--db",
        default=None,
        metavar="URL",
        help="Database URL (default: SQLite in user data directory)",
    )

    sub.add_parser("uninstall", help="Remove the installed OS service")

    sub.add_parser("start", help="Start the installed service")
    sub.add_parser("stop", help="Stop the installed service")
    sub.add_parser("restart", help="Restart the installed service")

    p_status = sub.add_parser("status", help="Show service state and HTTP health")
    p_status.add_argument("--port", default=8099, type=int)

    args = parser.parse_args()

    if args.command is None or args.command == "run":
        host = getattr(args, "host", "127.0.0.1")
        port = getattr(args, "port", 8099)
        db = getattr(args, "db", None)
        open_browser = getattr(args, "open_browser", False)
        _do_serve(host, port, db, open_browser)

    elif args.command == "install":
        from daemon import install

        install(port=args.port, db_url=args.db or "")

    elif args.command == "uninstall":
        from daemon import uninstall

        uninstall()

    elif args.command == "start":
        from daemon import start

        start()

    elif args.command == "stop":
        from daemon import stop

        stop()

    elif args.command == "restart":
        from daemon import restart

        restart()

    elif args.command == "status":
        from daemon import status

        status(port=args.port)


if __name__ == "__main__":
    serve()
