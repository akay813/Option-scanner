"""perf.py - live absolute return and IRR since inception (no Streamlit in here, so it is testable).

Opening value and top-ups are read AUTOMATICALLY from Dhan's ledger (see ledger.auto_account).
portfolio.csv is now only for optional overrides:  date,amount,type,note
  type  opening  - fixed opening value (overrides the automatic one)
        flow     - a deposit (+) or withdrawal (-) the ledger did not detect
        ignore   - drop a detected flow with this date and amount
        adjust   - one-off calibration added to the funds-based account value
"""
import os
from datetime import date, datetime

import pandas as pd

import scanner

INCEPTION = date(2026, 12, 9)          # inception: performance is measured from the opening of this day
PORTFOLIO_FILE = "portfolio.csv"
FLOW_TOLERANCE = 1.0                   # Rs: a manual flow this close to a detected one is the same flow


def load_portfolio(path=None):
    path = path or PORTFOLIO_FILE
    out = dict(opening=None, flows=[], adjust=0.0, ignores=[])
    if not os.path.exists(path):
        return out
    try:
        df = pd.read_csv(path)
    except Exception:
        return out
    for r in df.itertuples():
        try:
            amt = float(r.amount)
        except (TypeError, ValueError):
            continue
        if amt != amt:
            continue
        typ = str(getattr(r, "type", "flow")).strip().lower()
        if typ in ("", "nan"):
            typ = "flow"
        note = str(getattr(r, "note", ""))
        note = "" if note == "nan" else note
        if typ == "adjust":
            out["adjust"] += amt
            continue
        try:
            d = pd.to_datetime(r.date).date()
        except Exception:
            d = None
        if typ == "opening" or (typ == "flow" and d == INCEPTION):    # a flow dated on inception = opening value
            out["opening"] = (out["opening"] or 0.0) + amt
            continue
        if d is None:
            continue
        if typ == "ignore":
            out["ignores"].append((d, abs(amt)))
        elif typ == "flow":
            out["flows"].append((d, amt, note))
    return out


def resolve(temp_capital=0.0, today=None):
    """Opening value and dated top-ups/withdrawals. Automatic from the Dhan ledger unless overridden."""
    today = today or datetime.now(scanner.IST).date()
    pf = load_portfolio()
    auto = None
    try:
        import ledger
        auto = ledger.auto_account()
    except Exception:
        auto = None
    opening, src = None, ""
    if pf["opening"] and pf["opening"] > 0:
        opening, src = float(pf["opening"]), "portfolio.csv"
    elif temp_capital and temp_capital > 0:
        opening, src = float(temp_capital), "typed in the sidebar"
    elif auto and auto.get("opening") and auto["opening"] > 0:
        opening, src = float(auto["opening"]), "automatic, from the Dhan ledger"
    if opening is None:
        return None
    flows = []
    if auto:
        for d, a, note in auto["flows"]:
            if INCEPTION <= d <= today:
                flows.append((d, a, note, "auto"))
    for d, amt in pf["ignores"]:
        for i, f in enumerate(flows):
            if f[0] == d and abs(abs(f[1]) - amt) <= FLOW_TOLERANCE:
                flows.pop(i)
                break
    for d, a, note in pf["flows"]:
        if INCEPTION <= d <= today and not any(f[0] == d and abs(f[1] - a) <= FLOW_TOLERANCE for f in flows):
            flows.append((d, a, note or "manual entry", "manual"))
    flows.sort(key=lambda x: x[0])
    return dict(opening=opening, opening_src=src, flows=flows, adjust=pf["adjust"], auto=auto)


def xirr(cfs):
    """Annualised money-weighted return for dated cash flows [(date, amount)].
    Investor view: money put in is negative, the final value is positive."""
    cfs = [(d, a) for d, a in cfs if a != 0]
    if len(cfs) < 2 or not (any(a < 0 for _, a in cfs) and any(a > 0 for _, a in cfs)):
        return None
    t0 = min(d for d, _ in cfs)

    def f(r):
        return sum(a / ((1.0 + r) ** ((d - t0).days / 365.0)) for d, a in cfs)

    lo, hi = -0.9999, 1000.0
    flo, fhi = f(lo), f(hi)
    if flo * fhi > 0:
        return None
    for _ in range(200):
        mid = (lo + hi) / 2.0
        fm = f(mid)
        if flo * fm <= 0:
            hi, fhi = mid, fm
        else:
            lo, flo = mid, fm
    return (lo + hi) / 2.0


def _f(d, *names):
    for n in names:
        v = d.get(n)
        if v not in (None, ""):
            try:
                return float(v)
            except (TypeError, ValueError):
                pass
    return 0.0


def compute_funds(temp_capital=0.0, override_value=0.0, now=None):
    """Funds-based live performance since inception. status: ok | setup | nofunds."""
    now = now or datetime.now(scanner.IST)
    today = now.date()
    rs = resolve(temp_capital, today)
    if rs is None:
        return dict(status="setup")
    opening, flows, adjust = rs["opening"], [(d, a) for d, a, _, _ in rs["flows"]], rs["adjust"]

    bundles = [b for b in scanner.POS_STATE.get("bundles", []) if not b.get("error")]
    open_pnl = float(sum(b.get("profit_now_rs", 0) for b in bundles))
    liability = float(sum(b.get("cost_to_close_rs", 0) for b in bundles))
    funds = scanner.POS_STATE.get("funds")

    detail = {}
    if override_value and override_value > 0:
        value, src = float(override_value), "manual value"
    elif funds:
        avail = _f(funds, "availabelBalance", "availableBalance")
        used = _f(funds, "utilizedAmount")
        coll = _f(funds, "collateralAmount")
        cash = avail + used - coll
        value = cash - liability + adjust
        src = "Dhan funds"
        detail = dict(available=avail, utilized=used, collateral=coll, cash=cash)
    else:
        return dict(status="nofunds", error=scanner.POS_STATE.get("funds_error", ""))

    invested = opening + float(sum(a for _, a in flows))
    abs_rs = value - invested
    abs_pct = (abs_rs / opening * 100.0) if opening > 0 else float("nan")
    irr = xirr([(INCEPTION, -opening)] + [(d, -a) for d, a in flows] + [(today, value)])
    return dict(status="ok", value=value, invested=invested, abs_rs=abs_rs, abs_pct=abs_pct,
                irr_pct=(irr * 100.0 if irr is not None else float("nan")),
                open_pnl=open_pnl, n_pos=len(bundles), liability=liability, adjust=adjust,
                days=(today - INCEPTION).days, n_flows=1 + len(flows), opening=opening,
                opening_src=rs["opening_src"], src=src, detail=detail, updated=now.strftime("%H:%M:%S"))


def compute(temp_capital=0.0, override_value=0.0, now=None):
    """Headline since inception. Uses the trade-ledger numbers (same as the Performance page) when the ledger
    is available, otherwise the Dhan-funds-based estimate."""
    base = compute_funds(temp_capital, override_value, now)
    try:
        import ledger
        lb = ledger.headline(temp_capital, override_value, now)
    except Exception:
        lb = None
    if isinstance(lb, dict) and lb.get("status") == "ok":
        if base.get("status") == "ok":
            lb["funds_value"] = base["value"]
        return lb
    return base
