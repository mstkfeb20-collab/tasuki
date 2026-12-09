"""4種類のデータだけから渋滞を予測する。

入力（sim/dummy/、実データに差し替え可能）
  transitions.csv  ステータス遷移の時刻
  tickets.csv      起票・クローズの時刻
  staffing.yaml    担当ごとの人数と受け持つステータス
  calendar.yaml    稼働日・稼働時間・祝日、曜日固定の門

推定するもの
  到着     直近4週の稼働日あたり起票件数
  作業時間 ステータスの滞留時間のうち「担当が空いていたとき」のもの（待ちを含みにくい）
  差し戻し 再テストから修正中へ戻った割合
予測       エンジン（engine.py）をモンテカルロで回し、日ごとの滞留件数とリードタイムの分布を出す
"""
from __future__ import annotations

import csv
import datetime as dt
import json
import math
import pathlib
import random
import statistics as st
from collections import defaultdict

import yaml

from engine import FLOW, Calendar, Engine, Gate, Params

DIR = pathlib.Path(__file__).parent
DATA = DIR / "dummy"


# ---------- 入力 ----------
def load():
    tr = [(r["ticket_id"], r["from_status"], r["to_status"], dt.datetime.fromisoformat(r["at"]))
          for r in csv.DictReader(open(DATA / "transitions.csv", encoding="utf-8"))]
    tr.sort(key=lambda x: x[3])
    created = {r["ticket_id"]: dt.datetime.fromisoformat(r["created_at"])
               for r in csv.DictReader(open(DATA / "tickets.csv", encoding="utf-8"))}
    staff = yaml.safe_load(open(DATA / "staffing.yaml", encoding="utf-8"))
    calc = yaml.safe_load(open(DATA / "calendar.yaml", encoding="utf-8"))
    return tr, created, staff, calc


def make_calendar(calc, start, end):
    hol = {dt.date.fromisoformat(d) for d in calc["holidays"]}
    return Calendar(start, end, calc["work_hours"]["start"], calc["work_hours"]["end"], hol)


def snapshot(tr, at):
    """at 時点の各チケットの状態と、その状態に入った時刻。"""
    st_, ent = {}, {}
    for tid, frm, to, t in tr:
        if t >= at:
            break
        st_[tid], ent[tid] = to, t
    return {tid: (s, ent[tid]) for tid, s in st_.items() if s != "クローズ"}


