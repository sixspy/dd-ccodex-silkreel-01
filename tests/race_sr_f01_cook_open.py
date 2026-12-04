"""并发双请求脚本：race_sr_f01_cook_open。

两个线程持各自数据库连接，同时向同一茧批的「茧批开办卡位」发起开办煮茧场次。
正确实现下应仅一声成功，另一声被卡位拒绝；无锁双成即事故。

可直接运行：
    SILKREEL_DB=/tmp/race.db python -m tests.race_sr_f01_cook_open
"""
from __future__ import annotations

import os
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

CODES = ("CK-春-R1", "CK-春-R2")


def race_pairs(
    db_path: str,
    *,
    batch_id: int,
    session_codes: tuple[str, str] = CODES,
    actor: str = "reeler",
    lane: str = "甲列",
    target_cycles: int = 3,
    note: str = "并发双请求",
):
    """两线程同时开办同一茧批；返回 [(outcome, payload), ...]。

    outcome: "ok" 成功场次 id；"error" 抛错（类型与消息）。
    """
    from backend import cook_flow, store

    barrier = threading.Barrier(2, timeout=5.0)

    def worker(idx: int):
        conn = store.open_db(Path(db_path))
        try:
            barrier.wait()
            try:
                row = cook_flow.open_session(
                    conn,
                    session_code=session_codes[idx],
                    batch_id=batch_id,
                    bath_lane=lane,
                    target_cycles=target_cycles,
                    note=note,
                    actor=actor,
                )
                return ("ok", row["id"])
            except Exception as exc:  # noqa: BLE001 - 争用结果须原样记账
                return ("error", f"{type(exc).__name__}: {exc}")
        finally:
            conn.close()

    with ThreadPoolExecutor(max_workers=2) as ex:
        futures = [ex.submit(worker, i) for i in range(2)]
        return [f.result() for f in futures]


def _count(db_path: str, sql: str, args: tuple = ()) -> int:
    from backend import store

    conn = store.open_db(Path(db_path))
    try:
        return conn.execute(sql, args).fetchone()[0]
    finally:
        conn.close()


def _main() -> int:
    db_path = os.environ.get("SILKREEL_DB") or "/tmp/race_sr_f01_cook_open.db"
    p = Path(db_path)
    if p.exists():
        p.unlink()
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from backend import bath_stub, store

    conn = store.bootstrap(p)
    bath_stub.patch(conn, linked=True, last_temp_c=96.8)
    conn.close()

    out = race_pairs(str(p), batch_id=2)
    print(out)
    kept = _count(str(p), "SELECT COUNT(*) FROM cook_sessions WHERE batch_id=?", (2,))
    seats = _count(str(p), "SELECT COUNT(*) FROM cook_open_seats WHERE batch_id=?", (2,))
    cycles = _count(
        str(p),
        """SELECT COUNT(*) FROM cook_cycles c
           JOIN cook_sessions s ON s.id=c.session_id WHERE s.batch_id=?""",
        (2,),
    )
    print(f"sessions(batch=2)={kept} seats={seats} cycles={cycles}")
    ok = [o for o in out if o[0] == "ok"]
    return 0 if (len(ok) == 1 and kept == 1 and seats == 1) else 1


if __name__ == "__main__":
    raise SystemExit(_main())
