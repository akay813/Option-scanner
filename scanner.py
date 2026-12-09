"""scanner.py - pulls Dhan option chains and builds option-selling strategies."""
import math
import time
from datetime import datetime
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import requests
from scipy.stats import norm

IST = ZoneInfo("Asia/Kolkata")
BASE = "https://api.dhan.co/v2"
MASTER_URL = "https://images.dhan.co/api-data/api-scrip-master.csv"

# ---------------- settings you can change ----------------
INDICES = {                      # name: (security id, segment)  - verify ids in Dhan master file
    "NIFTY": (13, "IDX_I"),
    "BANKNIFTY": (25, "IDX_I"),
    "FINNIFTY": (27, "IDX_I"),
    "MIDCPNIFTY": (442, "IDX_I"),
}
NUM_EXPIRIES = 2          # nearest expiries to scan per underlying
STOCK_LIMIT = 60          # how many F&O stocks to rotate through (None = all)
STOCK_BATCH = 8           # stocks scanned between each index refresh
DELTA_MIN, DELTA_MAX = 0.03, 0.30   # short strike delta range
MAX_WING = 3              # spread width in strike steps
MIN_STORE_POP = 0.85      # don't store anything below this POP
TOP_PER_STRATEGY = 40     # rows kept per strategy per chain
MARGIN_PCT = {"Index": 0.08, "Stock": 0.15}   # ROUGH margin for naked sells (verify with Dhan)
CALL_GAP = 4.0            # seconds between API calls (Dhan limit: 1 per 3s)
# ----------------------------------------------------------


class Store:
    def __init__(self):
        self.rows = {}        # (underlying, expiry) -> list of dict rows
        self.errors = {}
        self.status = "starting"
        self.last_ok = None
        self.n_universe = 0


# ---------- probability helpers ----------
def p_below(S, K, iv, T):
    """P(price at expiry < K), lognormal, zero drift."""
    if K <= 0:
        return 0.0
    if T <= 0 or iv <= 0:
        return float(S < K)
    d2 = (math.log(S / K) - 0.5 * iv * iv * T) / (iv * math.sqrt(T))
    return float(norm.cdf(-d2))


# ---------- instrument list ----------
def build_universe():
    m = pd.read_csv(MASTER_URL, low_memory=False)
    nse = m[m.SEM_EXM_EXCH_ID == "NSE"]
    fo = nse[nse.SEM_INSTRUMENT_NAME.isin(["OPTSTK", "OPTIDX"])].copy()
    fo["under"] = fo.SEM_TRADING_SYMBOL.str.split("-").str[0]
    lots = fo.groupby("under").SEM_LOT_UNITS.first().to_dict()

    eq = nse[(nse.SEM_SEGMENT == "E") & (nse.SEM_INSTRUMENT_NAME == "EQUITY")]
    if "SEM_SERIES" in eq.columns:
        eq = eq[eq.SEM_SERIES == "EQ"]
    eq_id = dict(zip(eq.SEM_TRADING_SYMBOL, eq.SEM_SMST_SECURITY_ID))

    universe = []
    for name, (sid, seg) in INDICES.items():
        if name in lots:
            universe.append(dict(name=name, sid=sid, seg=seg, lot=int(lots[name]), kind="Index"))
    for s in sorted(fo[fo.SEM_INSTRUMENT_NAME == "OPTSTK"].under.unique()):
        if s in eq_id:
            universe.append(dict(name=s, sid=int(eq_id[s]), seg="NSE_EQ",
                                 lot=int(lots[s]), kind="Stock"))
    return universe


# ---------- chain parsing ----------
def chain_to_df(data):
    rows = []
    for k, v in data["oc"].items():
        K = float(k)
        for side, typ in (("ce", "CE"), ("pe", "PE")):
            leg = v.get(side)
            if not leg:
                continue
            rows.append(dict(
                K=K, typ=typ,
                bid=leg.get("top_bid_price") or 0,
                ask=leg.get("top_ask_price") or 0,
                iv=(leg.get("implied_volatility") or 0) / 100.0,
                oi=leg.get("oi") or 0,
                vol=leg.get("volume") or 0,
                delta=(leg.get("greeks") or {}).get("delta") or 0,
            ))
    return pd.DataFrame(rows)


