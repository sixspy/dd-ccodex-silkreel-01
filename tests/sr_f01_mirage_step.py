"""SR-F01 乙面（假绿/幻步）：煮茧页不得把未锁定批刷成「可开办」。

本面只治显示与对读口径：锁定灯与场次号分栏对读；总览步进不得代签锁定灯；
影子/未落位意图不得升正为可开办。
实现路径选甲，故不写影子意图匣；但读侧假绿仍须红后归零。
"""
from __future__ import annotations

from tests.conftest import _sqlite_exec


def _candidate(client, auth, batch_code: str) -> dict:
    rows = client.get("/api/cook-candidates", headers=auth)
    assert rows.status_code == 200, rows.text
    for row in rows.json()["rows"]:
        if row["batch_code"] == batch_code:
            return row
    raise AssertionError(f"候选表中无 {batch_code}")


def _session_row(client, auth, session_code: str) -> dict:
    rows = client.get("/api/cook-sessions", headers=auth)
    assert rows.status_code == 200, rows.text
    for row in rows.json():
        if row["session_code"] == session_code:
            return row
    raise AssertionError(f"场次列表中无 {session_code}")


def test_mirage_incident_lamp_off_not_painted_openable(incident):
    """核心失败测乙：事故批锁定灯灭，煮茧页却不得显示「可开办」。"""
    d = incident
    row = _candidate(d["client"], d["auth"], "茧-春-03")
    assert row["lock_lamp"] == 0, "锁定灯须为灭"
    assert row["session_code"] == "CK-春-01", "场次号须单列读出"
    assert row["can_open"] is False, "灯灭批次被刷成可开办假绿"
    assert row["open_label"] != "可开办", "煮茧页不得以可开办口吻呈现灯灭批"


def test_mirage_lock_lamp_and_session_code_are_separate_columns(incident):
    """锁定灯与场次号分栏对读：不得把场次号当锁定灯或反之。"""
    d = incident
    row = _candidate(d["client"], d["auth"], "茧-春-03")
    assert row["lock_lamp"] == 0
    assert row["session_code"] == "CK-春-01"
    # 场次号存在也绝不等于锁定灯亮
    assert row["session_code"] and row["lock_lamp"] == 0

    sess = _session_row(d["client"], d["auth"], "CK-春-01")
    assert sess["lock_lamp"] == 0, "场次行须暴露锁定灯列"
    assert sess["session_code"] == "CK-春-01", "场次号须独立列"
    assert sess["batch_locked"] == 1, "库内锁定标记与灯凭证须可分别对读"


def test_mirage_overview_step_cannot_sign_lock_lamp(incident):
    """夜班不得借总览步进代签：总览煮茧步进计数非零，不等于锁定灯亮。"""
    d = incident
    dash = d["client"].get("/api/dashboard", headers=d["auth"])
    assert dash.status_code == 200
    cook_step = next(p for p in dash.json()["pipeline"] if p["key"] == "cook")
    assert cook_step["count"] >= 1, "总览确应显露既有场次"
    row = _candidate(d["client"], d["auth"], "茧-春-03")
    assert row["can_open"] is False, "总览步进计数不得被借来签锁定灯"


def test_mirage_lamp_on_batch_is_openable(incident):
    """正向对照：灯亮且无占位的春字批，才允许显示可开办。"""
    d = incident
    _sqlite_exec(
        d["db_path"],
        """INSERT INTO cocoon_batches(
             batch_code, origin_hall, sort_grade, gross_kg, net_kg,
             locked, lock_token, locked_at, sorter, note, created_at)
           VALUES ('茧-春-21','南收茧厅','上茧',300.0,290.0,1,'tok21',
                   '2026-04-01T06:00:00+00:00','reeler','','2026-04-01T06:00:00+00:00')""",
    )
    row = _candidate(d["client"], d["auth"], "茧-春-21")
    assert row["lock_lamp"] == 1
    assert row["can_open"] is True
    assert row["open_label"] == "可开办"


def test_mirage_shadow_intent_does_not_upgrade_formal_bar(incident):
    """乙面边界：没有正式场次行/没有占位时，显示仍须以锁定灯为准。"""
    d = incident
    _sqlite_exec(
        d["db_path"],
        """INSERT INTO cocoon_batches(
             batch_code, origin_hall, sort_grade, gross_kg, net_kg,
             locked, lock_token, locked_at, sorter, note, created_at)
           VALUES ('茧-春-22','南收茧厅','上茧',300.0,290.0,0,'',
                   '','','','2026-04-01T06:30:00+00:00')""",
    )
    row = _candidate(d["client"], d["auth"], "茧-春-22")
    assert row["lock_lamp"] == 0
    assert row["can_open"] is False
    assert row["session_code"] == "", "无正式场次不得凭影子意图升正"