# ---------- 推定 ----------
def estimate(tr, created, staff, calc, cutoff, window_weeks=4, arrivals_override=None):
    cal = make_calendar(calc, min(created.values()), cutoff)
    tr = [x for x in tr if x[3] < cutoff]
    pool_of = {s: k for k, v in staff.items() for s in v["statuses"]}
    people = {k: v["people"] for k, v in staff.items()}

    # 状態ごとの滞在（入った時刻、出た時刻）と、入った時点の担当プールの混み具合
    visits = defaultdict(list)
    cur = {}
    load_ = defaultdict(int)  # プールの仕掛かり数
    for tid, frm, to, t in tr:
        if tid in cur:
            s0, t0, busy0 = cur.pop(tid)
            visits[s0].append((cal.work_hours_between(t0, t), busy0))
            if s0 in pool_of:
                load_[pool_of[s0]] -= 1
        if to != "クローズ":
            busy = load_[pool_of[to]] if to in pool_of else 0
            cur[tid] = (to, t, busy)
            if to in pool_of:
                load_[pool_of[to]] += 1

    service_mean, service_sigma, basis = {}, {}, {}
    for s in pool_of:
        allv = [h for h, b in visits[s] if h > 0]
        free = [h for h, b in visits[s] if h > 0 and b < people[pool_of[s]]]  # 担当が空いていた
        use = free if len(free) >= 15 else allv
        use = sorted(use)[: max(1, int(len(use) * 0.9))]  # 上位1割の外れ値を除く
        service_mean[s] = st.mean(use)
        logs = [math.log(h) for h in use]
        service_sigma[s] = max(0.3, min(1.2, st.pstdev(logs)))
        basis[s] = {"samples": len(use), "all_mean": round(st.mean(allv), 2) if allv else None}

    # 処理能力の補正：担当が詰まっていた週の処理件数から「実際に出せる上限」を出し、
    # 作業時間の見積もりが楽観的すぎれば引き上げる（兼任などで人数ぶん働けていない分を吸収する）
    hours_day = calc["work_hours"]["end"] - calc["work_hours"]["start"]
    calib = {}
    for pool, n_ in people.items():
        sts = [s for s in pool_of if pool_of[s] == pool]
        weeks = defaultdict(lambda: [0, 0, set()])  # 週 → [完了数, 混雑コマ, 稼働日]
        # 完了（その担当の状態から出た遷移）
        for tid, frm, to, t in tr:
            if frm in sts:
                weeks[t.date() - dt.timedelta(days=t.weekday())][0] += 1
        # 混雑の判定：日次の終業時点で仕掛かりが人数の1.5倍以上
        day_set = sorted({s.date() for s in cal.slots})
        for d in day_set:
            snap = snapshot(tr, dt.datetime.combine(d, dt.time(calc["work_hours"]["end"])))
            w = d - dt.timedelta(days=d.weekday())
            weeks[w][2].add(d)
            if sum(1 for s, _ in snap.values() if s in sts) >= n_ * 1.5:
                weeks[w][1] += 1
        sat = [(c, len(ds)) for w, (c, busy, ds) in weeks.items() if ds and busy >= len(ds) - 1 and c > 0]
        est_avg = sum(service_mean[s] * len(visits[s]) for s in sts) / max(1, sum(len(visits[s]) for s in sts))
        if len(sat) >= 2:
            per_visit = n_ * hours_day * sum(d for c, d in sat) / sum(c for c, d in sat)
            factor = max(1.0, per_visit / est_avg)
            for s in sts:
                service_mean[s] *= factor
            calib[pool] = {"saturated_weeks": len(sat), "factor": round(factor, 2)}
        else:
            calib[pool] = {"saturated_weeks": len(sat), "factor": 1.0}

    from_rt = [1 for tid, frm, to, t in tr if frm == "再テスト"]
    ng = [1 for tid, frm, to, t in tr if frm == "再テスト" and to == "修正中"]
    ng_rate = len(ng) / len(from_rt) if from_rt else 0.0

    # 直近の到着
    w0 = cutoff - dt.timedelta(weeks=window_weeks)
    days = {s.date() for s in cal.slots if s >= w0}
    n = sum(1 for tid, c in created.items() if w0 <= c < cutoff)
    lam = arrivals_override if arrivals_override is not None else n / max(1, len(days))

    gates = {s: Gate(tuple(g["weekdays"]), int(g["time"][:2]), int(g["time"][3:])) for s, g in calc["gates"].items()}
    params = Params(pools=dict(people), pool_of=pool_of, service_mean=service_mean,
                    service_sigma=service_sigma, gates=gates, ng_rate=ng_rate)
    hours = calc["work_hours"]["end"] - calc["work_hours"]["start"]
    util = {}
    for k, n_ in people.items():
        demand = sum(service_mean[s] * (1 + (ng_rate if s == "修正中" else 0)) for s in pool_of if pool_of[s] == k)
        util[k] = lam * demand / (n_ * hours)
    return params, lam, {"service_mean": service_mean, "service_sigma": service_sigma, "ng_rate": ng_rate,
                         "arrivals_per_day": lam, "utilization": util, "basis": basis, "calibration": calib}


# ---------- 予測 ----------
def poisson(rng, lam):
    k, p, l = 0, 1.0, math.exp(-lam)
    while True:
        p *= rng.random()
        if p <= l:
            return k
        k += 1


