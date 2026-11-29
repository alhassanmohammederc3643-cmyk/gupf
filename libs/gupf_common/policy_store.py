"""SQLite-backed policy store + daily spend tracking (shared by in-process and service modes)."""
from __future__ import annotations
import json, os, sqlite3, time, threading
from .models import PolicyRule
from contextlib import contextmanager

SCHEMA = """
CREATE TABLE IF NOT EXISTS policies(
  agent_id TEXT PRIMARY KEY, rule_json TEXT NOT NULL, active INTEGER DEFAULT 1, updated_at TEXT);
CREATE TABLE IF NOT EXISTS audit(
  id INTEGER PRIMARY KEY AUTOINCREMENT, agent_id TEXT NOT NULL, event TEXT NOT NULL,
  detail TEXT, created_at TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS spend_day(
  agent_id TEXT NOT NULL, day TEXT NOT NULL, amount_minor INTEGER NOT NULL DEFAULT 0,
  PRIMARY KEY(agent_id, day));
CREATE TABLE IF NOT EXISTS spend_seen(
  agent_id TEXT NOT NULL, idem_key TEXT NOT NULL, amount_minor INTEGER NOT NULL, day TEXT NOT NULL,
  PRIMARY KEY(agent_id, idem_key));
"""

_INITED: set = set()
_INIT_LOCK = threading.Lock()

@contextmanager
def db():
    c = sqlite3.connect(os.environ.get("POLICY_DB", "policy.db"), timeout=10)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA journal_mode=WAL")
    c.execute("PRAGMA busy_timeout=10000")
    path = c.execute("PRAGMA database_list").fetchall()[0][2]
    if path not in _INITED:
        with _INIT_LOCK:
            if path not in _INITED:
                c.executescript(SCHEMA)
                c.commit()
                _INITED.add(path)
    try:
        yield c
        c.commit()
    except Exception:
        c.rollback()
        raise
    finally:
        c.close()

def init():
    pass

def get_rule(agent_id):
    init()
    with db() as c:
        row = c.execute("SELECT rule_json FROM policies WHERE agent_id=? AND active=1", (agent_id,)).fetchone()
    return PolicyRule.model_validate_json(row["rule_json"]) if row else None

def put_rule(rule: PolicyRule):
    init()
    with db() as c:
        c.execute("""INSERT INTO policies VALUES (?,?,1,?)
                     ON CONFLICT(agent_id) DO UPDATE SET rule_json=?, active=1, updated_at=?""",
                  (rule.agent_id, rule.model_dump_json(), _now(), rule.model_dump_json(), _now()))
    audit(rule.agent_id, "policy_upserted", rule.model_dump_json())

def audit(agent_id, event, detail):
    init()
    with db() as c:
        c.execute("INSERT INTO audit(agent_id, event, detail, created_at) VALUES (?,?,?,?)",
                  (agent_id, event, detail, _now()))

def daily_spent(agent_id, day=None):
    init()
    day = day or time.strftime("%Y-%m-%d", time.gmtime())
    with db() as c:
        row = c.execute("SELECT amount_minor AS total_minor FROM spend_day WHERE agent_id=? AND day=?", (agent_id, day)).fetchone()
    return row["total_minor"] if row else 0

def record_spend_if_absent(agent_id, amount_minor, idem_key, day=None):
    """Record spend once per transfer (idem-keyed) so approvals don't double-count."""
    init()
    day = day or time.strftime("%Y-%m-%d", time.gmtime())
    with db() as c:
        dup = c.execute("SELECT 1 FROM spend_seen WHERE agent_id=? AND idem_key=?", (agent_id, idem_key)).fetchone()
        if dup:
            return False
        c.execute("INSERT INTO spend_seen VALUES (?,?,?,?)", (agent_id, idem_key, amount_minor, day))
        c.execute("""INSERT INTO spend_day VALUES (?,?,?) ON CONFLICT(agent_id, day)
                     DO UPDATE SET amount_minor=amount_minor+?""", (agent_id, day, amount_minor, amount_minor))
    audit(agent_id, "spend_recorded", json.dumps({"idem_key": idem_key, "amount_minor": amount_minor}))
    return True

def _now():
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
