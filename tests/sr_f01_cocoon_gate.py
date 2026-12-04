"""SR-F01 甲路径：锁定核验与正式煮茧场次插入同事务；失败则正式区不增行。

主链路「锁定灯灭仍开办煮茧场次」。
甲：核验 + 插入正式场次捆进同一数据库事务。
争用键：茧批开办卡位。
"""
from __future__ import annotations

import sqlite3


def _rows(db_path: str, sql: str, args: tuple = ()) -> int:
    conn = sqlite3.connect(db_path)
    try:
        return conn.execute(sql, args).fetchone()[0]
    finally:
        conn.close()


def _formal(db_path: str, batch_id: int) -> int:
    return _rows(db_path, "SELECT COUNT(*) FROM cook_sessions WHERE batch_id=?", (batch_id,))


def _count_text(db_path: str, sql: str, args: tuple = ()) -> list[str]:
    conn = sqlite3.connect(db_path)
    try:
        return [r[0] for r in conn.execute(sql, args).fetchall()]
    finally:
        conn.close()


def _open(client, auth, *, code: str, batch_id: int, lane: str = "甲列"):
    return client.post(
        "/api/cook-sessions",
        headers=auth,
        json={
            "session_code": code,
            "batch_id": batch_id,
            "bath_lane": lane,
            "target_cycles": 3,
            "note": "",
        },
    )


def test_incident_fixture_reproduces_lamp_off_formal_session(incident):
    """夹具必须复现事故：锁定灯灭，正式场次区已有 CK-春-01。"""
    d = incident
    assert _formal(d["db_path"], d["batch_id"]) == 1
    assert _rows(d["db_path"], "SELECT lock_token FROM cocoon_batches WHERE id=?", (d["batch_id"],)) == ""
    dash = d["client"].get("/api/dashboard", headers=d["auth"])
    assert dash.status_code == 200
    assert dash.json()["cook"]["open"] >= 1


def test_fail_lamp_off_open_rejected_formal_rows_unchanged(incident):
    """失败测甲核心：未锁/灯灭批次开办，整笔拒写，正式区不增行。"""
    d = incident
    before = _formal(d["db_path"], d["batch_id"])
    r = _open(d["client"], d["auth"], code="CK-春-02", batch_id=d["batch_id"], lane="东槽")
    assert r.status_code == 400, f"灯灭批次竟开成功: {r.status_code} {r.text}"
    assert "锁定" in r.json()["detail"] or "灯" in r.json()["detail"]
    assert _formal(d["db_path"], d["batch_id"]) == before, "失败后正式场次区不得增行"
    assert _rows(d["db_path"], "SELECT COUNT(*) FROM cook_cycles") == 0


def test_fail_totally_unlocked_open_rejected(incident, sr_make_locked_batch, sr_link_bath):
    """甲：真正未锁（灯灭无凭证）批次，正式区零增行。"""
    d = incident
    sr_link_bath(d["client"], d["auth"])
    bid = sr_make_locked_batch(d["db_path"], "茧-甲-未锁", locked=0)
    r = _open(d["client"], d["auth"], code="CK-甲-01", batch_id=bid, lane="东槽")
    assert r.status_code == 400, r.text
    assert _formal(d["db_path"], bid) == 0


def test_fail_missing_lock_credential_rejected(incident, sr_make_locked_batch, sr_link_bath):
    """甲：灯灭=锁凭证缺失；不得借总览步进或前端假绿代签。"""
    d = incident
    sr_link_bath(d["client"], d["auth"])
    bid = sr_make_locked_batch(d["db_path"], "茧-春-10", locked=1, token="")
    r = _open(d["client"], d["auth"], code="CK-春-10", batch_id=bid, lane="甲列")
    assert r.status_code == 400, r.text
    assert _formal(d["db_path"], bid) == 0