# ---------- strategy maths ----------
def leg(typ, K, side, r):
    price = r.bid if side < 0 else r.ask
    sp = (r.ask - r.bid) / r.ask if (r.ask > 0 and r.bid > 0) else 1.0
    return dict(typ=typ, K=K, side=side, price=float(price), iv=float(r.iv),
                oi=int(r.oi), sp=float(sp))


def pnl(legs, x):
    t = 0.0
    for l in legs:
        intr = max(x - l["K"], 0) if l["typ"] == "CE" else max(l["K"] - x, 0)
        t += l["side"] * (intr - l["price"])
    return t


def make_row(u, expiry, S, T, strat, legs, pop_fn, defined):
    lot = u["lot"]
    credit = -sum(l["side"] * l["price"] for l in legs)
    if credit <= 0:
        return None
    pop = pop_fn(credit)
    if pop < MIN_STORE_POP:
        return None
    stress = max(0.0, -min(pnl(legs, S * 0.95), pnl(legs, S * 1.05))) * lot
    if defined:
        pts = [0, S * 3] + [l["K"] for l in legs]
        max_loss = max(0.0, -min(pnl(legs, x) for x in pts)) * lot
        margin = max_loss
    else:
        max_loss = np.nan
        margin = MARGIN_PCT[u["kind"]] * S * lot * (1.1 if strat == "Short Strangle" else 1.0)
    if margin <= 0:
        return None
    profit = credit * lot
    return dict(
        underlying=u["name"], kind=u["kind"], expiry=expiry, strategy=strat,
        legs=" | ".join(f'{"Sell" if l["side"] < 0 else "Buy"} {l["K"]:g}{l["typ"]}' for l in legs),
        spot=round(S, 2), pop_pct=round(pop * 100, 1),
        profit_rs=round(profit), margin_est=round(margin),
        ret_pct=round(profit / margin * 100, 2),
        max_loss=(round(max_loss) if defined else np.nan),
        stress_5pct_loss=round(stress),
        min_oi=min(l["oi"] for l in legs),
        max_spread_pct=round(max(l["sp"] for l in legs) * 100, 1),
        updated=datetime.now(IST).strftime("%H:%M:%S"),
    )


def build_strategies(u, S, df, T, expiry):
    P = {r.K: r for r in df[df.typ == "PE"].itertuples()}
    C = {r.K: r for r in df[df.typ == "CE"].itertuples()}
    pk = sorted(k for k in P if k < S)
    ck = sorted(k for k in C if k > S)

    def ok(r):
        return r.bid > 0 and r.iv > 0 and DELTA_MIN <= abs(r.delta) <= DELTA_MAX

    sp = [k for k in pk if ok(P[k])]
    sc = [k for k in ck if ok(C[k])]
    rows, put_spreads, call_spreads = [], [], []

    # naked + vertical spreads
    for k in sp:
        r = P[k]
        short = leg("PE", k, -1, r)
        rows.append(make_row(u, expiry, S, T, "Short Put", [short],
                             lambda c, k=k, r=r: 1 - p_below(S, k - c, r.iv, T), False))
        i = pk.index(k)
        for w in range(1, MAX_WING + 1):
            if i - w < 0:
                break
            kl = pk[i - w]
            rl = P[kl]
            if rl.ask <= 0:
                continue
            legs = [short, leg("PE", kl, +1, rl)]
            rows.append(make_row(u, expiry, S, T, "Bull Put Spread", legs,
                                 lambda c, k=k, r=r: 1 - p_below(S, k - c, r.iv, T), True))
            put_spreads.append((legs, k, r.iv))
    for k in sc:
        r = C[k]
        short = leg("CE", k, -1, r)
        rows.append(make_row(u, expiry, S, T, "Short Call", [short],
                             lambda c, k=k, r=r: p_below(S, k + c, r.iv, T), False))
        i = ck.index(k)
        for w in range(1, MAX_WING + 1):
            if i + w >= len(ck):
                break
            kl = ck[i + w]
            rl = C[kl]
            if rl.ask <= 0:
                continue
            legs = [short, leg("CE", kl, +1, rl)]
            rows.append(make_row(u, expiry, S, T, "Bear Call Spread", legs,
                                 lambda c, k=k, r=r: p_below(S, k + c, r.iv, T), True))
            call_spreads.append((legs, k, r.iv))

    # short strangles
    for kp in sp:
        for kc in sc:
            rp, rc = P[kp], C[kc]
            legs = [leg("PE", kp, -1, rp), leg("CE", kc, -1, rc)]
            rows.append(make_row(
                u, expiry, S, T, "Short Strangle", legs,
                lambda c, kp=kp, kc=kc, rp=rp, rc=rc:
                    p_below(S, kc + c, rc.iv, T) - p_below(S, kp - c, rp.iv, T), False))

    # iron condors
    for pl, kp, ivp in put_spreads:
        for cl, kc, ivc in call_spreads:
            rows.append(make_row(
                u, expiry, S, T, "Iron Condor", pl + cl,
                lambda c, kp=kp, kc=kc, ivp=ivp, ivc=ivc:
                    p_below(S, kc + c, ivc, T) - p_below(S, kp - c, ivp, T), True))

    return [r for r in rows if r]


