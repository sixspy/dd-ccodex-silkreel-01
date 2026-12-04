"""煮茧场次与循环。

甲路径：锁定灯核验与正式煮茧场次插入捆进同一数据库事务（BEGIN IMMEDIATE），
失败整笔回滚，正式区不增行；成功须原子占住「茧批开办卡位」。
"""
from __future__ import annotations

import sqlite3
from datetime import datetime, timezone

from backend import bath_stub, policy, store
from backend.policy import PolicyError
from backend.silk_rules import reel_rpm_for_lane, soak_minutes_for_grade, steam_setpoint

SEAT_LOCK = "茧批开办卡位"


def _lock_lamp_sql(alias: str = "b") -> str:
    return (
        f"CASE WHEN {alias}.locked=1 AND TRIM(COALESCE({alias}.lock_token,''))<>'' "
        "THEN 1 ELSE 0 END"
    )


def list_sessions(conn) -> list[dict]:
    return store.fetchall(
        conn,
        f"""
        SELECT s.*, b.batch_code, b.sort_grade, b.locked AS batch_locked,
               {_lock_lamp_sql()} AS lock_lamp,
               s.session_code AS session_code
        FROM cook_sessions s
        JOIN cocoon_batches b ON b.id=s.batch_id
        ORDER BY s.id DESC
        """,
    )


def get_session(conn, session_id: int) -> dict | None:
    return store.fetchone(
        conn,
        f"""
        SELECT s.*, b.batch_code, b.sort_grade, b.locked AS batch_locked,
               {_lock_lamp_sql()} AS lock_lamp,
               s.session_code AS session_code
        FROM cook_sessions s
        JOIN cocoon_batches b ON b.id=s.batch_id
        WHERE s.id=?
        """,
        (session_id,),
    )


def _seat_holder(conn, batch_id: int) -> dict | None:
    return store.fetchone(
        conn, "SELECT * FROM cook_open_seats WHERE batch_id=?", (batch_id,)
    )


def _assert_same_window(conn, batch_id: int) -> None:
    """场次号须与茧批主键同窗：本事务只认该茧批，不得借总览步进或邻批代签。"""
    holder = _seat_holder(conn, batch_id)
    if holder:
        raise PolicyError(
            f"{SEAT_LOCK}已被占用（场次 {holder['session_id']}），禁止重复开办"
        )
    opens = store.fetchone(
        conn,
        "SELECT id FROM cook_sessions WHERE batch_id=? AND closed=0 LIMIT 1",
        (batch_id,),
    )
    if opens:
        raise PolicyError("该茧批已有未收锅场次，禁止再开办")


def open_session(
    conn,
    *,
    session_code: str,
    batch_id: int,
    bath_lane: str,
    target_cycles: int,
    note: str,
    actor: str,
) -> dict:
    # 锁定灯为第一闸：灯灭批次无论槽温空桩状态如何都整笔拒写。
    batch = store.fetchone(conn, "SELECT * FROM cocoon_batches WHERE id=?", (batch_id,))
    if not batch:
        raise LookupError("茧批不存在")
    policy.assert_batch_locked(batch)

    # 槽温空桩为只读前置；其内部 ensure 会提交，放在取写锁之前。
    if not bath_stub.is_linked(conn):
        raise PolicyError("煮茧槽温空桩未接通，禁止开煮茧场次")
    live = bath_stub.pull_live(conn)
    if live is None or live < 90.0:
        raise PolicyError("槽温读数无效或偏低，禁止开场")

    sid: int | None = None
    try:
        store.begin_immediate(conn)
        # 甲：取写锁后在同一事务内重读锁定灯再核验，紧随其后的正式插入同笔提交。
        batch = store.fetchone(
            conn, "SELECT * FROM cocoon_batches WHERE id=?", (batch_id,)
        )
        if not batch:
            raise LookupError("茧批不存在")
        if not policy.lock_lamp_on(batch):
            raise PolicyError("锁定灯灭（未锁定或无灯凭证），禁止开煮茧场次")
        policy.assert_session_season(batch.get("batch_code") or "", session_code)
        _assert_same_window(conn, batch_id)

        now = datetime.now(timezone.utc).isoformat()
        cur = conn.execute(
            """INSERT INTO cook_sessions(
                 session_code, batch_id, bath_lane, status, closed,
                 target_cycles, operator, note, created_at)
               VALUES (?, ?, ?, '煮茧中', 0, ?, ?, ?, ?)""",
            (session_code, batch_id, bath_lane, target_cycles, actor, note, now),
        )
        sid = cur.lastrowid
        grade = batch.get("sort_grade") or "次中"
        for cycle_no in range(1, target_cycles + 1):
            conn.execute(
                """INSERT INTO cook_cycles(session_id, cycle_no, soak_minutes, steam_c, reel_rpm, recorded_at)
                   VALUES (?,?,?,?,?,?)""",
                (
                    sid,
                    cycle_no,
                    soak_minutes_for_grade(grade, cycle_no),
                    steam_setpoint(grade, cycle_no),
                    reel_rpm_for_lane(bath_lane),
                    now,
                ),
            )
        # 茧批开办卡位一次性原子占住；同批竞争到此只能一家成功。
        conn.execute(
            """INSERT INTO cook_open_seats(batch_id, session_id, actor, opened_at)
               VALUES (?,?,?,?)""",
            (batch_id, sid, actor, now),
        )
        store.write_journal(
            conn,
            actor,
            "cook.open",
            f"session:{sid}",
            {
                "session_code": session_code,
                "bath_lane": bath_lane,
                "batch_id": batch_id,
                "lock_lamp": 1,
                "seat": SEAT_LOCK,
            },
        )
        conn.commit()
    except (PolicyError, LookupError):
        conn.rollback()
        raise
    except sqlite3.IntegrityError as exc:
        conn.rollback()
        raise PolicyError(f"{SEAT_LOCK}争用失败：{exc}") from exc
    except Exception:
        conn.rollback()
        raise
    return get_session(conn, int(sid))