def test_fail_season_mismatch_rejected(incident, sr_make_locked_batch, sr_link_bath):
    """春汛只核春字头：秋字头场次号不得混开春茧批。"""
    d = incident
    sr_link_bath(d["client"], d["auth"])
    bid = sr_make_locked_batch(d["db_path"], "茧-春-11")
    r = _open(d["client"], d["auth"], code="CK-秋-01", batch_id=bid, lane="甲列")
    assert r.status_code == 400, r.text
    assert _formal(d["db_path"], bid) == 0


def test_fail_east_lane_lamp_off_rejected(incident, sr_make_locked_batch, sr_link_bath):
    """东槽灯灭开办须整笔拒写。"""
    d = incident
    sr_link_bath(d["client"], d["auth"])
    bid = sr_make_locked_batch(d["db_path"], "茧-春-12", locked=0)
    r = _open(d["client"], d["auth"], code="CK-春-12", batch_id=bid, lane="东槽")
    assert r.status_code == 400, r.text
    assert _formal(d["db_path"], bid) == 0


def test_pass_locked_lamp_on_open_succeeds(incident, sr_make_locked_batch, sr_link_bath):
    """甲正向对照：灯亮且凭证齐全可开办。"""
    d = incident
    sr_link_bath(d["client"], d["auth"])
    bid = sr_make_locked_batch(d["db_path"], "茧-春-09")
    r = _open(d["client"], d["auth"], code="CK-春-09", batch_id=bid, lane="甲列")
    assert r.status_code == 200, r.text
    assert _formal(d["db_path"], bid) == 1


def test_pass_open_writes_seat_and_pk_window(incident, sr_make_locked_batch, sr_link_bath):
    """甲：成功开办须落「茧批开办卡位」，场次号与茧批主键同窗。"""
    d = incident
    sr_link_bath(d["client"], d["auth"])
    bid = sr_make_locked_batch(d["db_path"], "茧-春-13")
    r = _open(d["client"], d["auth"], code="CK-春-13", batch_id=bid, lane="甲列")
    assert r.status_code == 200, r.text
    seat = _rows(d["db_path"], "SELECT COUNT(*) FROM cook_open_seats WHERE batch_id=?", (bid,))
    assert seat == 1, "成功开办须占住茧批开办卡位"
    codes = _count_text(
        d["db_path"], "SELECT session_code FROM cook_sessions WHERE batch_id=?", (bid,)
    )
    assert codes == ["CK-春-13"], "场次号须与茧批主键同窗落一行"


def test_pass_sort_page_exposes_lock_lamp_column(incident, sr_make_locked_batch, sr_link_bath):
    """茧批页须把锁定灯单列追读：库内 locked 与灯凭证分开呈现。"""
    d = incident
    rows = d["client"].get("/api/batches", headers=d["auth"]).json()
    row = next(r for r in rows if r["batch_code"] == "茧-春-03")
    assert row["locked"] == 1
    assert row["lock_token"] == ""
    assert row["lock_lamp"] == 0, "茧批页锁定灯须显示灭，库内锁定标记另列"


def test_pass_lock_batch_then_open_within_gate(incident, sr_make_locked_batch, sr_link_bath):
    """联改两端闸口：经分拣锁定后再开办，锁定灯亮且卡位占住。"""
    d = incident
    sr_link_bath(d["client"], d["auth"])
    bid = sr_make_locked_batch(d["db_path"], "茧-春-24", locked=0)
    from tests.conftest import _sqlite_exec

    _sqlite_exec(
        d["db_path"],
        """INSERT INTO sort_lines(batch_id, line_no, cage_count, upper_grade,
                                  defect_pct, weighed_kg, recorded_at)
           VALUES (?,1,40,'上茧',2.0,290.0,'2026-04-01T06:00:00+00:00')""",
        (bid,),
    )
    lock = d["client"].post(f"/api/batches/{bid}/lock", headers=d["auth"])
    assert lock.status_code == 200, lock.text
    assert lock.json()["lock_lamp"] == 1
    r = _open(d["client"], d["auth"], code="CK-春-24", batch_id=bid, lane="甲列")
    assert r.status_code == 200, r.text
    assert _rows(d["db_path"], "SELECT COUNT(*) FROM cook_open_seats WHERE batch_id=?", (bid,)) == 1