def trim(rows):
    if not rows:
        return rows
    df = pd.DataFrame(rows)
    df["_hi"] = df.pop_pct >= 90
    keep = (df.sort_values("ret_pct", ascending=False)
              .groupby(["strategy", "_hi"]).head(TOP_PER_STRATEGY)
              .drop(columns="_hi"))
    return keep.to_dict("records")


# ---------- background loop ----------
def run_scanner(client_id, token, store):
    last = [0.0]

    def post(path, body):
        for _ in range(4):
            wait = CALL_GAP - (time.time() - last[0])
            if wait > 0:
                time.sleep(wait)
            last[0] = time.time()
            r = requests.post(
                BASE + path, json=body, timeout=25,
                headers={"access-token": token, "client-id": client_id,
                         "Content-Type": "application/json"})
            if r.status_code == 429:      # rate limited: pause and retry
                time.sleep(8)
                continue
            r.raise_for_status()
            return r.json()
        r.raise_for_status()

    try:
        universe = build_universe()
    except Exception as e:
        store.status = f"Could not load instrument list: {e}"
        return
    store.n_universe = len(universe)
    idx = [u for u in universe if u["kind"] == "Index"]
    stocks = [u for u in universe if u["kind"] == "Stock"]
    if STOCK_LIMIT:
        stocks = stocks[:STOCK_LIMIT]
    exp_cache, ptr = {}, 0

    def scan_one(u):
        cached = exp_cache.get(u["name"])
        if not cached or time.time() - cached[0] > 3600:
            res = post("/optionchain/expirylist",
                       {"UnderlyingScrip": u["sid"], "UnderlyingSeg": u["seg"]})
            exp_cache[u["name"]] = cached = (time.time(), res["data"])
        today = datetime.now(IST).date().isoformat()
        exps = [e for e in sorted(cached[1]) if e >= today][:NUM_EXPIRIES]
        for exp in exps:
            res = post("/optionchain", {"UnderlyingScrip": u["sid"],
                                        "UnderlyingSeg": u["seg"], "Expiry": exp})
            d = res["data"]
            S = float(d["last_price"])
            df = chain_to_df(d)
            end = datetime.strptime(exp, "%Y-%m-%d").replace(hour=15, minute=30, tzinfo=IST)
            T = max((end - datetime.now(IST)).total_seconds(), 60) / (365 * 24 * 3600)
            store.rows[(u["name"], exp)] = trim(build_strategies(u, S, df, T, exp))
        store.errors.pop(u["name"], None)

    while True:
        batch = idx + stocks[ptr:ptr + STOCK_BATCH]
        ptr = ptr + STOCK_BATCH
        if ptr >= len(stocks):
            ptr = 0
        for u in batch:
            store.status = f"scanning {u['name']}"
            try:
                scan_one(u)
                store.last_ok = datetime.now(IST)
            except Exception as e:
                store.errors[u["name"]] = str(e)[:200]
        if not batch:
            time.sleep(10)
