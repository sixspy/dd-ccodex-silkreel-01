"""测试：独立临时库；SR-F01 事故夹具。"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parents[1]
INCIDENT_FIXTURE = ROOT / "fixtures" / "sr_f01_incident_lamp_off_open.json"


def _reset_app_db(app_mod) -> None:
    """兼容两种连接持有方式：旧的模块级 _CONN 与新的线程本地库。"""
    app_mod._CONN = None
    reset = getattr(app_mod, "reset_db", None)
    if callable(reset):
        reset()


@pytest.fixture()
def client(tmp_path, monkeypatch):
    db_path = tmp_path / "test_silkreel.db"
    monkeypatch.setenv("SILKREEL_DB", str(db_path))
    import app as app_mod
    import backend.identity as identity

    _reset_app_db(app_mod)
    identity._TOKENS.clear()
    with TestClient(app_mod.app) as c:
        yield c
    _reset_app_db(app_mod)
    identity._TOKENS.clear()


@pytest.fixture()
def auth(client):
    r = client.post("/api/login", json={"login_name": "reeler", "password": "silk-demo"})
    assert r.status_code == 200, r.text
    token = r.json()["token"]
    return {"Authorization": f"Bearer {token}"}


def incident_payload() -> dict:
    return json.loads(INCIDENT_FIXTURE.read_text(encoding="utf-8"))


def _sqlite_exec(path: str, sql: str, args: tuple = ()) -> list[tuple]:
    conn = sqlite3.connect(path)
    try:
        rows = conn.execute(sql, args).fetchall()
        conn.commit()
        return rows
    finally:
        conn.close()


@pytest.fixture()
def sr_link_bath():
    def _link(client, auth, temp_c: float = 96.8):
        r = client.patch(
            "/api/stubs/bath", headers=auth, json={"linked": True, "last_temp_c": temp_c}
        )
        assert r.status_code == 200, r.text
        return r

    return _link


@pytest.fixture()
def sr_make_locked_batch():
    """直插一条茧批：locked/lock_token 决定锁定灯亮灭。"""

    def _make(db_path: str, batch_code: str, *, locked: int = 1, token: str = "tok") -> int:
        stamp = "2026-04-01T05:00:00+00:00" if locked else ""
        rows = _sqlite_exec(
            db_path,
            """INSERT INTO cocoon_batches(
                 batch_code, origin_hall, sort_grade, gross_kg, net_kg,
                 locked, lock_token, locked_at, sorter, note, created_at)
               VALUES (?, '南收茧厅', '上茧', 300.0, 290.0, ?, ?, ?, ?, '', ?)""",
            (batch_code, locked, token if locked else "", stamp, "reeler" if locked else "", stamp),
        )
        conn = sqlite3.connect(db_path)
        try:
            return conn.execute(
                "SELECT id FROM cocoon_batches WHERE batch_code=?", (batch_code,)
            ).fetchone()[0]
        finally:
            conn.close()

    return _make


@pytest.fixture()
def incident(tmp_path, monkeypatch):
    """用夹具「春-03灯灭却开办CK-春-01」在独立库复现事故。

    现场：茧批 茧-春-03 的 locked 标记为 1，但灯凭证 lock_token 为空（锁定灯灭），
    正式煮茧场次区却已有 CK-春-01（且场次号与茧批主键不同窗）。
    """
    db_path = tmp_path / "test_silkreel.db"
    monkeypatch.setenv("SILKREEL_DB", str(db_path))
    import app as app_mod
    import backend.identity as identity

    _reset_app_db(app_mod)
    identity._TOKENS.clear()
    with TestClient(app_mod.app) as c:
        payload = incident_payload()
        batch_state = payload["batch_state"]
        _sqlite_exec(
            str(db_path),
            """UPDATE cocoon_batches
               SET locked=?, lock_token=?, locked_at=?, sorter=?
               WHERE batch_code=?""",
            (
                batch_state["locked"],
                batch_state["lock_token"],
                batch_state["locked_at"],
                batch_state["sorter"],
                payload["batch_code"],
            ),
        )
        fs = payload["formal_session"]
        batch_row = _sqlite_exec(
            str(db_path),
            "SELECT id FROM cocoon_batches WHERE batch_code=?",
            (payload["batch_code"],),
        )[0]
        _sqlite_exec(
            str(db_path),
            """INSERT INTO cook_sessions(
                 session_code, batch_id, bath_lane, status, closed, closed_at,
                 target_cycles, operator, note, created_at)
               VALUES (?,?,?,?,?,?,?,?,?,?)""",
            (
                fs["session_code"],
                batch_row[0],
                fs["bath_lane"],
                fs["status"],
                fs["closed"],
                "",
                fs["target_cycles"],
                fs["operator"],
                fs["note"],
                fs["created_at"],
            ),
        )
        r = c.post("/api/login", json={"login_name": "reeler", "password": "silk-demo"})
        assert r.status_code == 200, r.text
        token = r.json()["token"]
        yield {
            "client": c,
            "auth": {"Authorization": f"Bearer {token}"},
            "db_path": str(db_path),
            "payload": payload,
            "batch_id": batch_row[0],
        }
    _reset_app_db(app_mod)
    identity._TOKENS.clear()
