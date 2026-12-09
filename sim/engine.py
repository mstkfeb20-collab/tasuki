"""故障チケットの流れを待ち行列としてシミュレートするエンジン。

現場役（ダミーデータの生成）と予測モデルの両方が、このエンジンを使う。
違いは渡すパラメータだけで、現場役には予測モデルから見えない癖（実効能力、隠れた待ち、
会議のスキップ）を入れる。

時間は15分刻みで、稼働時間のコマだけを進める。ゲート（承認会議・試験反映・リリース）は
曜日と時刻で開き、そのとき待っているチケットをまとめて次へ流す。
"""
from __future__ import annotations

import bisect
import datetime as dt
import math
import random
from dataclasses import dataclass, field

STEP_MIN = 15
STEP_H = STEP_MIN / 60

# 状態の並び。各状態は「作業」か「ゲート」。
FLOW = ["受付", "調査中", "方針承認待ち", "修正中", "修正承認", "試験反映待ち", "再テスト", "リリース待ち"]
NEXT = {s: FLOW[i + 1] if i + 1 < len(FLOW) else "クローズ" for i, s in enumerate(FLOW)}


class Calendar:
    """稼働日・稼働時間と、その中の15分コマの列。"""

    def __init__(self, start: dt.datetime, end: dt.datetime, work_start: int, work_end: int, holidays: set[dt.date]):
        self.slots: list[dt.datetime] = []
        d = start.replace(hour=0, minute=0)
        while d < end:
            if d.weekday() < 5 and d.date() not in holidays:
                t = d.replace(hour=work_start)
                while t.hour < work_end:
                    if start <= t < end:
                        self.slots.append(t)
                    t += dt.timedelta(minutes=STEP_MIN)
            d += dt.timedelta(days=1)
        self.holidays = holidays

    def work_hours_between(self, a: dt.datetime, b: dt.datetime) -> float:
        """a から b までの稼働時間（h）。"""
        i = bisect.bisect_left(self.slots, a)
        j = bisect.bisect_left(self.slots, b)
        return max(0, j - i) * STEP_H


@dataclass
class Gate:
    """曜日と時刻で開く門。weekday: 0=月曜。"""
    weekdays: tuple[int, ...]
    hour: int
    minute: int = 0
    skip_prob: float = 0.0  # 現場役だけが使う（会議が流れる確率）

    def opens_at(self, t: dt.datetime) -> bool:
        return t.weekday() in self.weekdays and t.hour == self.hour and t.minute == self.minute


@dataclass
class Params:
    pools: dict[str, int]                  # 担当プール → 人数
    pool_of: dict[str, str]                # 作業状態 → 担当プール
    service_mean: dict[str, float]         # 作業状態 → 平均作業時間（稼働h）
    service_sigma: dict[str, float]        # 作業状態 → 対数正規のばらつき
    gates: dict[str, Gate]                 # ゲート状態 → 門
    ng_rate: float                         # 再テストで差し戻される割合
    efficiency: dict[str, float] = field(default_factory=dict)   # プール → 実効能力（現場役の癖）
    hidden_hold: dict[str, tuple[float, float]] = field(default_factory=dict)  # 状態 → (発生率, 平均時間)


@dataclass
class Ticket:
    tid: str
    status: str
    entered: dt.datetime
    remaining: float = 0.0
    hold: float = 0.0


def lognormal(rng: random.Random, mean: float, sigma: float) -> float:
    mu = math.log(mean) - sigma * sigma / 2
    return rng.lognormvariate(mu, sigma)


class Engine:
    def __init__(self, params: Params, cal: Calendar, rng: random.Random, log=None):
        self.p, self.cal, self.rng = params, cal, rng
        self.tickets: dict[str, Ticket] = {}
        self.log = log  # None なら記録しない。list なら (tid, from, to, at) を積む
        self.closed: list[tuple[str, dt.datetime]] = []
        self.skipped: set[tuple[str, dt.date]] = set()

    # --- 状態の出入り ---
    def _enter(self, t: Ticket, status: str, at: dt.datetime, remaining: float | None = None):
        if self.log is not None:
            self.log.append((t.tid, t.status, status, at))
        t.status, t.entered = status, at
        if status == "クローズ":
            self.closed.append((t.tid, at))
            del self.tickets[t.tid]
            return
        if status in self.p.pool_of:
            t.remaining = remaining if remaining is not None else lognormal(
                self.rng, self.p.service_mean[status], self.p.service_sigma[status])
            h = self.p.hidden_hold.get(status)
            t.hold = lognormal(self.rng, h[1], 0.6) if h and self.rng.random() < h[0] else 0.0

    def add(self, tid: str, at: dt.datetime, status: str = "受付", remaining: float | None = None):
        t = Ticket(tid, "新規", at)
        self.tickets[tid] = t
        self._enter(t, status, at, remaining)

    def place(self, tid: str, status: str, entered: dt.datetime, remaining: float | None = None):
        """予測の初期状態として、途中のチケットを置く（記録しない）。"""
        t = Ticket(tid, status, entered)
        self.tickets[tid] = t
        if status in self.p.pool_of:
            t.remaining = remaining if remaining is not None else lognormal(
                self.rng, self.p.service_mean[status], self.p.service_sigma[status])

    # --- 1コマ進める ---
    def step(self, now: dt.datetime, arrivals: list[str]):
        # 門
        for status, gate in self.p.gates.items():
            if gate.opens_at(now):
                key = (status, now.date())
                if gate.skip_prob and self.rng.random() < gate.skip_prob:
                    self.skipped.add(key)
                    continue
                for t in [t for t in self.tickets.values() if t.status == status]:
                    self._enter(t, NEXT[status], now)
        # 到着
        for tid in arrivals:
            self.add(tid, now)
        # 作業：プールごとに、古い順に人数ぶんだけ進める
        done = []
        for pool, n in self.p.pools.items():
            eff = self.p.efficiency.get(pool, 1.0)
            cands = sorted((t for t in self.tickets.values()
                            if self.p.pool_of.get(t.status) == pool), key=lambda t: t.entered)
            served = 0
            for t in cands:
                if t.hold > 0:
                    t.hold -= STEP_H  # 人手を使わない待ち（情報待ちなど）
                    continue
                if served >= n:
                    continue
                served += 1
                t.remaining -= STEP_H * eff
                if t.remaining <= 0:
                    done.append(t)
        end = now + dt.timedelta(minutes=STEP_MIN)
        for t in done:
            if t.status == "再テスト" and self.rng.random() < self.p.ng_rate:
                self._enter(t, "修正中", end)
            else:
                self._enter(t, NEXT[t.status], end)

    def wip(self) -> dict[str, int]:
        c = {s: 0 for s in FLOW}
        for t in self.tickets.values():
            c[t.status] += 1
        return c