def close_session(conn, session_id: int, actor: str) -> dict:
    row = get_session(conn, session_id)
    if not row:
        raise LookupError("场次不存在")
    if row["closed"]:
        raise PolicyError("场次已收锅")
    now = datetime.now(timezone.utc).isoformat()
    store.begin_immediate(conn)
    try:
        conn.execute(
            "UPDATE cook_sessions SET closed=1, closed_at=?, status='已收锅' WHERE id=?",
            (now, session_id),
        )
        conn.execute(
            "DELETE FROM cook_open_seats WHERE session_id=?", (session_id,)
        )
        store.write_journal(conn, actor, "cook.close", f"session:{session_id}", {})
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    return get_session(conn, session_id)


def session_cycles(conn, session_id: int) -> list[dict]:
    return store.fetchall(
        conn,
        "SELECT * FROM cook_cycles WHERE session_id=? ORDER BY cycle_no",
        (session_id,),
    )


def cook_candidates(conn) -> dict:
    """煮茧页对读：锁定灯与场次号分栏，can_open 只认锁定灯，不认总览步进。"""
    batches = store.fetchall(
        conn,
        "SELECT id, batch_code, origin_hall, sort_grade, locked, lock_token FROM cocoon_batches ORDER BY id",
    )
    latest: dict[int, dict] = {}
    for sess in store.fetchall(
        conn, "SELECT * FROM cook_sessions ORDER BY id DESC"
    ):
        latest.setdefault(sess["batch_id"], sess)
    seat_map = {
        r["batch_id"]: r for r in store.fetchall(conn, "SELECT * FROM cook_open_seats")
    }
    rows = []
    for b in batches:
        lamp = 1 if policy.lock_lamp_on(b) else 0
        sess = latest.get(b["id"])
        session_code = sess["session_code"] if sess else ""
        occupied = b["id"] in seat_map or bool(sess and not sess["closed"])
        can_open = bool(lamp) and not occupied
        if not lamp:
            label = "锁定灯灭·禁开办"
        elif occupied:
            label = "已开办"
        else:
            label = "可开办"
        rows.append(
            {
                "batch_id": b["id"],
                "batch_code": b["batch_code"],
                "origin_hall": b["origin_hall"],
                "sort_grade": b["sort_grade"],
                "lock_lamp": lamp,
                "batch_locked": int(b.get("locked") or 0),
                "session_code": session_code,
                "occupied": occupied,
                "can_open": can_open,
                "open_label": label,
            }
        )
    return {
        "rows": rows,
        "openable": sum(1 for r in rows if r["can_open"]),
        "lamp_off": sum(1 for r in rows if not r["lock_lamp"]),
        "readout": "锁定灯与场次号分栏对读；总览步进不得代签锁定灯",
    }


def session_board(conn) -> dict:
    rows = list_sessions(conn)
    open_n = sum(1 for r in rows if not r["closed"])
    return {"open": open_n, "closed": len(rows) - open_n, "rows": rows[:40]}