def simulate(params, lam, tr, created, calc, start, end, runs=200, seed=1):
    cal = make_calendar(calc, start, end)
    snap = snapshot(tr, start)
    days = sorted({s.date() for s in cal.slots})
    last_slot = {}
    for s in cal.slots:
        last_slot[s.date()] = s
    wip_days = defaultdict(list)       # day -> list of dict
    lead = []
    for r in range(runs):
        rng = random.Random(seed * 1000 + r)
        eng = Engine(params, cal, rng)
        for tid, (s, ent) in snap.items():
            eng.place(tid, s, ent)
        arr = defaultdict(list)
        k = 0
        by_day = defaultdict(list)
        for s in cal.slots:
            by_day[s.date()].append(s)
        for d in days:
            for _ in range(poisson(rng, lam)):
                k += 1
                arr[rng.choice(by_day[d])].append(f"F{k:05d}")
        made = {}
        for s in cal.slots:
            for tid in arr.get(s, []):
                made[tid] = s
            eng.step(s, arr.get(s, []))
            if s == last_slot[s.date()]:
                wip_days[s.date()].append(eng.wip())
        for tid, at in eng.closed:
            c = made.get(tid) or created.get(tid)
            if c and c >= start:
                lead.append((at - c).total_seconds() / 86400)
    return days, wip_days, lead


def actual_wip(tr, days, calc):
    out = {}
    for d in days:
        at = dt.datetime.combine(d, dt.time(calc["work_hours"]["end"]))
        snap = snapshot(tr, at)
        c = {s: 0 for s in FLOW}
        for s, _ in snap.values():
            if s in c:
                c[s] += 1
        out[d] = c
    return out


def q(xs, p):
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(p * (len(xs) - 1) + 0.5))]


def series(days, wip_days, pick):
    rows = []
    for d in days:
        v = [pick(w) for w in wip_days[d]]
        rows.append({"d": d.isoformat(), "p10": q(v, .1), "p50": q(v, .5), "p90": q(v, .9)})
    return rows


def pools_of(staff):
    return {k: v["statuses"] for k, v in staff.items()}


