"""現場役のシミュレーターで、6か月分のダミーの故障チケット履歴を作る。

出力（sim/dummy/）は、予測モデルに渡してよい4種類のデータだけ。
  tickets.csv      チケットID、起票日時、クローズ日時
  transitions.csv  ステータス遷移（チケットID、遷移元、遷移先、時刻）
  staffing.yaml    担当ごとの人数と、どのステータスを受け持つか
  calendar.yaml    稼働日・稼働時間・祝日、曜日固定の門

現場役だけが知っている癖（予測モデルには渡さない）は REALITY_ONLY にまとめてある。
"""
import csv
import datetime as dt
import json
import pathlib
import random

import yaml

from engine import Calendar, Engine, Gate, Params

OUT = pathlib.Path(__file__).parent / "dummy"
START = dt.datetime(2026, 6, 1)
END = dt.datetime(2026, 12, 1)
HOLIDAYS = [dt.date(2026, 7, 20), dt.date(2026, 8, 11), dt.date(2026, 9, 21), dt.date(2026, 9, 22),
            dt.date(2026, 9, 23), dt.date(2026, 10, 12), dt.date(2026, 11, 3), dt.date(2026, 11, 23),
            dt.date(2026, 12, 29), dt.date(2026, 12, 30), dt.date(2026, 12, 31), dt.date(2027, 1, 1),
            dt.date(2027, 1, 2), dt.date(2027, 1, 3), dt.date(2027, 1, 11)]

STAFFING = {
    "開発管理": {"people": 2, "statuses": ["受付", "修正承認"]},
    "協力会社": {"people": 4, "statuses": ["調査中", "修正中"]},
    "テスト担当": {"people": 2, "statuses": ["再テスト"]},
}
CALENDAR = {
    "work_hours": {"start": 9, "end": 17},
    "holidays": [d.isoformat() for d in HOLIDAYS],
    "gates": {
        "方針承認待ち": {"name": "承認会議", "weekdays": [3], "time": "15:00"},
        "試験反映待ち": {"name": "試験可能日", "weekdays": [1, 4], "time": "10:00"},
        "リリース待ち": {"name": "リリース可能日", "weekdays": [2], "time": "16:00"},
    },
}

# 現場の本当の姿（予測モデルからは見えない）
REALITY_ONLY = {
    "service_mean": {"受付": 0.5, "調査中": 3.0, "修正中": 4.0, "修正承認": 1.0, "再テスト": 3.0},
    "service_sigma": {"受付": 0.5, "調査中": 0.8, "修正中": 0.7, "修正承認": 0.5, "再テスト": 0.6},
    "efficiency": {"協力会社": 0.85},                 # 兼任で実効能力は85%
    "hidden_hold": {"調査中": (0.25, 12.0)},          # 25%が情報待ちで平均12稼働時間止まる
    "meeting_skip": 0.10,                             # 承認会議が流れる週が1割
    "ng_rate": 0.12,
    "arrivals_per_day": [                             # 稼働日あたりの起票件数
        (dt.date(2026, 6, 1), 2.5), (dt.date(2026, 9, 1), 4.2), (dt.date(2026, 10, 19), 3.0)],
}


def rate_on(d: dt.date) -> float:
    r = REALITY_ONLY["arrivals_per_day"][0][1]
    for since, v in REALITY_ONLY["arrivals_per_day"]:
        if d >= since:
            r = v
    return r


def poisson(rng: random.Random, lam: float) -> int:
    k, p, l = 0, 1.0, pow(2.718281828459045, -lam)
    while True:
        p *= rng.random()
        if p <= l:
            return k
        k += 1


def main(seed: int = 7):
    rng = random.Random(seed)
    cal = Calendar(START, END, 9, 17, set(HOLIDAYS))
    gates = {s: Gate(tuple(g["weekdays"]), int(g["time"][:2]), int(g["time"][3:]),
                     REALITY_ONLY["meeting_skip"] if s == "方針承認待ち" else 0.0)
             for s, g in CALENDAR["gates"].items()}
    params = Params(
        pools={k: v["people"] for k, v in STAFFING.items()},
        pool_of={s: k for k, v in STAFFING.items() for s in v["statuses"]},
        service_mean=REALITY_ONLY["service_mean"], service_sigma=REALITY_ONLY["service_sigma"],
        gates=gates, ng_rate=REALITY_ONLY["ng_rate"],
        efficiency=REALITY_ONLY["efficiency"], hidden_hold=REALITY_ONLY["hidden_hold"])
    log = []
    eng = Engine(params, cal, rng, log)

    # 稼働日ごとの起票を、その日のコマにばらまく
    by_day: dict[dt.date, list[dt.datetime]] = {}
    for s in cal.slots:
        by_day.setdefault(s.date(), []).append(s)
    arrivals: dict[dt.datetime, list[str]] = {}
    n = 0
    for d, slots in by_day.items():
        for _ in range(poisson(rng, rate_on(d))):
            n += 1
            arrivals.setdefault(rng.choice(slots), []).append(f"BUG-{n:04d}")
    for s in cal.slots:
        eng.step(s, arrivals.get(s, []))

    OUT.mkdir(exist_ok=True)
    created = {tid: at for tid, frm, to, at in log if frm == "新規"}
    closed = {tid: at for tid, frm, to, at in log if to == "クローズ"}
    with open(OUT / "tickets.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["ticket_id", "created_at", "closed_at"])
        for tid in sorted(created):
            w.writerow([tid, created[tid].isoformat(), closed[tid].isoformat() if tid in closed else ""])
    with open(OUT / "transitions.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["ticket_id", "from_status", "to_status", "at"])
        for tid, frm, to, at in log:
            w.writerow([tid, frm, to, at.isoformat()])
    (OUT / "staffing.yaml").write_text(yaml.safe_dump(STAFFING, allow_unicode=True, sort_keys=False), encoding="utf-8")
    (OUT / "calendar.yaml").write_text(yaml.safe_dump(CALENDAR, allow_unicode=True, sort_keys=False), encoding="utf-8")
    # 答え合わせ用（予測モデルは読まない）
    truth = {k: (v if k != "arrivals_per_day" else [[d.isoformat(), r] for d, r in v]) for k, v in REALITY_ONLY.items()}
    truth["hidden_hold"] = {k: list(v) for k, v in REALITY_ONLY["hidden_hold"].items()}
    truth["skipped_meetings"] = sorted(d.isoformat() for s, d in eng.skipped)
    (OUT / "_truth.json").write_text(json.dumps(truth, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"tickets={len(created)} closed={len(closed)} open={len(created) - len(closed)} transitions={len(log)}")


if __name__ == "__main__":
    main()
