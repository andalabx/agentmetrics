import os
import stat
import sys
from pathlib import Path

import pytest
from agentmetrics import daemon

PG = "postgresql://metrics:s3cr3t-pw@db.internal:5432/agentmetrics"


def test_mask_db_url_hides_only_the_password():
    assert daemon.mask_db_url(PG) == "postgresql://metrics:***@db.internal:5432/agentmetrics"
    assert "s3cr3t" not in daemon.mask_db_url(PG)
    assert daemon.mask_db_url(
        "sqlite:////home/me/.local/share/agentmetrics/agentmetrics.db"
    ).startswith("sqlite:")
    assert (
        daemon.mask_db_url("postgresql://db.internal/agentmetrics")
        == "postgresql://db.internal/agentmetrics"
    )


def test_has_secret_only_for_urls_with_a_password():
    assert daemon._has_secret(PG)
    assert not daemon._has_secret("sqlite:///x.db")
    assert not daemon._has_secret("postgresql://db.internal/agentmetrics")


@pytest.mark.skipif(os.name == "nt", reason="POSIX permission bits")
def test_private_file_is_never_group_or_world_readable(tmp_path):
    target = tmp_path / "server.env"
    daemon._write_private(target, "DATABASE_URL=x\n", secret=True)
    assert stat.S_IMODE(target.stat().st_mode) == 0o600
    # an existing, more open file is tightened too
    target.chmod(0o644)
    daemon._write_private(target, "DATABASE_URL=y\n", secret=True)
    assert stat.S_IMODE(target.stat().st_mode) == 0o600
    assert target.read_text() == "DATABASE_URL=y\n"


def test_launchd_plist_holds_no_credentials(tmp_path):
    env_file = tmp_path / "my dir" / "server.env"
    plist = daemon._launchd_plist("/opt/am dir/agentmetrics-server", 8099, env_file)
    assert "s3cr3t" not in plist and "--database-url" not in plist
    assert "/bin/sh" in plist and "server.env" in plist
    assert "'/opt/am dir/agentmetrics-server'" in plist  # quoted for the shell


def test_systemd_unit_reads_credentials_from_the_env_file(tmp_path):
    unit = daemon._systemd_unit("/usr/local/bin/agentmetrics-server", 8099, tmp_path / "server.env")
    assert f"EnvironmentFile={tmp_path / 'server.env'}" in unit
    assert "DATABASE_URL" not in unit
    assert 'ExecStart="/usr/local/bin/agentmetrics-server" --port 8099' in unit


@pytest.mark.skipif(sys.platform != "win32", reason="icacls is Windows only")
def test_windows_private_file_is_restricted_to_the_current_user(tmp_path):
    import subprocess

    target = Path(tmp_path) / "run.bat"
    daemon._write_private(target, "set DATABASE_URL=x\n", secret=True)
    acl = subprocess.run(["icacls", str(target)], capture_output=True, text=True).stdout
    assert os.environ["USERNAME"].lower() in acl.lower()
    assert "Everyone" not in acl and "BUILTIN\\Users" not in acl


def test_the_server_package_ships_an_identical_copy_of_this_module():
    """api/daemon.py is a copy so the server wheel is self-contained; the two must not drift."""
    repo = Path(__file__).resolve().parents[3]
    ours = (
        (repo / "packages" / "python" / "agentmetrics" / "daemon.py")
        .read_bytes()
        .replace(b"\r\n", b"\n")
    )
    theirs = (repo / "api" / "daemon.py").read_bytes().replace(b"\r\n", b"\n")
    assert ours == theirs, "copy packages/python/agentmetrics/daemon.py over api/daemon.py"