def main():
    tr, created, staff, calc = load()
    pools = pools_of(staff)
    result = {"pools": pools, "flow": FLOW}

    # 実績の推移（全期間、週ごと）
    first = dt.datetime(2026, 6, 1)
    endall = dt.datetime(2026, 12, 1)
    calall = make_calendar(calc, first, endall)
    alldays = sorted({s.date() for s in calall.slots})
    act = actual_wip(tr, alldays, calc)
    result["actual"] = [{"d": d.isoformat(), **act[d]} for d in alldays]
    # 週ごとの起票件数
    wk = defaultdict(int)
    for c in created.values():
        wk[(c.date() - dt.timedelta(days=c.weekday())).isoformat()] += 1
    result["arrivals_weekly"] = [{"w": k, "n": wk[k]} for k in sorted(wk)]

    # バックテスト
    bt = []
    for name, cut, until, override in [
        ("安定期（8/3時点で4週先）", dt.datetime(2026, 8, 3), dt.datetime(2026, 8, 29), None),
        ("山場の最中・到着は直近4週から推定（9/28時点で3週先）", dt.datetime(2026, 9, 28), dt.datetime(2026, 10, 17), None),
        ("山場の最中・到着を試験計画から1日4.2件と入力", dt.datetime(2026, 9, 28), dt.datetime(2026, 10, 17), 4.2),
        ("山場の後・到着を1日3件と入力（10/19時点で6週先）", dt.datetime(2026, 10, 19), dt.datetime(2026, 12, 1), 3.0),
    ]:
        params, lam, est = estimate(tr, created, staff, calc, cut, arrivals_override=override)
        days, wip_days, lead = simulate(params, lam, tr, created, calc, cut, until)
        act_ = actual_wip(tr, days, calc)
        tot = series(days, wip_days, lambda w: sum(w.values()))
        ven = series(days, wip_days, lambda w: sum(w[s] for s in pools["協力会社"]))
        for row, d in zip(tot, days):
            row["actual"] = sum(act_[d].values())
        for row, d in zip(ven, days):
            row["actual"] = sum(act_[d][s] for s in pools["協力会社"])
        inside = sum(1 for r in tot if r["p10"] <= r["actual"] <= r["p90"]) / len(tot)
        mape = st.mean(abs(r["p50"] - r["actual"]) / max(1, r["actual"]) for r in tot)
        bt.append({"name": name, "cutoff": cut.date().isoformat(), "until": until.date().isoformat(),
                   "est": est, "total": tot, "vendor": ven, "coverage": inside, "mape": mape})
        print(f"[backtest] {name}: λ={lam:.2f} coverage={inside:.0%} MAPE={mape:.0%} util={ {k: round(v, 2) for k, v in est['utilization'].items()} }")
    result["backtests"] = bt

    # what-if（12/1から8週）
    cut, until = dt.datetime(2026, 12, 1), dt.datetime(2027, 1, 26)
    base, lam0, est0 = estimate(tr, created, staff, calc, cut)
    result["estimate"] = est0

    def variant(mult=1.0, ai=0.0, ven_plus=0, test_plus=0, meetings=None):
        p = Params(pools=dict(base.pools), pool_of=base.pool_of, service_mean=dict(base.service_mean),
                   service_sigma=base.service_sigma, gates=dict(base.gates), ng_rate=base.ng_rate)
        for s in ("調査中", "修正中"):
            p.service_mean[s] *= (1 - ai)
        p.pools["協力会社"] += ven_plus
        p.pools["テスト担当"] += test_plus
        if meetings:
            g = p.gates["方針承認待ち"]
            p.gates["方針承認待ち"] = Gate(meetings, g.hour, g.minute)
        return p, lam0 * mult

    scen = [
        ("現状のまま", dict()),
        ("山場（起票1.5倍）", dict(mult=1.5)),
        ("山場＋AIで調査・修正-40%", dict(mult=1.5, ai=0.4)),
        ("山場＋協力会社+1人", dict(mult=1.5, ven_plus=1)),
        ("山場＋承認会議を週2回", dict(mult=1.5, meetings=(0, 3))),
        ("山場＋AI-40%＋テスト担当+1人", dict(mult=1.5, ai=0.4, test_plus=1)),
    ]
    out = []
    for name, kw in scen:
        p, lam = variant(**kw)
        days, wip_days, lead = simulate(p, lam, tr, created, calc, cut, until, runs=150)
        by_state = {s: st.mean(st.mean(w[s] for w in wip_days[d]) for d in days[-20:]) for s in FLOW}
        hours = calc["work_hours"]["end"] - calc["work_hours"]["start"]
        util = {}
        for k, n_ in p.pools.items():
            demand = sum(p.service_mean[s] * (1 + (p.ng_rate if s == "修正中" else 0)) for s in p.pool_of if p.pool_of[s] == k)
            util[k] = lam * demand / (n_ * hours)
        out.append({"name": name, "arrivals": lam, "lead_p50": q(lead, .5), "lead_p90": q(lead, .9),
                    "total": series(days, wip_days, lambda w: sum(w.values())),
                    "end_by_state": by_state, "utilization": util})
        print(f"[what-if] {name}: λ={lam:.2f} LT50={q(lead, .5):.1f}日 LT90={q(lead, .9):.1f}日 末尾WIP={sum(by_state.values()):.0f} util={ {k: round(v, 2) for k, v in util.items()} }")
    result["scenarios"] = out

    truth = json.loads((DATA / "_truth.json").read_text(encoding="utf-8"))
    result["truth"] = truth
    (DIR / "out").mkdir(exist_ok=True)
    (DIR / "out" / "result.json").write_text(json.dumps(result, ensure_ascii=False, default=str), encoding="utf-8")
    print("estimate:", json.dumps({k: (v if not isinstance(v, dict) else {a: round(b, 2) if isinstance(b, float) else b for a, b in v.items()}) for k, v in est0.items()}, ensure_ascii=False))




def embed():
    """結果を viewer/forecast.html に埋め込む（ファイル単体で開けるようにする）。"""
    import re
    html_p = DIR.parent / "viewer" / "forecast.html"
    data = (DIR / "out" / "result.json").read_text(encoding="utf-8").replace("</", "<\\/")
    html = html_p.read_text(encoding="utf-8")
    html = re.sub(r'(<script id="data" type="application/json">)(.*?)(</script>)',
                  lambda m: m.group(1) + data + m.group(3), html, count=1, flags=re.S)
    html_p.write_text(html, encoding="utf-8")
    print(html_p)


if __name__ == "__main__":
    main()
    embed()
