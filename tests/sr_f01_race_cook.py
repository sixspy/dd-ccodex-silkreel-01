"""SR-F01 争用面：茧批开办卡位无锁双成须红。

两请求同茧批并发开办：无锁时两行正式场次、两套循环，须红。
正确实现下仅一声占位成功，另一声拒绝，不做部分写。
"""
from __future__ import annotations

import sqlite3

from tests.race_sr_f01_cook_open import race_pairs


def _count(db_path: str, sql: str, args: tuple = ()) -> int:
    conn = sqlite3.connect(db_path)
    try:
        return conn.execute(sql, args).fetchone()[0]
    finally:
        conn.close()


def _setup(incident, sr_link_bath):
    d = incident
    sr_link_bath(d["client"], d["auth"])
    batch_id = 2  # 茧-春-02 种子已锁、灯凭证齐全
    return d, batch_id


def test_race_no_lock_double_open_must_be_red(incident, sr_link_bath):
    """核心争用失败测：茧批开办卡位无锁双成须红。"""
    d, batch_id = _setup(incident, sr_link_bath)
    out = race_pairs(d["db_path"], batch_id=batch_id, session_codes=("CK-春-R1", "CK-春-R2"))
    ok = [o for o in out if o[0] == "ok"]
    kept = _count(d["db_path"], "SELECT COUNT(*) FROM cook_sessions WHERE batch_id=?", (batch_id,))
    cycles = _count(
        d["db_path"],
        """SELECT COUNT(*) FROM cook_cycles c
           JOIN cook_sessions s ON s.id=c.session_id WHERE s.batch_id=?""",
        (batch_id,),
    )
    assert len(ok) == 1, f"卡位无锁双成：{out}"
    assert kept == 1, f"正式场次双落：{kept} 行（{out}）"
    assert cycles == 3, f"循环行须单套 3 条，实为 {cycles}"


def test_race_loser_does_not_write_partial_rows(incident, sr_link_bath):
    """争用败者不得留下半截循环行或占位。"""
    d, batch_id = _setup(incident, sr_link_bath)
    out = race_pairs(d["db_path"], batch_id=batch_id, session_codes=("CK-春-R3", "CK-春-R4"))
    errors = [o for o in out if o[0] == "error"]
    assert len(errors) == 1, f"须正一负，实为：{out}"
    seats = _count(d["db_path"], "SELECT COUNT(*) FROM cook_open_seats WHERE batch_id=?", (batch_id,))
    assert seats == 1, f"卡位须单占，实为 {seats}"
    sessions = _count(d["db_path"], "SELECT COUNT(*) FROM cook_sessions WHERE batch_id=?", (batch_id,))
    assert sessions == 1, f"败者不得留下场次行，实为 {sessions}"


def test_race_script_exit_zero_when_sole_winner():
    """并发双请求脚本自检：单声胜利且正式区一行。"""
    import os
    import tempfile

    from tests.race_sr_f01_cook_open import _main

    old = os.environ.get("SILKREEL_DB")
    path = tempfile.mktemp(suffix=".db")
    os.environ["SILKREEL_DB"] = path
    try:
        assert _main() == 0, "并发脚本未收敛到单声胜利"
    finally:
        if old is None:
            os.environ.pop("SILKREEL_DB", None)
        else:
            os.environ["SILKREEL_DB"] = old
        if os.path.exists(path):
            os.unlink(path)
