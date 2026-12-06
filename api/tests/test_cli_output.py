import cli


def test_the_startup_line_never_shows_a_database_password():
    shown = cli._masked_url("postgresql://agent:hunter2@db.example.com:5432/metrics")
    assert "hunter2" not in shown
    assert "db.example.com" in shown and "agent" in shown


def test_a_sqlite_path_and_a_bad_url_are_handled():
    assert (
        cli._masked_url("sqlite:////home/me/agentmetrics.db")
        == "sqlite:////home/me/agentmetrics.db"
    )
    assert cli._masked_url("not a url") == "(not a valid database URL)"
