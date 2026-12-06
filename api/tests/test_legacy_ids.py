# A SQLite database written by an older version holds dashed ids in the raw-SQL tables.

import uuid

import pytest
from app.database import IS_SQLITE
from app.db_compat import strip_dashes_from_legacy_sqlite_ids
from sqlalchemy import text

pytestmark = pytest.mark.skipif(not IS_SQLITE, reason="only SQLite stores ids as text")

_INSERT_RULE = text(
    "INSERT INTO alert_rules (id, org_id, agent_id, name, metric, operator, threshold,"
    " window_minutes, notify_email, enabled) VALUES (:id, :org, NULL, :name, 'error_rate', 'gt',"
    " 5, 60, 1, 1)"
)


def _rule_names(client):
    return [r["name"] for r in client.get("/v1/alerts").json()]


def test_rules_an_older_version_wrote_with_dashes_come_back(client, db, org):
    rule_id = str(uuid.uuid4())
    db.execute(_INSERT_RULE, {"id": rule_id, "org": str(org.id), "name": "Legacy rule"})
    db.commit()
    assert "Legacy rule" not in _rule_names(client)

    assert strip_dashes_from_legacy_sqlite_ids(db.connection()) == 2
    db.commit()

    assert "Legacy rule" in _rule_names(client)
    assert client.patch(f"/v1/alerts/{rule_id}", json={"threshold": 9}).status_code == 200
    assert strip_dashes_from_legacy_sqlite_ids(db.connection()) == 0


def test_a_row_that_would_collide_is_left_alone_instead_of_failing(client, db, org):
    rule_id = uuid.uuid4()
    db.execute(_INSERT_RULE, {"id": rule_id.hex, "org": org.id.hex, "name": "Current"})
    db.execute(_INSERT_RULE, {"id": str(rule_id), "org": str(org.id), "name": "Same rule, dashed"})
    db.commit()

    strip_dashes_from_legacy_sqlite_ids(db.connection())
    db.commit()

    left = db.execute(text("SELECT COUNT(*) FROM alert_rules WHERE id LIKE '%-%'")).scalar()
    assert left == 1
