"""scanner.py - pulls Dhan option chains and builds option-selling strategies."""
import math
import os
import re
import threading
import time
from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import requests
from scipy.stats import norm

IST = ZoneInfo("Asia/Kolkata")
BASE = "https://api.dhan.co/v2"
MASTER_URL = "https://images.dhan.co/api-data/api-scrip-master.csv"

# ---------------- settings you can change ----------------
INDICES = {                      # name: (security id, segment)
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
# Hedged spreads/condors still carry exchange exposure margin, so margin is NOT just max loss.
# One Dhan data point (AXISBANK bear call spread) was about 4% of contract value. Index figure is a guess.
MARGIN_FLOOR_PCT = {"Index": 0.03, "Stock": 0.04}
CALL_GAP = 4.0            # seconds between API calls (Dhan limit: 1 per 3s)
RV_DAYS = 30              # realized-volatility window (trading days)
STOP_MULT = 2.0           # stop-loss: exit if cost to close reaches this multiple of the credit received
PROFIT_TARGET = 0.5       # profit target: exit when this fraction of the credit has been earned
MARGIN_PRODUCT = "MARGIN"  # product used for real-margin checks (MARGIN = overnight/NRML, INTRADAY = lower)
MARGIN_TTL = 3600         # seconds before a fetched margin is refreshed
MARGIN_RETRY = 600        # seconds before a failed lookup is retried
MARGIN_BATCH = 200        # rows per round (the queue is rebuilt after each round)
MARGIN_WORKERS = 5        # parallel margin lookups
MARGIN_GAP = 0.2          # seconds between margin requests (about 5 per second; Dhan allows more)
HIST_DAYS = 740           # calendar days of price history to fetch (~2 years)
SHOCK_MIN_PCT = 6.0       # post-shock scanner: smallest move (%) that makes a stock a candidate
MAX_CANDS = 25            # max shocked stocks tracked at once
EVENTS_FILE = "events.csv"   # optional: symbol,date,event  (date as YYYY-MM-DD)
# ----------------------------------------------------------

# standard-normal grid used to simulate expiry prices
_Z = np.linspace(-5, 5, 401)
_W = norm.pdf(_Z)
_W = _W / _W.sum()


OPT_ID_ERROR = ""   # set if the contract-id table could not be built
OPT_REV = {}   # security id -> (underlying, expiry, strike, 'CE'/'PE')
UNIVERSE = {}  # underlying name -> universe entry
POS_STATE = {"bundles": [], "updated": None, "error": "", "n_positions": 0}
POS_REFRESH = 60   # seconds between position refreshes
OPT_IDS = {}   # (underlying, expiry 'YYYY-MM-DD', strike, 'CE'/'PE') -> Dhan security id


class Store:
    def __init__(self):
        self.rows = {}        # (underlying, expiry) -> list of dict rows
        self.errors = {}
        self.status = "starting"
        self.last_ok = None
        self.n_universe = 0
        self.candidates = []   # shocked stocks (post-shock scanner)
        self.hist_done = 0
        self.hist_total = 0
        self.api = None        # shared Api client (set by engine)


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
    fo["under"] = fo.SEM_TRADING_SYMBOL.str.split("-").apply(
        lambda p: "-".join(p[:-3]) if len(p) >= 4 else p[0])
    lots = fo.groupby("under").SEM_LOT_UNITS.first().to_dict()

    global OPT_ID_ERROR
    try:
        sub = fo[["under", "SEM_TRADING_SYMBOL", "SEM_EXPIRY_DATE", "SEM_SMST_SECURITY_ID"]].copy()
        sub["exp"] = pd.to_datetime(sub.SEM_EXPIRY_DATE, errors="coerce").dt.strftime("%Y-%m-%d")
        parts = sub.SEM_TRADING_SYMBOL.str.split("-")
        sub["typ"] = parts.str[-1].str.strip()
        sub["strike"] = pd.to_numeric(parts.str[-2], errors="coerce")
        for under, exp, k, t, sid in zip(sub.under, sub.exp, sub.strike, sub.typ,
                                         sub.SEM_SMST_SECURITY_ID):
            if isinstance(exp, str) and k == k and t in ("CE", "PE"):
                OPT_IDS[(under, exp, round(float(k), 2), t)] = str(int(sid))
                OPT_REV[str(int(sid))] = (under, exp, round(float(k), 2), t)
        OPT_ID_ERROR = "" if OPT_IDS else "no option contracts matched in instrument file"
    except Exception as e:
        OPT_ID_ERROR = repr(e)[:150]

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
    for u in universe:
        UNIVERSE[u["name"]] = u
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
            g = leg.get("greeks") or {}
            rows.append(dict(
                K=K, typ=typ,
                bid=leg.get("top_bid_price") or 0,
                ask=leg.get("top_ask_price") or 0,
                iv=(leg.get("implied_volatility") or 0) / 100.0,
                oi=leg.get("oi") or 0,
                vol=leg.get("volume") or 0,
                ltp=leg.get("last_price") or 0,
                delta=g.get("delta") or 0,
                theta=g.get("theta") or 0,
                vega=g.get("vega") or 0,
            ))
    return pd.DataFrame(rows)


# ---------- payoff maths ----------
def leg(typ, K, side, r):
    price = r.bid if side < 0 else r.ask
    sp = (r.ask - r.bid) / r.ask if (r.ask > 0 and r.bid > 0) else 1.0
    return dict(typ=typ, K=K, side=side, price=float(price), iv=float(r.iv),
                oi=int(r.oi), sp=float(sp),
                theta=float(getattr(r, "theta", 0)), vega=float(getattr(r, "vega", 0)))


def pnl(legs, x):
    t = 0.0
    for l in legs:
        intr = max(x - l["K"], 0) if l["typ"] == "CE" else max(l["K"] - x, 0)
        t += l["side"] * (intr - l["price"])
    return t


def pnl_vec(legs, xs):
    t = np.zeros_like(xs)
    for l in legs:
        intr = np.maximum(xs - l["K"], 0) if l["typ"] == "CE" else np.maximum(l["K"] - xs, 0)
        t += l["side"] * (intr - l["price"])
    return t


def _ncdf(x):
    return 0.5 * (1.0 + math.erf(x / math.sqrt(2.0)))


def bs_price(S, K, iv, T, typ):
    """Black-Scholes (zero rate) option value; used only to locate stop-loss spot levels."""
    if T <= 0 or iv <= 0 or S <= 0:
        return max(S - K, 0) if typ == "CE" else max(K - S, 0)
    d1 = (math.log(S / K) + 0.5 * iv * iv * T) / (iv * math.sqrt(T))
    d2 = d1 - iv * math.sqrt(T)
    if typ == "CE":
        return S * _ncdf(d1) - K * _ncdf(d2)
    return K * _ncdf(-d2) - S * _ncdf(-d1)


def stop_spots(legs, S, T, credit, stop_debit):
    """Underlying price (down / up) at which the cost to close reaches stop_debit (model estimate)."""
    def cost(x):
        return sum(-l["side"] * bs_price(x, l["K"], l["iv"], T, l["typ"]) for l in legs)

    base = cost(S)

    def f(x):
        return cost(x) - base + credit

    out = {}
    for name, bound in (("up", S * 1.5), ("dn", S * 0.5)):
        a, b = S, bound
        if f(b) < stop_debit:
            out[name] = np.nan
            continue
        for _ in range(25):
            m = (a + b) / 2
            if f(m) < stop_debit:
                a = m
            else:
                b = m
        out[name] = b
    return out


def breakevens(legs, S):
    xs = sorted(set([0.0, S * 3] + [l["K"] for l in legs]))
    ys = [pnl(legs, x) for x in xs]
    out = []
    for i in range(len(xs) - 1):
        y0, y1 = ys[i], ys[i + 1]
        if (y0 > 0 and y1 <= 0) or (y0 <= 0 and y1 > 0):
            out.append(xs[i] + (0 - y0) * (xs[i + 1] - xs[i]) / (y1 - y0))
    return out


def make_row(u, ctx, strat, legs, pop_fn, defined):
    S, T, expiry = ctx["S"], ctx["T"], ctx["expiry"]
    atm_iv, rv = ctx["atm_iv"], ctx["rv"]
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
        margin = max(max_loss, MARGIN_FLOOR_PCT[u["kind"]] * S * lot)
        risk_base = max_loss
    else:
        max_loss = np.nan
        margin = MARGIN_PCT[u["kind"]] * S * lot * (1.1 if strat == "Short Strangle" else 1.0)
        risk_base = stress
    if margin <= 0:
        return None
    profit = credit * lot

    # exit plan (per-share premium points)
    pe_k = [l["K"] for l in legs if l["typ"] == "PE"]
    ce_k = [l["K"] for l in legs if l["typ"] == "CE"]
    widths = [max(x) - min(x) for x in (pe_k, ce_k) if len(x) == 2]
    target_debit = credit * (1 - PROFIT_TARGET)
    stop_debit = STOP_MULT * credit
    if defined and widths:
        stop_debit = min(stop_debit, 0.75 * max(widths))
    if stop_debit <= credit * 1.2:
        stop_debit = np.nan
    stop_loss = (stop_debit - credit) * lot if stop_debit == stop_debit else np.nan

    dte = max(T * 365.0, 0.05)

    # breakeven distance in expected-move (1 sigma, ATM IV) units
    bes = breakevens(legs, S)
    be_dist = min(abs(b - S) for b in bes) if bes else np.nan
    exp_move = S * atm_iv * math.sqrt(T) if (atm_iv and atm_iv == atm_iv) else np.nan
    be_sigma = be_dist / exp_move if (exp_move and exp_move == exp_move and exp_move > 0) else np.nan

    # simulate expiry prices with REALIZED volatility
    pop_rv = ev = np.nan
    if rv and rv > 0:
        xs = S * np.exp(-0.5 * rv * rv * T + rv * math.sqrt(T) * _Z)
        p = pnl_vec(legs, xs)
        pop_rv = float(_W[p > 0].sum())
        ev = float((_W * p).sum()) * lot

    theta_day = sum(l["side"] * l["theta"] for l in legs) * lot
    vega = sum(l["side"] * l["vega"] for l in legs) * lot

    # historical hit rate: how often did price end inside these breakevens over the same horizon?
    hit = np.nan
    closes = ctx.get("closes")
    if closes is not None and len(closes) > 80:
        h = max(1, int(round(dte * 252 / 365)))
        if len(closes) > h + 40:
            rets = closes[h:] / closes[:-h] - 1
            below = [b for b in bes if b < S]
            above = [b for b in bes if b > S]
            ok_ = np.ones(len(rets), bool)
            if below:
                ok_ &= rets > (max(below) / S - 1)
            if above:
                ok_ &= rets < (min(above) / S - 1)
            hit = float(ok_.mean())

    # trend flag: are you selling into a move?
    short_put = any(l["side"] < 0 and l["typ"] == "PE" for l in legs)
    short_call = any(l["side"] < 0 and l["typ"] == "CE" for l in legs)
    flags = []
    if ctx.get("dma20"):
        d20, t5 = S / ctx["dma20"] - 1, ctx["ret5"]
        if short_put and d20 < 0 and t5 < -0.02:
            flags.append("Falling")
        if short_call and d20 > 0 and t5 > 0.02:
            flags.append("Rising")

    # OI wall: is each short strike beyond the biggest open-interest strike on its side?
    parts = []
    for l in legs:
        if l["side"] < 0:
            if l["typ"] == "PE" and ctx.get("put_wall"):
                parts.append("P-ok" if l["K"] <= ctx["put_wall"] else "P-exposed")
            if l["typ"] == "CE" and ctx.get("call_wall"):
                parts.append("C-ok" if l["K"] >= ctx["call_wall"] else "C-exposed")

    today_s = datetime.now(IST).date().isoformat()
    ev_txt = ""
    for d, t in ctx.get("events", []):
        if today_s <= d <= expiry:
            ev_txt = f"{t} {d}"

    return dict(
        underlying=u["name"], kind=u["kind"], expiry=expiry, dte=round(dte, 1),
        strategy=strat,
        legs=" | ".join(f'{"Sell" if l["side"] < 0 else "Buy"} {l["K"]:g}{l["typ"]}' for l in legs),
        spot=round(S, 2), lot=lot,
        prices=",".join(f'{l["price"]:.2f}' for l in legs),
        pop_pct=round(pop * 100, 1),
        pop_rv_pct=(round(pop_rv * 100, 1) if pop_rv == pop_rv else np.nan),
        profit_rs=round(profit), margin_est=round(margin),
        ret_pct=round(profit / margin * 100, 2),
        ret_per_day=round(profit / margin * 100 / dte, 3),
        max_loss=(round(max_loss) if defined else np.nan),
        stress_5pct_loss=round(stress),
        reward_risk=(round(profit / risk_base, 2) if risk_base > 0 else np.nan),
        ev_rs=(round(ev) if ev == ev else np.nan),
        be_sigma=(round(be_sigma, 2) if be_sigma == be_sigma else np.nan),
        be_dist_pct=(round(be_dist / S * 100, 2) if be_dist == be_dist else np.nan),
        theta_day=round(theta_day),
        vega_1pt=round(vega),
        iv_rv=(round(atm_iv / rv, 2) if (rv and atm_iv and atm_iv == atm_iv) else np.nan),
        hist_hit_pct=(round(hit * 100, 1) if hit == hit else np.nan),
        trend=" / ".join(flags),
        trend_5d_pct=(round(ctx["ret5"] * 100, 1) if ctx.get("dma20") else np.nan),
        oi_wall=" ".join(parts),
        event=ev_txt,
        shock_pct=(round(ctx["shock_pct"], 1) if ctx["shock_pct"] == ctx["shock_pct"] else np.nan),
        shock_days_ago=ctx["shock_days"],
        move_today_pct=(round(ctx["move_today"], 1) if ctx["move_today"] == ctx["move_today"] else np.nan),
        iv_vs_base=(round(atm_iv / ctx["rv_base"], 2)
                    if (ctx["rv_base"] == ctx["rv_base"] and atm_iv == atm_iv and ctx["rv_base"] > 0) else np.nan),
        min_oi=min(l["oi"] for l in legs),
        max_spread_pct=round(max(l["sp"] for l in legs) * 100, 1),
        exit_target=round(target_debit, 2),
        exit_stop=(round(stop_debit, 2) if stop_debit == stop_debit else np.nan),
        stop_loss_rs=(round(stop_loss) if stop_loss == stop_loss else np.nan),
        updated=datetime.now(IST).strftime("%H:%M:%S"),
        _legs=legs, _S=S, _T=T, _credit=credit,
    )


def shock_metrics(closes):
    """Biggest 1-3 day move in the last 10 sessions, how long ago it ended, and the pre-shock vol."""
    if closes is None or len(closes) < 75:
        return None
    lr = np.diff(np.log(closes))
    last = lr[-10:]
    best, ago = 0.0, 1
    for w in (1, 2, 3):
        sums = np.convolve(last, np.ones(w), "valid")
        j = int(np.argmax(np.abs(sums)))
        if abs(sums[j]) > abs(best):
            best, ago = float(sums[j]), 11 - j - w
    rv_base = float(np.std(lr[-70:-10], ddof=1) * math.sqrt(252))
    return dict(shock_pct=float(np.expm1(best)) * 100, shock_days=ago, rv_base=rv_base)


def build_strategies(u, S, df, T, expiry, hist=None, events=None):
    P = {r.K: r for r in df[df.typ == "PE"].itertuples()}
    C = {r.K: r for r in df[df.typ == "CE"].itertuples()}
    pk = sorted(k for k in P if k < S)
    ck = sorted(k for k in C if k > S)

    near = df.iloc[(df.K - S).abs().argsort()[:6]]
    ivs = near.iv[near.iv > 0]
    atm_iv = float(ivs.mean()) if len(ivs) else np.nan
    rv = hist["rv"] if hist else None
    closes = hist["closes"] if hist else None
    dma20 = float(np.mean(closes[-20:])) if (closes is not None and len(closes) >= 20) else None
    ret5 = (S / float(closes[-5]) - 1) if (closes is not None and len(closes) >= 6) else 0.0
    pe_ = df[(df.typ == "PE") & (df.K < S)]
    ce_ = df[(df.typ == "CE") & (df.K > S)]
    put_wall = float(pe_.loc[pe_.oi.idxmax(), "K"]) if (len(pe_) and pe_.oi.max() > 0) else None
    call_wall = float(ce_.loc[ce_.oi.idxmax(), "K"]) if (len(ce_) and ce_.oi.max() > 0) else None
    shock_pct = shock_days = rv_base = move_today = np.nan
    m = shock_metrics(closes)
    if m:
        shock_pct, shock_days, rv_base = m["shock_pct"], m["shock_days"], m["rv_base"]
        move_today = (S / float(closes[-1]) - 1) * 100
    ctx = dict(S=S, T=T, expiry=expiry, atm_iv=atm_iv, rv=rv, closes=closes, dma20=dma20,
               shock_pct=shock_pct, shock_days=shock_days, rv_base=rv_base, move_today=move_today,
               ret5=ret5, put_wall=put_wall, call_wall=call_wall, events=events or [])

    def ok(r):
        return r.bid > 0 and r.iv > 0 and DELTA_MIN <= abs(r.delta) <= DELTA_MAX

    sp = [k for k in pk if ok(P[k])]
    sc = [k for k in ck if ok(C[k])]
    rows, put_spreads, call_spreads = [], [], []

    for k in sp:
        r = P[k]
        short = leg("PE", k, -1, r)
        rows.append(make_row(u, ctx, "Short Put", [short],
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
            rows.append(make_row(u, ctx, "Bull Put Spread", legs,
                                 lambda c, k=k, r=r: 1 - p_below(S, k - c, r.iv, T), True))
            put_spreads.append((legs, k, r.iv))
    for k in sc:
        r = C[k]
        short = leg("CE", k, -1, r)
        rows.append(make_row(u, ctx, "Short Call", [short],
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
            rows.append(make_row(u, ctx, "Bear Call Spread", legs,
                                 lambda c, k=k, r=r: p_below(S, k + c, r.iv, T), True))
            call_spreads.append((legs, k, r.iv))

    for kp in sp:
        for kc in sc:
            rp, rc = P[kp], C[kc]
            legs = [leg("PE", kp, -1, rp), leg("CE", kc, -1, rc)]
            rows.append(make_row(
                u, ctx, "Short Strangle", legs,
                lambda c, kp=kp, kc=kc, rp=rp, rc=rc:
                    p_below(S, kc + c, rc.iv, T) - p_below(S, kp - c, rp.iv, T), False))

    for pl, kp, ivp in put_spreads:
        for cl, kc, ivc in call_spreads:
            rows.append(make_row(
                u, ctx, "Iron Condor", pl + cl,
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
    out = keep.to_dict("records")
    for rec in out:
        legs, S_, T_, credit = rec.pop("_legs"), rec.pop("_S"), rec.pop("_T"), rec.pop("_credit")
        sd = rec.get("exit_stop")
        if sd == sd and sd is not None:
            sp = stop_spots(legs, S_, T_, credit, float(sd))
        else:
            sp = {"dn": np.nan, "up": np.nan}
        rec["stop_spot_dn"] = round(sp["dn"], 2) if sp["dn"] == sp["dn"] else np.nan
        rec["stop_spot_up"] = round(sp["up"], 2) if sp["up"] == sp["up"] else np.nan
    return out


def load_events():
    """Optional events.csv (symbol,date,event) -> {SYMBOL: [(YYYY-MM-DD, text)]}"""
    out = {}
    try:
        if os.path.exists(EVENTS_FILE):
            e = pd.read_csv(EVENTS_FILE)
            for r in e.itertuples():
                txt = str(getattr(r, "event", "Event")).strip()
                out.setdefault(str(r.symbol).strip().upper(), []).append((str(r.date).strip(), txt))
    except Exception:
        pass
    return out


# ---------- shared API client: ONE rate limit for every scanner thread ----------
class Api:
    def __init__(self, client_id, token):
        self.client_id, self.token = client_id, token
        self.lock = threading.Lock()
        self.last = 0.0

    def post(self, path, body, gap=None):
        gap = CALL_GAP if gap is None else gap
        r = None
        for _ in range(4):
            with self.lock:                      # only the pacing is serialised
                wait = gap - (time.time() - self.last)
                if wait > 0:
                    time.sleep(wait)
                self.last = time.time()
            r = requests.post(
                BASE + path, json=body, timeout=25,
                headers={"access-token": self.token, "client-id": self.client_id,
                         "Content-Type": "application/json"})
            if r.status_code == 429:             # rate limited: pause and retry
                time.sleep(8)
                continue
            if r.status_code >= 400:
                raise RuntimeError(f"HTTP {r.status_code} {path}: {r.text[:200]}")
            return r.json()
        raise RuntimeError(f"HTTP 429 {path}: rate limited")


def _api_get(self, path, gap=1.0):
    with self.lock:
        wait = gap - (time.time() - self.last)
        if wait > 0:
            time.sleep(wait)
        self.last = time.time()
    r = requests.get(BASE + path, timeout=25,
                     headers={"access-token": self.token, "client-id": self.client_id,
                              "Content-Type": "application/json"})
    if r.status_code >= 400:
        raise RuntimeError(f"HTTP {r.status_code} {path}: {r.text[:200]}")
    return r.json()


Api.get = _api_get

HIST_CACHE = {}   # underlying -> (date, {"closes":..., "rv":...} or None), shared by all scanners


def _ts_to_dates(ts, n):
    """Daily candle timestamps -> dates. Tries plain epoch and Dhan's 1980-based epoch."""
    if not ts or len(ts) != n:
        return None
    today = datetime.now(IST).date()
    for off in (0, 315513000):
        try:
            ds = [datetime.fromtimestamp(int(t) + off, IST).date() for t in ts]
        except Exception:
            continue
        if ds and ds[0].year >= 2000 and today - timedelta(days=12) <= ds[-1] <= today + timedelta(days=1):
            return ds
    return None


def get_hist(api, u, errors):
    """Daily closes (~2y) and annualised realized vol; cached per day."""
    today = datetime.now(IST).date().isoformat()
    c = HIST_CACHE.get(u["name"])
    if c and c[0] == today:
        return c[1]
    hist = None
    try:
        frm = (datetime.now(IST) - timedelta(days=HIST_DAYS)).date().isoformat()
        res = api.post("/charts/historical", {
            "securityId": str(u["sid"]), "exchangeSegment": u["seg"],
            "instrument": "INDEX" if u["kind"] == "Index" else "EQUITY",
            "expCode": 0, "oi": False, "fromDate": frm, "toDate": today})
        closes_all = np.array(res["close"], dtype=float)
        dates_all = _ts_to_dates(res.get("timestamp"), len(closes_all))
        mask = closes_all > 0
        closes = closes_all[mask]
        dates = [d for d, m in zip(dates_all, mask) if m] if dates_all else None
        if len(closes) >= 15:
            r = np.diff(np.log(closes))[-RV_DAYS:]
            hist = dict(closes=closes, rv=float(np.std(r, ddof=1) * math.sqrt(252)), dates=dates)
        errors.pop(u["name"] + " (history)", None)
    except Exception as e:
        errors[u["name"] + " (history)"] = str(e)[:150]
    HIST_CACHE[u["name"]] = (today, hist)
    return hist


def scan_underlying(api, u, hist, store, exp_cache, num_exp):
    cached = exp_cache.get(u["name"])
    if not cached or time.time() - cached[0] > 3600:
        res = api.post("/optionchain/expirylist",
                       {"UnderlyingScrip": u["sid"], "UnderlyingSeg": u["seg"]})
        exp_cache[u["name"]] = cached = (time.time(), res["data"])
    events = load_events().get(u["name"].upper(), [])
    today = datetime.now(IST).date().isoformat()
    exps = [e for e in sorted(cached[1]) if e >= today][:num_exp]
    for exp in exps:
        res = api.post("/optionchain", {"UnderlyingScrip": u["sid"],
                                        "UnderlyingSeg": u["seg"], "Expiry": exp})
        d = res["data"]
        S = float(d["last_price"])
        df = chain_to_df(d)
        end = datetime.strptime(exp, "%Y-%m-%d").replace(hour=15, minute=30, tzinfo=IST)
        T = max((end - datetime.now(IST)).total_seconds(), 60) / (365 * 24 * 3600)
        store.rows[(u["name"], exp)] = trim(build_strategies(u, S, df, T, exp, hist, events))
    store.errors.pop(u["name"], None)


def _margin_from_reply(res):
    """(total margin, hedge benefit) from Dhan's margin reply; accepts camelCase or snake_case."""
    d = res.get("data", res) if isinstance(res, dict) else {}
    if not isinstance(d, dict):
        d = {}
    flat = {str(k).lower().replace("_", ""): v for k, v in d.items()}

    def pick(*names):
        for n in names:
            v = flat.get(n.lower().replace("_", ""))
            if v not in (None, ""):
                try:
                    return float(v)
                except (TypeError, ValueError):
                    pass
        return 0.0

    return pick("total_margin", "totalMargin"), pick("hedge_benefit", "hedgeBenefit", "hedge")


def real_margin(api, row):
    """Ask Dhan's multi-order margin calculator for the real margin of one table row."""
    legs = re.findall(r"(Sell|Buy) ([\d.]+)(CE|PE)", row["legs"])
    prices = [p for p in str(row.get("prices", "")).split(",") if p]
    trip = [(sd, k, t, float(prices[i]) if i < len(prices) else None)
            for i, (sd, k, t) in enumerate(legs)]
    trip.sort(key=lambda x: 0 if x[0] == "Buy" else 1)      # hedge (buy) legs first
    qty = int(row.get("lot") or 0)
    if not trip or qty <= 0:
        return None, "missing lot size"
    lst = []
    for side, k, typ, px in trip:
        sid = OPT_IDS.get((row["underlying"], row["expiry"], round(float(k), 2), typ))
        if not sid:
            return None, "contract id not found"
        leg_ = {"exchangeSegment": "NSE_FNO",
                "transactionType": "BUY" if side == "Buy" else "SELL",
                "quantity": qty, "productType": MARGIN_PRODUCT, "securityId": sid}
        if px is not None:
            leg_["price"] = px
        lst.append(leg_)
    res = api.post("/margincalculator/multi",
                   {"dhanClientId": str(api.client_id), "includePosition": False,
                    "includeOrders": False, "scripList": lst}, gap=MARGIN_GAP)
    total, hedge = _margin_from_reply(res)
    if total <= 0:
        return None, "no margin in reply: " + str(res)[:150]
    return dict(real_margin=total, hedge_benefit=hedge), None


MARGIN_CACHE = {}    # (underlying, expiry, legs) -> {ts, real, hedge, err}
MARGIN_STATS = {"fetched": 0, "failed": 0, "queued": 0, "total": 0, "have": 0, "last_error": ""}


def margin_key(r):
    return (r["underlying"], r["expiry"], r["legs"])


def fetch_margin(api, r):
    try:
        m, err = real_margin(api, r)
    except Exception as e:
        m, err = None, str(e)[:300]
    rec = dict(ts=time.time(), real=(m["real_margin"] if m else None),
               hedge=(m["hedge_benefit"] if m else None), err=err)
    MARGIN_CACHE[margin_key(r)] = rec
    MARGIN_STATS["fetched" if m else "failed"] += 1
    if not m:
        MARGIN_STATS["last_error"] = f'{r.get("underlying")} {r.get("legs")}: {err}'
    return rec


def run_margin_worker(api, stores):
    """Fetches the REAL Dhan margin for every row in every store (in parallel, paced)."""
    from concurrent.futures import ThreadPoolExecutor
    pool = ThreadPoolExecutor(max_workers=MARGIN_WORKERS)
    while True:
        now = time.time()
        allrows, todo = {}, {}
        for st_ in stores:
            for lst in list(st_.rows.values()):
                for r in lst:
                    k = margin_key(r)
                    allrows[k] = r
                    c = MARGIN_CACHE.get(k)
                    if c and now - c["ts"] < (MARGIN_TTL if c.get("real") else MARGIN_RETRY):
                        continue
                    todo[k] = r
        MARGIN_STATS["total"] = len(allrows)
        MARGIN_STATS["have"] = sum(1 for k in allrows if (MARGIN_CACHE.get(k) or {}).get("real"))
        MARGIN_STATS["queued"] = len(todo)
        if not todo:
            time.sleep(10)
            continue
        # most promising first: POP 90%+ rows, then by estimated return
        batch = sorted(todo.values(),
                       key=lambda r: (0 if r.get("pop_pct", 0) >= 90 else 1, -(r.get("ret_pct") or 0)))
        batch = batch[:MARGIN_BATCH]
        list(pool.map(lambda r: fetch_margin(api, r), batch))


# ---------- open positions + exit advisor ----------
def parse_positions(raw):
    """Open OPTION legs from Dhan's positions reply (futures/equity ignored)."""
    items = raw.get("data", []) if isinstance(raw, dict) else (raw or [])
    legs = []
    for p in items:
        try:
            sid = str(int(float(p.get("securityId"))))
            net = int(float(p.get("netQty") or 0))
        except (TypeError, ValueError):
            continue
        info = OPT_REV.get(sid)
        if not info or net == 0:
            continue
        under, exp, k, typ = info
        entry = float(p.get("sellAvg") or 0) if net < 0 else float(p.get("buyAvg") or 0)
        prod = str(p.get("productType") or "MARGIN").upper()
        if prod in ("CO", "BO"):
            prod = "INTRADAY"
        legs.append(dict(sid=sid, under=under, expiry=exp, K=k, typ=typ, qty=abs(net),
                         side=-1 if net < 0 else 1, entry=entry, product=prod,
                         seg=str(p.get("exchangeSegment") or "NSE_FNO")))
    return legs


def pnl_q(legs, xs):
    t = np.zeros_like(xs, dtype=float)
    for l in legs:
        intr = np.maximum(xs - l["K"], 0) if l["typ"] == "CE" else np.maximum(l["K"] - xs, 0)
        t += l["side"] * (intr - l["entry"]) * l["qty"]
    return t


def bundle_margin(margin_api, legs):
    lst = []
    for l in sorted(legs, key=lambda x: -x["side"]):            # buy (hedge) legs first
        lst.append({"exchangeSegment": l["seg"],
                    "transactionType": "BUY" if l["side"] > 0 else "SELL",
                    "quantity": l["qty"], "productType": l["product"],
                    "securityId": l["sid"], "price": l["entry"]})
    res = margin_api.post("/margincalculator/multi",
                          {"dhanClientId": str(margin_api.client_id), "includePosition": False,
                           "includeOrders": False, "scripList": lst}, gap=MARGIN_GAP)
    total, hedge = _margin_from_reply(res)
    return total, hedge


def analyse_bundle(api, margin_api, under, exp, ls, chain_cache, margin_cache):
    u = UNIVERSE.get(under)
    if not u:
        raise RuntimeError("underlying not in instrument list")
    now = time.time()
    c = chain_cache.get((under, exp))
    if not c or now - c[0] > 45:
        res = api.post("/optionchain", {"UnderlyingScrip": u["sid"], "UnderlyingSeg": u["seg"],
                                        "Expiry": exp})
        d = res["data"]
        c = (now, float(d["last_price"]), chain_to_df(d))
        chain_cache[(under, exp)] = c
    _, S, df = c
    cm = {(r.K, r.typ): r for r in df.itertuples()}

    credit = cost = 0.0
    for l in ls:
        r = cm.get((l["K"], l["typ"]))
        bid, ask, ltp = (r.bid, r.ask, r.ltp) if r else (0, 0, 0)
        px = (ask if ask > 0 else ltp) if l["side"] < 0 else (bid if bid > 0 else 0.0)
        l["now"] = px
        credit += -l["side"] * l["entry"] * l["qty"]
        cost += -l["side"] * px * l["qty"]
    profit_now = credit - cost
    end = datetime.strptime(exp, "%Y-%m-%d").replace(hour=15, minute=30, tzinfo=IST)
    days_left = max((end - datetime.now(IST)).total_seconds() / 86400.0, 0.02)

    xs = np.array(sorted(set([0.0, S * 3, S * 20] + [l["K"] for l in ls])))
    y = pnl_q(ls, xs)
    defined = abs(y[-1] - y[-2]) < 1e-6 and y[0] >= y[1] - 1e-6
    max_loss = float(-min(y)) if defined else np.nan
    stress = float(max(0.0, -min(pnl_q(ls, np.array([S * 0.95]))[0], pnl_q(ls, np.array([S * 1.05]))[0])))

    near = df.iloc[(df.K - S).abs().argsort()[:6]]
    ivs = near.iv[near.iv > 0]
    pop_now = np.nan
    if len(ivs):
        iv = float(ivs.mean())
        T = days_left / 365.0
        xs2 = S * np.exp(-0.5 * iv * iv * T + iv * math.sqrt(T) * _Z)
        pop_now = float(_W[pnl_q(ls, xs2) > 0].sum()) * 100

    dist = []
    for l in ls:
        if l["side"] < 0:
            dist.append((l["K"] - S) / S * 100 if l["typ"] == "CE" else (S - l["K"]) / S * 100)

    mkey = tuple(sorted((l["sid"], l["side"], l["qty"]) for l in ls))
    m = margin_cache.get(mkey)
    margin = np.nan
    merr = ""
    if m and now - m[0] < 900:
        margin = m[1]
    else:
        try:
            total, _ = bundle_margin(margin_api, ls)
            if total > 0:
                margin = total
                margin_cache[mkey] = (now, total)
            else:
                merr = "no margin returned"
        except Exception as e:
            merr = str(e)[:150]

    hold_day = (cost / margin / days_left * 100) if (margin == margin and margin > 0 and cost > 0) else np.nan
    rem_pct = (cost / margin * 100) if (margin == margin and margin > 0 and cost > 0) else np.nan
    rem_ann = (rem_pct * 365 / max(days_left, 1.0)) if rem_pct == rem_pct else np.nan
    return dict(
        underlying=under, expiry=exp, dte_left=round(days_left, 1), spot=round(S, 2),
        legs=" | ".join(f'{"Sell" if l["side"] < 0 else "Buy"} {l["K"]:g}{l["typ"]} x{l["qty"]}' for l in ls),
        credit_rs=round(credit), cost_to_close_rs=round(cost), profit_now_rs=round(profit_now),
        captured_pct=(round(profit_now / credit * 100, 1) if credit > 0 else np.nan),
        margin_rs=(round(margin) if margin == margin else np.nan),
        max_loss_rs=(round(max_loss) if max_loss == max_loss else np.nan),
        stress_5pct_rs=round(stress),
        hold_ret_per_day=(round(hold_day, 3) if hold_day == hold_day else np.nan),
        remaining_ret_pct=(round(rem_pct, 2) if rem_pct == rem_pct else np.nan),
        remaining_ret_annual=(round(rem_ann, 0) if rem_ann == rem_ann else np.nan),
        short_dist_pct=(round(min(dist), 2) if dist else np.nan),
        pop_now_pct=(round(pop_now, 1) if pop_now == pop_now else np.nan),
        is_credit=credit > 0, margin_note=merr, updated=datetime.now(IST).strftime("%H:%M:%S"),
        legs_detail=[dict(sid=l["sid"], K=l["K"], typ=l["typ"], side=l["side"], qty=l["qty"],
                          now=float(l["now"])) for l in ls])


def advise(b, p, bench_day):
    """(label, reason) exit recommendation for one position bundle. p = thresholds dict."""
    if not b.get("is_credit"):
        return "n/a", "not a net-credit position"
    credit, cost = b["credit_rs"], b["cost_to_close_rs"]
    cap = b["captured_pct"]
    if credit > 0 and cost >= p["stop_mult"] * credit:
        return "STOP", f"cost to close is {cost / credit:.1f}x the credit (stop {p['stop_mult']:g}x)"
    sd = b.get("short_dist_pct")
    if sd == sd and sd is not None and sd <= 0:
        return "STOP", "a short strike is in the money"
    if cap == cap and cap >= p["target_capture"]:
        return "EXIT", f"{cap:.0f}% of max profit captured (target {p['target_capture']:g}%)"
    if cap == cap and b["dte_left"] <= p["gamma_days"] and cap >= p["gamma_capture"]:
        return "EXIT", f"{b['dte_left']:.1f} days left and {cap:.0f}% captured: little left to earn, expiry risk is rising"
    hd = b.get("hold_ret_per_day")
    if (cap == cap and cap >= p["min_capture_redeploy"] and hd == hd and bench_day
            and hd < p["redeploy_ratio"] * bench_day):
        return "EXIT", (f"holding earns at most {hd:.2f}%/day on margin vs {bench_day:.2f}%/day "
                        f"on new trades: redeploy the margin")
    if sd == sd and sd is not None and sd <= p["proximity"]:
        return "WATCH", f"spot is only {sd:.1f}% away from a short strike"
    return "HOLD", "no exit signal"


def run_positions_worker(api, margin_api):
    chain_cache, margin_cache = {}, {}
    while True:
        try:
            POS_STATE["funds"] = api.get("/fundlimit")
            POS_STATE["funds_error"] = ""
        except Exception as e:
            POS_STATE["funds_error"] = str(e)[:200]
        try:
            legs = parse_positions(api.get("/positions"))
            POS_STATE["n_positions"] = len(legs)
            groups = {}
            for l in legs:
                groups.setdefault((l["under"], l["expiry"]), []).append(l)
            out = []
            for (under, exp), ls in groups.items():
                try:
                    out.append(analyse_bundle(api, margin_api, under, exp, ls, chain_cache, margin_cache))
                except Exception as e:
                    out.append(dict(underlying=under, expiry=exp, error=str(e)[:200]))
            POS_STATE.update(bundles=out, updated=datetime.now(IST), error="")
        except Exception as e:
            POS_STATE["error"] = str(e)[:300]
        time.sleep(POS_REFRESH)


# ---------- scanner 1: all-market, rotating ----------
def run_scanner(api, store):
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
    while True:
        batch = idx + stocks[ptr:ptr + STOCK_BATCH]
        ptr = ptr + STOCK_BATCH
        if ptr >= len(stocks):
            ptr = 0
        for u in batch:
            store.status = f"scanning {u['name']}"
            try:
                hist = get_hist(api, u, store.errors)
                scan_underlying(api, u, hist, store, exp_cache, NUM_EXPIRIES)
                store.last_ok = datetime.now(IST)
            except Exception as e:
                store.errors[u["name"]] = str(e)[:200]
        if not batch:
            time.sleep(10)


# ---------- scanner 2: post-shock stocks ----------
def run_shock_scanner(api, store):
    try:
        universe = [u for u in build_universe() if u["kind"] == "Stock"]
    except Exception as e:
        store.status = f"Could not load instrument list: {e}"
        return
    store.n_universe = len(universe)
    store.hist_total = len(universe)
    exp_cache = {}

    def cand_list():
        out = []
        for u in universe:
            c = HIST_CACHE.get(u["name"])
            if c and c[1] is not None:
                m = shock_metrics(c[1]["closes"])
                if m and abs(m["shock_pct"]) >= SHOCK_MIN_PCT:
                    out.append((u, m, float(c[1]["closes"][-1])))
        out.sort(key=lambda x: -abs(x[1]["shock_pct"]))
        return out[:MAX_CANDS]

    def publish():
        store.candidates = [dict(underlying=u["name"], shock_pct=round(m["shock_pct"], 1),
                                 shock_days_ago=m["shock_days"], last_close=round(lc, 2),
                                 normal_vol_pct=round(m["rv_base"] * 100, 1))
                            for u, m, lc in cand_list()]

    def scan(u):
        c = HIST_CACHE.get(u["name"])
        try:
            scan_underlying(api, u, c[1] if c else None, store, exp_cache, NUM_EXPIRIES)
            store.last_ok = datetime.now(IST)
        except Exception as e:
            store.errors[u["name"]] = str(e)[:200]

    while True:
        today = datetime.now(IST).date().isoformat()
        for u in universe:                      # pass 1: price history for every F&O stock
            c = HIST_CACHE.get(u["name"])
            if c and c[0] == today:
                continue
            store.status = f"loading price history: {u['name']}"
            get_hist(api, u, store.errors)
            store.hist_done = sum(1 for v in HIST_CACHE.values() if v[0] == today)
            publish()
            if any(x["underlying"] == u["name"] for x in store.candidates):
                store.status = f"scanning shocked stock {u['name']}"
                scan(u)
        store.hist_done = sum(1 for v in HIST_CACHE.values() if v[0] == today)
        cands = cand_list()                     # pass 2: keep refreshing shocked stocks
        publish()
        if not cands:
            store.status = "no shocked stocks right now"
            time.sleep(60)
            continue
        for u, m, lc in cands:
            store.status = f"scanning shocked stock {u['name']}"
            scan(u)
