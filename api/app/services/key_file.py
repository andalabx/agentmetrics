# Where the main key is kept for the person who runs the server, and the code that writes it.
# Used when the server first starts and when the key is reset from the command line.

from __future__ import annotations

import os
import pathlib


# None means the file is turned off: AGENTMETRICS_KEY_FILE set to an empty string, which tests use so
# they never touch a real key.
def key_file_path() -> pathlib.Path | None:
    override = os.environ.get("AGENTMETRICS_KEY_FILE")
    if override == "":
        return None
    if override:
        return pathlib.Path(override)
    return pathlib.Path.home() / ".config" / "agentmetrics" / "initial_api_key"


# After a rotation: keeps a saved file from holding a dead key. A file the person deleted or turned off
# is not brought back.
def refresh_key_file(raw_key: str) -> None:
    path = key_file_path()
    if path is not None and path.exists():
        write_key_file(raw_key)


def write_key_file(raw_key: str) -> pathlib.Path | None:
    path = key_file_path()
    if path is None:
        return None
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        # Created private from the start, so the key is never readable by others, even for a moment.
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w") as handle:
            handle.write(raw_key + "\n")
        try:
            path.chmod(0o600)
        except OSError:
            # A file that already existed keeps its old mode, and some systems ignore modes.
            pass
    except OSError:
        return None
    return path
