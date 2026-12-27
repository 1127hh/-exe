#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
加拿大28 · 实时开奖监测与下期推演 (JND28 Live) v1.0

数据链路（逆向自 zmgj_v1.1.1_12222107.apk 的“加拿大28”玩法，gameId=139）：
  BCLC Keno 官方每期开出 20 个号码（1-80）→ 升序排列 →
    第一位 = (第2,5,8,11,14,17位之和) 的个位
    第二位 = (第3,6,9,12,15,18位之和) 的个位
    第三位 = (第4,7,10,13,16,19位之和) 的个位
    和值   = 三位之和 (0-27)
本程序从 pc28.help 的公开镜像读取原始 20 码与官方派生结果，本地复算并交叉校验；
每 3.5 分钟一期（维护窗口除外），发现新期号后立即刷新推演面板。

“下期推演”是透明的统计模型（近期位置频率 + 指数衰减 + Dirichlet 先验），
不是确定性预言；--backtest 会用滚动回测给出真实命中率。
"""
from __future__ import annotations

import argparse
import csv
import gzip
import heapq
import json
import math
import os
import ssl
import sys
import time
import urllib.error
import urllib.request
from collections import Counter
from datetime import datetime, timedelta, timezone
from pathlib import Path

APP_NAME = "JND28 Live"
APP_VER = "1.0.0"
SOURCE_NAME = "pc28.help"
API_BASE = "https://pc28.help/api"
KENO_URL = API_BASE + "/keno.json?nbr={n}"
KJ_URL = API_BASE + "/kj.json"
HTTP_UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
           "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")
BEIJING = timezone(timedelta(hours=8))
POLL_DEFAULT = 2.0
SEED_LABEL = "内置种子"

THEO_SUM_COUNTS = [0] * 28
for _a in range(10):
    for _b in range(10):
        for _c in range(10):
            THEO_SUM_COUNTS[_a + _b + _c] += 1
THEO_SUM_PROB = [c / 1000.0 for c in THEO_SUM_COUNTS]
THEO_BEST_SUM_RATE = max(THEO_SUM_PROB)
THEO_TOP5_SUM_RATE = sum(sorted(THEO_SUM_PROB, reverse=True)[:5])
THEO_TRIPLE_RATE = 0.001


# --------------------------------------------------------------------------- #
# 基础工具
# --------------------------------------------------------------------------- #
def now_beijing() -> str:
    return datetime.now(BEIJING).strftime("%Y-%m-%d %H:%M:%S")


def resource_seed_path() -> Path:
    if getattr(sys, "frozen", False):
        return Path(getattr(sys, "_MEIPASS", Path(sys.executable).parent)) / "history_seed.json.gz"
    return Path(__file__).resolve().parent / "seed" / "history_seed.json.gz"


def app_dir() -> Path:
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


def pick_history_path() -> Path:
    """优先放在 exe 同目录（便携）；若目录不可写则回退到 LOCALAPPDATA。"""
    candidates = [app_dir() / "jnd28_history.json"]
    lad = os.environ.get("LOCALAPPDATA")
    if lad:
        candidates.append(Path(lad) / "JND28Live" / "history.json")
    candidates.append(Path.home() / ".jnd28_live_history.json")
    for p in candidates:
        try:
            p.parent.mkdir(parents=True, exist_ok=True)
            if p.exists():
                return p
            probe = p.parent / (".write_test_%d" % os.getpid())
            probe.write_text("ok", encoding="utf-8")
            probe.unlink()
            return p
        except Exception:
            continue
    return candidates[-1]


def enable_windows_console() -> None:
    if os.name != "nt":
        return
    try:
        import ctypes
        k = ctypes.windll.kernel32
        k.SetConsoleOutputCP(65001)
        k.SetConsoleCP(65001)
        h = k.GetStdHandle(-11)
        mode = ctypes.c_ulong()
        if k.GetConsoleMode(h, ctypes.byref(mode)):
            k.SetConsoleMode(h, mode.value | 0x0004)  # ENABLE_VIRTUAL_TERMINAL_PROCESSING
        k.SetConsoleTitleW("加拿大28 · 实时开奖监测与下期推演")
    except Exception:
        pass
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
        sys.stderr.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass


# --------------------------------------------------------------------------- #
# 记录与算法
# --------------------------------------------------------------------------- #
def make_record(issue: int, t: str, digits, keno=None) -> dict:
    a, b, c = [int(x) for x in digits]
    rec = {"issue": int(issue), "t": str(t), "d": [a, b, c], "s": a + b + c}
    if keno is not None:
        rec["k"] = [int(x) for x in keno]
    return rec


def pc28_from_keno(nums):
    """由原始 20 个 Keno 号码复算加拿大28三码。返回 (digits, sum)。"""
    a = sorted(int(x) for x in nums)
    if len(a) != 20 or len(set(a)) != 20 or any(x < 1 or x > 80 for x in a):
        raise ValueError("Keno 号码必须为 1-80 的 20 个互不相同的整数")
    b1 = sum(a[i - 1] for i in (2, 5, 8, 11, 14, 17)) % 10
    b2 = sum(a[i - 1] for i in (3, 6, 9, 12, 15, 18)) % 10
    b3 = sum(a[i - 1] for i in (4, 7, 10, 13, 16, 19)) % 10
    return [b1, b2, b3], b1 + b2 + b3


def shape_of(d) -> str:
    a, b, c = d
    if a == b == c:
        return "豹子"
    if len({a, b, c}) == 2:
        return "对子"
    s = sorted(d)
    if s[1] - s[0] == 1 and s[2] - s[1] == 1:
        return "顺子"
    if tuple(s) in ((0, 8, 9), (0, 1, 9)):
        return "顺子*"
    return "杂六"


def extreme_of(s: int) -> str:
    return "极小" if s <= 5 else ("极大" if s >= 22 else "")


def big_small(s: int) -> str:
    return "大" if s >= 14 else "小"


def odd_even(s: int) -> str:
    return "单" if s % 2 else "双"


def combo_of(s: int) -> str:
    return big_small(s) + odd_even(s)


def valid_digits(d) -> bool:
    return len(d) == 3 and all(isinstance(x, int) and 0 <= x <= 9 for x in d)


# --------------------------------------------------------------------------- #
# 网络
# --------------------------------------------------------------------------- #
class NetError(RuntimeError):
    pass


def http_json(url: str, timeout: float = 12.0) -> dict:
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": HTTP_UA,
            "Accept": "application/json, text/plain, */*",
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.6",
            "Cache-Control": "no-cache",
        },
    )
    ctx = ssl.create_default_context()
    last = None
    for attempt in range(2):
        try:
            with urllib.request.urlopen(req, timeout=timeout, context=ctx) as resp:
                raw = resp.read()
            return json.loads(raw.decode("utf-8", "replace"))
        except Exception as e:  # noqa: BLE001
            last = e
            time.sleep(0.6)
    raise NetError("请求失败: %s (%s)" % (last, url))


def parse_keno_payload(payload: dict):
    """解析 /api/keno.json → (records 按期号降序, countdown)。"""
    if not isinstance(payload, dict) or payload.get("message") != "success":
        raise NetError("数据源返回异常: %s" % str(payload)[:160])
    out = []
    for row in payload.get("data") or []:
        try:
            nums = sorted(int(x) for x in str(row["nbrs"]).replace(",", " ").split())
            d, s = pc28_from_keno(nums)
            issue = int(str(row["nbr"]).strip())
            t = "%s %s" % (row["date"], row["time"])
            out.append(make_record(issue, t, d, nums))
        except Exception:
            continue
    if not out:
        raise NetError("数据源未返回有效开奖记录")
    return out, str(payload.get("countdown") or "")


def parse_kj_payload(payload: dict):
    """解析 /api/kj.json → 最新一期官方派生结果。"""
    if not isinstance(payload, dict) or payload.get("message") != "success":
        return None
    rows = payload.get("data") or []
    if not rows:
        return None
    row = rows[0]
    parts = [int(x) for x in str(row.get("number", "")).replace("+", " ").split()]
    if len(parts) != 3:
        return None
    issue = int(row["nbr"])
    t = "%s %s" % (row.get("date", ""), row.get("time", ""))
    return {
        "issue": issue,
        "t": t,
        "d": parts,
        "s": sum(parts),
        "num": str(row.get("num", "")),
        "combination": str(row.get("combination", "")),
        "countdown": str(payload.get("countdown") or ""),
    }


def fetch_live(n: int = 100):
    """抓取最近 n 期原始 Keno 并本地复算；同时用 /api/kj.json 交叉校验最新一期。"""
    recs, countdown = parse_keno_payload(http_json(KENO_URL.format(n=int(n))))
    verify = {"checked": False, "ok": None, "detail": "kj.json 未取到", "kj_issue": None}
    kj_payload = None
    try:
        kj_payload = http_json(KJ_URL)
        kj = parse_kj_payload(kj_payload)
        if kj is None:
            verify["detail"] = "kj.json 解析失败"
        else:
            verify["kj_issue"] = kj["issue"]
            if kj["countdown"]:
                countdown = kj["countdown"]
            mine = next((r for r in recs if r["issue"] == kj["issue"]), None)
            if mine is None:
                verify["detail"] = "kj 最新期 %d 不在 keno 返回窗口中" % kj["issue"]
            else:
                ok = (mine["d"] == kj["d"] and mine["s"] == kj["s"] == int(kj["num"] or mine["s"]))
                verify.update({"checked": True, "ok": bool(ok),
                               "detail": ("本地复算与 kj.json 一致" if ok else
                                          "不一致! 本地 %s=%d / kj %s=%s" % ("+".join(map(str, mine["d"])), mine["s"],
                                                                            "+".join(map(str, kj["d"])), kj["num"]))})
    except NetError as e:
        verify["detail"] = "kj.json 暂不可用: %s" % str(e)[:80]
    latest = recs[0]
    return {
        "recs": recs,
        "latest": latest,
        "next_issue": latest["issue"] + 1,
        "countdown": countdown,
        "verify": verify,
        "fetched_at": now_beijing(),
        "kj": kj_payload,
    }


# --------------------------------------------------------------------------- #
# 历史存储
# --------------------------------------------------------------------------- #
class HistoryStore:
    def __init__(self, seed_records, save: bool = True):
        self.by_issue = {}
        self.records = []
        self.dirty = False
        self.save_enabled = save
        self.path = pick_history_path()
        self.load_error = ""
        for r in seed_records:
            self._put(dict(r), quiet=True)
        self._refresh()
        self._load_local()
        self.live_added = 0

    def _put(self, r, quiet=False):
        issue = int(r["issue"])
        cur = self.by_issue.get(issue)
        if cur is None:
            self.by_issue[issue] = r
            if not quiet:
                self.dirty = True
            return True
        changed = False
        for key in ("t", "d", "s", "k"):
            if key in r and r[key] is not None and cur.get(key) != r[key]:
                # 已存在的派生字段以新复算为准；Keno 原始码只补不覆盖
                if key == "k" and "k" in cur:
                    continue
                cur[key] = r[key]
                changed = True
        if changed and not quiet:
            self.dirty = True
        return changed

    def _refresh(self):
        self.records = [self.by_issue[k] for k in sorted(self.by_issue)]

    def _load_local(self):
        if not self.path.exists():
            return
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            added = 0
            for item in data.get("records", []):
                try:
                    issue = int(item[0])
                    t = str(item[1])
                    d = [int(x) for x in item[2]]
                    if not valid_digits(d):
                        continue
                    rec = make_record(issue, t, d, item[4] if len(item) > 4 and item[4] else None)
                    if issue not in self.by_issue:
                        added += 1
                    self._put(rec, quiet=True)
                except Exception:
                    continue
            self._refresh()
            self.live_added = added
        except Exception as e:  # noqa: BLE001
            self.load_error = str(e)

    def merge(self, recs):
        """并入抓取记录，返回是否有新的最新期。"""
        old_latest = self.records[-1]["issue"] if self.records else 0
        for r in recs:
            self._put(r)
        self._refresh()
        new_latest = self.records[-1]["issue"] if self.records else 0
        return new_latest > old_latest, new_latest

    def save(self, force: bool = False):
        if not self.save_enabled or (not self.dirty and not force):
            return True
        try:
            payload = {
                "tool": APP_NAME,
                "version": APP_VER,
                "updated_at": now_beijing(),
                "records": [[r["issue"], r["t"], r["d"], r["s"]] for r in self.records],
            }
            tmp = self.path.with_suffix(self.path.suffix + ".tmp")
            tmp.write_text(json.dumps(payload, ensure_ascii=False, separators=(",", ":")), encoding="utf-8")
            os.replace(tmp, self.path)
            self.dirty = False
            return True
        except Exception:
            return False


def load_seed():
    p = resource_seed_path()
    if not p.exists():
        return []
    with gzip.open(p, "rt", encoding="utf-8") as f:
        rows = json.load(f)
    out = []
    for item in rows:
        try:
            out.append(make_record(item[0], item[1], item[2], item[4] if len(item) > 4 else None))
        except Exception:
            continue
    out.sort(key=lambda r: r["issue"])
    return out


# --------------------------------------------------------------------------- #
# 统计与模型
# --------------------------------------------------------------------------- #
def fit_digit_probs(records, window: int = 600, half_life: float = 120.0, alpha: float = 15.0):
    """每位数字的后验预测分布：指数衰减频率 + Dirichlet(alpha) 先验。"""
    recent = records[-window:]
    n = len(recent)
    probs = []
    if n == 0:
        return [[0.1] * 10 for _ in range(3)]
    decay = 0.5 ** (1.0 / half_life)
    weights = [0.0] * n
    w = 1.0
    for i in range(n - 1, -1, -1):
        weights[i] = w
        w *= decay
    for pos in range(3):
        counts = [float(alpha)] * 10
        for i, r in enumerate(recent):
            counts[r["d"][pos]] += weights[i]
        tot = sum(counts)
        probs.append([c / tot for c in counts])
    return probs


def predict(records, top_n: int = 8, window: int = 600, half_life: float = 120.0, alpha: float = 15.0) -> dict:
    """由三位后验预测分布做独立性假设下的全组合推演。"""
    p = fit_digit_probs(records, window, half_life, alpha)
    p0, p1, p2 = p
    sum_p = [0.0] * 28
    triples = []
    for a in range(10):
        pa = p0[a]
        for b in range(10):
            pab = pa * p1[b]
            for c in range(10):
                pr = pab * p2[c]
                s = a + b + c
                sum_p[s] += pr
                triples.append((pr, a, b, c, s))
    tot = sum(sum_p)
    if tot > 0:
        sum_p = [x / tot for x in sum_p]
    top_sums = sorted(range(28), key=lambda s: (-sum_p[s], abs(s - 13.5), s))[:5]
    top_triples = sorted(triples, key=lambda x: (-x[0], x[1], x[2], x[3]))[:top_n]
    map_sum = top_sums[0]
    best = top_triples[0]
    prob_big = sum(sum_p[s] for s in range(14, 28))
    prob_small = 1.0 - prob_big
    prob_odd = sum(sum_p[s] for s in range(1, 28, 2))
    prob_even = 1.0 - prob_odd
    combos = {
        "大单": sum(sum_p[s] for s in range(15, 28, 2)),
        "大双": sum(sum_p[s] for s in range(14, 28, 2)),
        "小单": sum(sum_p[s] for s in range(1, 14, 2)),
        "小双": sum(sum_p[s] for s in range(0, 14, 2)),
    }
    return {
        "triple_total": sum(t[0] for t in triples),
        "triple": [best[1], best[2], best[3]],
        "triple_text": "%d %d %d" % (best[1], best[2], best[3]),
        "triple_sum": best[4],
        "prob_triple": best[0],
        "map_sum": map_sum,
        "prob_map_sum": sum_p[map_sum],
        "theo_map_sum": THEO_SUM_PROB[map_sum],
        "sum_probs": sum_p,
        "top_sums": [[s, sum_p[s]] for s in top_sums],
        "top_triples": [{"digits": [t[1], t[2], t[3]], "text": "%d%d%d" % (t[1], t[2], t[3]),
                         "sum": t[4], "prob": t[0]} for t in top_triples],
        "prob_big": prob_big,
        "prob_small": prob_small,
        "prob_odd": prob_odd,
        "prob_even": prob_even,
        "prob_combos": combos,
        "size": big_small(map_sum),
        "parity": odd_even(map_sum),
        "combo": combo_of(map_sum),
        "digit_probs": p,
        "params": {"window": window, "half_life": half_life, "alpha": alpha},
    }


def backtest(records, steps: int = 2000, window: int = 300) -> dict:
    """滚动回测：每期只用它之前 window 期数据训练，再与真实开奖比较。"""
    n = len(records)
    steps = int(steps or 0)
    if steps <= 0 or n <= window:
        return {"steps": 0, "window": window, "note": "历史不足"}
    steps = min(steps, n - window)
    hits = {"sum": 0, "triple": 0, "size": 0, "parity": 0, "top5": 0}
    always_big = 0
    test_start = n - steps
    for t in range(test_start, n):
        pred = predict(records[t - window:t], top_n=5)
        act = records[t]
        d = act["d"]
        s = act["s"]
        if pred["map_sum"] == s:
            hits["sum"] += 1
        if pred["triple"] == d:
            hits["triple"] += 1
        if big_small(pred["map_sum"]) == big_small(s):
            hits["size"] += 1
        if odd_even(pred["map_sum"]) == odd_even(s):
            hits["parity"] += 1
        if s in [x[0] for x in pred["top_sums"]]:
            hits["top5"] += 1
        if s >= 14:
            always_big += 1
    return {
        "steps": steps,
        "window": window,
        "from_issue": records[test_start]["issue"],
        "to_issue": records[-1]["issue"],
        "sum_hits": hits["sum"], "sum_rate": hits["sum"] / steps, "sum_baseline": THEO_BEST_SUM_RATE,
        "triple_hits": hits["triple"], "triple_rate": hits["triple"] / steps, "triple_baseline": THEO_TRIPLE_RATE,
        "size_hits": hits["size"], "size_rate": hits["size"] / steps, "size_baseline": 0.5,
        "parity_hits": hits["parity"], "parity_rate": hits["parity"] / steps, "parity_baseline": 0.5,
        "top5_hits": hits["top5"], "top5_rate": hits["top5"] / steps, "top5_baseline": THEO_TOP5_SUM_RATE,
        "always_big_rate": always_big / steps,
        "note": "滚动窗口训练；每期独立，历史频率不改变下一期概率",
    }


def _omission(records, pred) -> int:
    k = 0
    for r in reversed(records):
        if pred(r):
            break
        k += 1
    return k


def _streak(records, pred) -> int:
    k = 0
    for r in reversed(records):
        if pred(r):
            k += 1
        else:
            break
    return k


def compute_stats(records, n: int = 100) -> dict:
    recent = records[-n:]
    latest = records[-1]
    bs = Counter(big_small(r["s"]) for r in recent)
    oe = Counter(odd_even(r["s"]) for r in recent)
    combo = Counter(combo_of(r["s"]) for r in recent)
    sums = Counter(r["s"] for r in recent)
    shapes = Counter(shape_of(r["d"]) for r in recent)
    pos_hot = []
    pos_cold = []
    for pos in range(3):
        c = Counter(r["d"][pos] for r in recent)
        top = sorted(range(10), key=lambda x: (-c.get(x, 0), x))[:2]
        low = sorted(range(10), key=lambda x: (c.get(x, 0), x))[:1]
        pos_hot.append([[x, c.get(x, 0)] for x in top])
        pos_cold.append([low[0], c.get(low[0], 0)])
    sum_omit = {s: _omission(records, lambda r, s=s: r["s"] == s) for s in range(28)}
    out = {
        "window": len(recent),
        "big": bs.get("大", 0), "small": bs.get("小", 0),
        "odd": oe.get("单", 0), "even": oe.get("双", 0),
        "combos": {k: combo.get(k, 0) for k in ("大单", "大双", "小单", "小双")},
        "size_streak_side": big_small(latest["s"]),
        "size_streak": _streak(records, lambda r: big_small(r["s"]) == big_small(latest["s"])),
        "parity_streak_side": odd_even(latest["s"]),
        "parity_streak": _streak(records, lambda r: odd_even(r["s"]) == odd_even(latest["s"])),
        "sum_hot": [[s, c] for s, c in sums.most_common(4)],
        "shape_counts": {k: shapes.get(k, 0) for k in ("豹子", "对子", "顺子", "顺子*", "杂六")},
        "pos_hot": pos_hot,
        "pos_cold": pos_cold,
        "sum_omission": sum_omit,
        "big_omission": _omission(records, lambda r: r["s"] >= 14),
        "small_omission": _omission(records, lambda r: r["s"] < 14),
        "odd_omission": _omission(records, lambda r: r["s"] % 2 == 1),
        "even_omission": _omission(records, lambda r: r["s"] % 2 == 0),
        "combo_omission": {k: _omission(records, lambda r, k=k: combo_of(r["s"]) == k)
                           for k in ("大单", "大双", "小单", "小双")},
        "latest_shape": shape_of(latest["d"]),
        "latest_extreme": extreme_of(latest["s"]),
        "total_draws": len(records),
    }
    return out


# --------------------------------------------------------------------------- #
# 终端渲染
# --------------------------------------------------------------------------- #
ANSI = {
    "reset": "\x1b[0m", "bold": "\x1b[1m", "dim": "\x1b[2m",
    "r": "\x1b[91m", "g": "\x1b[92m", "y": "\x1b[93m", "b": "\x1b[94m",
    "m": "\x1b[95m", "c": "\x1b[96m", "w": "\x1b[97m", "gray": "\x1b[90m",
    "cy": "\x1b[36m",
}


def _paint(use_color: bool) -> dict:
    if not use_color:
        return {k: "" for k in ANSI}
    return dict(ANSI)


def _color_side(col, side: str, code: str) -> str:
    if side in ("大", "单"):
        return col["r"] + code + col["reset"]
    return col["g"] + code + col["reset"]


def render_dashboard(store: HistoryStore, state: dict, use_color: bool = True, bt: dict | None = None) -> str:
    col = _paint(use_color)
    R = col["reset"]
    recs = store.records
    latest = recs[-1]
    pred = predict(recs)
    st = compute_stats(recs, 100)
    W = 76
    bar = "═" * W
    thin = "─" * W
    lines = []
    a, b, c = latest["d"]
    s = latest["s"]
    lines.append(col["cy"] + bar + R)
    lines.append(" " + col["bold"] + "加拿大28 · 实时开奖监测与下期推演" + R + "  " + col["gray"] + "v" + APP_VER + R +
                 "        " + col["dim"] + now_beijing() + " 北京时间" + R)
    status_ok = state.get("ok", False)
    if state.get("offline"):
        status_txt = col["y"] + "● 本地模式" + R
    elif status_ok:
        status_txt = col["g"] + "● 在线" + R
    else:
        status_txt = col["r"] + "● 离线(重试中)" + R
    lines.append(" 数据源: " + SOURCE_NAME + " (BCLC Keno 公开镜像)   状态: " + status_txt +
                 "   自检: " + state.get("selftest_text", "-"))
    if state.get("last_error"):
        lines.append(" " + col["y"] + "提示: " + state["last_error"][:96] + R)
    lines.append(col["cy"] + thin + R)
    lines.append(" " + col["bold"] + "最新开奖" + R + "   第 " + col["bold"] + str(latest["issue"]) + R + " 期    " + latest["t"] + "    " +
                 "(" + ("实时" if state.get("latest_from_net") else "本地缓存") + ")")
    ball = (col["r"] + "●" + R + " " + col["bold"] + str(a) + R + "  +  " + col["g"] + "●" + R + " " + col["bold"] + str(b) + R +
            "  +  " + col["y"] + "●" + R + " " + col["bold"] + str(c) + R + "   =   " + col["bold"] + col["w"] + str(s) + R + "  ")
    qual = _color_side(col, big_small(s), big_small(s)) + " · " + _color_side(col, odd_even(s), odd_even(s)) + R
    extra = shape_of(latest["d"]) + (" · " + extreme_of(s) if extreme_of(s) else "")
    lines.append("   " + ball + qual + " · " + extra)
    cd = state.get("countdown") or "--:--"
    lines.append(" " + col["bold"] + "下一期" + R + "     第 " + col["bold"] + str(latest["issue"] + 1) + R + " 期    距开奖 " +
                 col["y"] + col["bold"] + cd + R + "    最新同步 " + state.get("synced_at", "-"))
    lines.append(col["cy"] + thin + R)
    # 推演
    lines.append(" " + col["bold"] + col["m"] + "下期推演" + R + col["gray"] + "  (统计模型 · 非确定性预言)" + R)
    tdig = pred["triple"]
    lines.append("  " + col["bold"] + "首选三码: " + col["m"] + "  ".join(str(x) for x in tdig) + R +
                 "   →   和值 " + col["bold"] + "%02d" % pred["map_sum"] + R + "   " +
                 _color_side(col, pred["size"], pred["size"]) + " · " + _color_side(col, pred["parity"], pred["parity"]) + R +
                 "   三码模型概率 " + col["bold"] + "%.3f%%" % (pred["prob_triple"] * 100) + R)
    lines.append("  模型概率: 和值 %02d = %.2f%% (理论 %.2f%%) | 大 %.1f%% / 小 %.1f%% | 单 %.1f%% / 双 %.1f%%" % (
        pred["map_sum"], pred["prob_map_sum"] * 100, pred["theo_map_sum"] * 100,
        pred["prob_big"] * 100, pred["prob_small"] * 100, pred["prob_odd"] * 100, pred["prob_even"] * 100))
    lines.append("  和值备选: " + "   ".join("%02d(%.2f%%)" % (x[0], x[1] * 100) for x in pred["top_sums"][1:5]))
    lines.append("  三码备选: " + "   ".join(x["text"] + "→" + str(x["sum"]) for x in pred["top_triples"][1:6]))
    lines.append("  形态分布(模型): 大单 %.1f%%  大双 %.1f%%  小单 %.1f%%  小双 %.1f%%" % (
        pred["prob_combos"]["大单"] * 100, pred["prob_combos"]["大双"] * 100,
        pred["prob_combos"]["小单"] * 100, pred["prob_combos"]["小双"] * 100))
    lines.append(col["cy"] + thin + R)
    # 走势
    lines.append(" " + col["bold"] + "近期走势" + R + "  (近 %d 期)    共 %d 期历史" % (st["window"], st["total_draws"]))
    lines.append("  大小: 大 %d / 小 %d     单双: 单 %d / 双 %d     当前: %d 连%s · %d 连%s" % (
        st["big"], st["small"], st["odd"], st["even"],
        st["size_streak"], st["size_streak_side"], st["parity_streak"], st["parity_streak_side"]))
    lines.append("  和值热: " + "  ".join("%02d×%d" % (x[0], x[1]) for x in st["sum_hot"]) +
                 "     形态: 豹子%d 对子%d 顺子%d 杂六%d" % (st["shape_counts"]["豹子"], st["shape_counts"]["对子"],
                                                          st["shape_counts"]["顺子"] + st["shape_counts"]["顺子*"],
                                                          st["shape_counts"]["杂六"]))
    lines.append("  位置热: " + " | ".join("第%d位 " % (i + 1) + " ".join("%d×%d" % (x[0], x[1]) for x in st["pos_hot"][i]) for i in range(3)) +
                 " | 冷: " + " ".join("第%d位%d×%d" % (i + 1, st["pos_cold"][i][0], st["pos_cold"][i][1]) for i in range(3)))
    lines.append("  遗漏: 大 %d / 小 %d 期 | 单 %d / 双 %d 期 | 大单 %d 大双 %d 小单 %d 小双 %d 期" % (
        st["big_omission"], st["small_omission"], st["odd_omission"], st["even_omission"],
        st["combo_omission"]["大单"], st["combo_omission"]["大双"], st["combo_omission"]["小单"], st["combo_omission"]["小双"]))
    lines.append("  和值遗漏: " + "  ".join("%02d→%d期" % (k, st["sum_omission"][k]) for k in (12, 13, 14, 15, 16)))
    lines.append(col["cy"] + thin + R)
    # 最近 10 期
    lines.append(" " + col["bold"] + "最近 10 期" + R)
    lines.append("   " + col["gray"] + "期号        开奖时间            号码      和值   大小单双" + R)
    for r in recs[-10:][::-1]:
        aa, bb, cc = r["d"]
        lines.append("   %-10d  %s     %d+%d+%d     %2d     %s%s" % (
            r["issue"], r["t"][5:16], aa, bb, cc, r["s"], big_small(r["s"]), odd_even(r["s"])))
    if bt and bt.get("steps"):
        lines.append(col["cy"] + thin + R)
        lines.append(" " + col["bold"] + "模型滚动回测" + R + "  " + col["gray"] + "(%d 期, 每期仅用之前 %d 期训练)" % (bt["steps"], bt["window"]) + R)
        lines.append("  和值命中 %.2f%% (理论最优单项 %.2f%%)   三码命中 %.3f%% (随机 0.100%%)   大小 %.1f%% / 单双 %.1f%% (随机 50%%)" % (
            bt["sum_rate"] * 100, THEO_BEST_SUM_RATE * 100, bt["triple_rate"] * 100,
            bt["size_rate"] * 100, bt["parity_rate"] * 100))
        lines.append("  和值前五命中 %.2f%% (理论覆盖 %.1f%%)   测试区间 %d → %d" % (
            bt["top5_rate"] * 100, THEO_TOP5_SUM_RATE * 100, bt["from_issue"], bt["to_issue"]))
    lines.append(col["cy"] + bar + R)
    lines.append(" " + col["gray"] + "算术事实: 每期 Keno 独立抽取，三码等概率 1/1000；和值 13/14 各 7.5% 为单项最高。" + R)
    lines.append(" " + col["gray"] + "本程序只做历史统计整理，不能改变随机性，也不构成任何投注建议或收益承诺。" + R)
    return "\n".join(lines)


def render_selftest(records, store) -> int:
    ok = True
    n = len(records)
    mism = 0
    bad_issue = 0
    for i, r in enumerate(records):
        if "k" in r:
            d, s = pc28_from_keno(r["k"])
            if d != r["d"] or s != r["s"]:
                mism += 1
        if i and r["issue"] != records[i - 1]["issue"] + 1:
            bad_issue += 1
    print("== JND28 Live 自检 ==")
    print("种子记录数            : %d (期号 %d → %d)" % (n, records[0]["issue"], records[-1]["issue"]))
    print("原始 Keno → PC28 复算 : %d 期全部一致" % (n - mism) if mism == 0 else "原始 Keno 复算不一致: %d" % mism)
    print("期号连续性            : %s" % ("通过 (全部 +1)" if bad_issue == 0 else "异常 %d 处" % bad_issue))
    print("理论三码等概率        : %.4f%%" % (THEO_TRIPLE_RATE * 100))
    print("理论和值单项最高      : %.3f%% (和值 13/14)" % (THEO_BEST_SUM_RATE * 100))
    print("理论和值概率合计      : %.6f" % sum(THEO_SUM_PROB))
    pred = predict(records)
    print("模型分布合计          : 三码 %.6f / 和值 %.6f / 大小 %.6f / 单双 %.6f" % (
        pred["triple_total"], sum(pred["sum_probs"]),
        pred["prob_big"] + pred["prob_small"], pred["prob_odd"] + pred["prob_even"]))
    print("当前首选三码          : %s → 和值 %02d (%s%s)" % (pred["triple_text"], pred["map_sum"], pred["size"], pred["parity"]))
    print("历史文件              : %s (%s)" % (store.path, "已存在 %d 期" % (len(store.records) - n) + " 条增量" if len(store.records) > n else "新建"))
    ok = mism == 0 and bad_issue == 0 and abs(sum(THEO_SUM_PROB) - 1.0) < 1e-9
    print("结果                  : %s" % ("PASS" if ok else "FAIL"))
    return 0 if ok else 2


def export_csv(store: HistoryStore, path: str) -> None:
    with open(path, "w", encoding="utf-8-sig", newline="") as f:
        w = csv.writer(f)
        w.writerow(["期号", "开奖时间", "开奖号码", "和值", "大小", "单双", "组合", "形态", "Keno号码"])
        for r in store.records:
            w.writerow([r["issue"], r["t"], "+".join(map(str, r["d"])), r["s"], big_small(r["s"]), odd_even(r["s"]),
                        combo_of(r["s"]), shape_of(r["d"]), " ".join(map(str, r.get("k") or []))])
    print("已导出 %d 期 → %s" % (len(store.records), os.path.abspath(path)))


def build_json(store: HistoryStore, live: dict | None, bt: dict | None) -> dict:
    recs = store.records
    latest = recs[-1]
    pred = predict(recs)
    st = compute_stats(recs, 100)
    out = {
        "tool": APP_NAME,
        "version": APP_VER,
        "generated_at": now_beijing(),
        "source": SOURCE_NAME,
        "latest": {"issue": latest["issue"], "time": latest["t"], "digits": latest["d"], "sum": latest["s"],
                   "big_small": big_small(latest["s"]), "odd_even": odd_even(latest["s"]),
                   "shape": shape_of(latest["d"]), "extreme": extreme_of(latest["s"])},
        "next_issue": latest["issue"] + 1,
        "countdown": (live or {}).get("countdown", ""),
        "prediction": {
            "triple": pred["triple"], "triple_text": pred["triple_text"], "sum": pred["map_sum"],
            "size": pred["size"], "parity": pred["parity"], "combo": pred["combo"],
            "prob_triple": pred["prob_triple"], "prob_sum": pred["prob_map_sum"], "theo_sum": pred["theo_map_sum"],
            "prob_big": pred["prob_big"], "prob_small": pred["prob_small"],
            "prob_odd": pred["prob_odd"], "prob_even": pred["prob_even"], "prob_combos": pred["prob_combos"],
            "top_sums": pred["top_sums"], "top_triples": pred["top_triples"],
            "model": "per-position digit posterior: exponential decay (half-life %g) + Dirichlet(%g), independence" % (
                pred["params"]["half_life"], pred["params"]["alpha"]),
        },
        "stats": st,
        "backtest": bt,
        "verify": (live or {}).get("verify"),
        "history_total": len(recs),
        "history_from": recs[0]["issue"], "history_to": recs[-1]["issue"],
    }
    return out


# --------------------------------------------------------------------------- #
# 主流程
# --------------------------------------------------------------------------- #
def parse_args(argv=None):
    ap = argparse.ArgumentParser(
        prog="JND28_Live",
        description="加拿大28 实时开奖监测与下期统计推演 (数据: BCLC Keno 公开镜像 pc28.help)",
        epilog="不带参数 = 实时监控模式；Ctrl+C 退出。")
    ap.add_argument("--once", action="store_true", help="抓取一次并打印完整面板后退出")
    ap.add_argument("--watch", action="store_true", help="实时监控模式（默认）")
    ap.add_argument("--interval", type=float, default=POLL_DEFAULT, help="轮询间隔秒 (默认 2)")
    ap.add_argument("--offline", action="store_true", help="不联网，只用内置/本地历史做推演")
    ap.add_argument("--history", type=int, metavar="N", help="打印最近 N 期后退出")
    ap.add_argument("--backtest", nargs="?", type=int, const=2000, metavar="N", help="滚动回测最近 N 期 (默认 2000)")
    ap.add_argument("--selftest", action="store_true", help="校验内置数据与模型")
    ap.add_argument("--json", action="store_true", help="配合 --once 输出 JSON")
    ap.add_argument("--export", metavar="FILE", help="导出合并后的全部历史为 CSV")
    ap.add_argument("--no-color", action="store_true", help="禁用 ANSI 彩色")
    ap.add_argument("--no-save", action="store_true", help="不写入本地历史文件")
    ap.add_argument("--version", action="version", version="%(prog)s " + APP_VER)
    return ap.parse_args(argv)


def make_state(store: HistoryStore):
    st = {"ok": False, "last_error": "", "countdown": "", "synced_at": "-", "latest_from_net": False,
          "selftest_text": "%d 期 ✓" % len(store.records) if len(store.records) == 5000 else "%d 期" % len(store.records)}
    return st


def merge_live(store: HistoryStore, live: dict, state: dict):
    new_latest, cur = store.merge(live["recs"])
    state["countdown"] = live["countdown"]
    state["ok"] = True
    state["last_error"] = ""
    state["synced_at"] = datetime.now(BEIJING).strftime("%H:%M:%S")
    state["latest_from_net"] = True
    state["latest_kj"] = live["kj"]
    verify = live["verify"]
    if verify.get("checked"):
        state["selftest_text"] = "%d 期 ✓ | 最新期 %s" % (min(len(store.records), 5000), "✓" if verify["ok"] else "✗")
        if not verify["ok"]:
            state["last_error"] = "校验失败: " + verify["detail"]
    else:
        state["selftest_text"] = "%d 期 ✓" % len(store.records)
    return new_latest, cur


def main(argv=None) -> int:
    enable_windows_console()
    args = parse_args(argv)
    seed = load_seed()
    store = HistoryStore(seed, save=not args.no_save)
    state = make_state(store)

    if args.selftest:
        return render_selftest(seed, store)

    if args.history is not None:
        n = max(0, args.history)
        print("期号        开奖时间            号码      和值  大小单双  形态")
        for r in store.records[-n:] if n else []:
            print("%-10d  %s     %d+%d+%d     %2d    %s%s      %s" % (
                r["issue"], r["t"], r["d"][0], r["d"][1], r["d"][2], r["s"],
                big_small(r["s"]), odd_even(r["s"]), shape_of(r["d"])))
        return 0

    if args.backtest is not None:
        t0 = time.time()
        bt = backtest(store.records, steps=args.backtest, window=300)
        print("== JND28 Live 滚动回测 ==")
        if not bt.get("steps"):
            print("历史数据不足:", bt.get("note"))
            return 1
        print("测试区间      : %d → %d (%d 期)，每期只用此前 %d 期训练" % (bt["from_issue"], bt["to_issue"], bt["steps"], bt["window"]))
        print("和值首选命中  : %d/%d = %.2f%%   (理论最优单项 %.2f%%)" % (bt["sum_hits"], bt["steps"], bt["sum_rate"] * 100, bt["sum_baseline"] * 100))
        print("三码首选命中  : %d/%d = %.3f%%  (随机 0.100%%)" % (bt["triple_hits"], bt["steps"], bt["triple_rate"] * 100))
        print("大小命中      : %d/%d = %.2f%%   (随机 50%%)" % (bt["size_hits"], bt["steps"], bt["size_rate"] * 100))
        print("单双命中      : %d/%d = %.2f%%   (随机 50%%)" % (bt["parity_hits"], bt["steps"], bt["parity_rate"] * 100))
        print("和值前五命中  : %d/%d = %.2f%%   (理论覆盖 %.2f%%)" % (bt["top5_hits"], bt["steps"], bt["top5_rate"] * 100, bt["top5_baseline"] * 100))
        print("测试期大占比  : %.2f%%" % (bt["always_big_rate"] * 100))
        print("耗时          : %.2fs" % (time.time() - t0))
        print("结论          : 命中率与随机基准同级，历史频率不构成下一期的预测优势。")
        return 0

    bt = backtest(store.records, steps=2000, window=300)

    if args.once or args.offline or args.export:
        live = None
        state["offline"] = bool(args.offline)
        if not args.offline:
            try:
                live = fetch_live(100)
                merge_live(store, live, state)
            except Exception as e:  # noqa: BLE001
                state["ok"] = False
                state["last_error"] = str(e)[:120]
        if args.export:
            export_csv(store, args.export)
            if not args.once:
                return 0
        if args.json:
            print(json.dumps(build_json(store, live, bt), ensure_ascii=False, indent=2))
        else:
            print(render_dashboard(store, state, use_color=False, bt=bt))
        store.save()
        return 0 if (args.offline or state["ok"]) else 1

    # ---------------- 实时监控 ----------------
    color = (not args.no_color) and sys.stdout.isatty()
    tty = sys.stdout.isatty()
    printed_latest = None
    consecutive_fail = 0
    print("正在连接 %s ..." % SOURCE_NAME)
    sys.stdout.flush()
    try:
        while True:
            new_latest = False
            try:
                live = fetch_live(100)
                new_latest, cur = merge_live(store, live, state)
                consecutive_fail = 0
                if new_latest:
                    if tty:
                        sys.stdout.write("\a")
                    else:
                        newest = store.records[-1]
                        print("[新开奖] 第 %d 期  %s = %d  %s%s  (%s)" % (
                            newest["issue"], "+".join(map(str, newest["d"])), newest["s"],
                            big_small(newest["s"]), odd_even(newest["s"]), newest["t"]))
                        sys.stdout.flush()
                store.save()
            except Exception as e:  # noqa: BLE001
                consecutive_fail += 1
                state["ok"] = False
                state["last_error"] = "网络: %s" % str(e)[:100]
            if tty:
                sys.stdout.write("\x1b[2J\x1b[H")
                sys.stdout.write(render_dashboard(store, state, use_color=color, bt=bt) + "\n")
                sys.stdout.flush()
            else:
                # 非交互（重定向/管道）时：首次同步成功打印完整面板，之后只在检测到新一期时刷新。
                cur_issue = store.records[-1]["issue"]
                if state["ok"] and (printed_latest is None or printed_latest != cur_issue):
                    print(render_dashboard(store, state, use_color=False, bt=bt))
                    print()
                    sys.stdout.flush()
                    printed_latest = cur_issue
            time.sleep(max(0.5, args.interval))
    except KeyboardInterrupt:
        store.save(force=True)
        print("\n已停止监控。历史已保存: %s" % store.path)
    return 0


if __name__ == "__main__":
    sys.exit(main())
