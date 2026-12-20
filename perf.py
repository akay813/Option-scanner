"""perf.py - live absolute return and IRR since inception (no Streamlit in here, so it is testable)."""
import os
from datetime import date, datetime

import numpy as np
import pandas as pd

import scanner

INCEPTION = date(2026, 12, 9)         # inception: the opening account value on this date is the fixed starting value
PORTFOLIO_FILE = "portfolio.csv"      # date,amount,type,note  (see the sample file)


def load_flows(path=PORTFOLIO_FILE):
    """Returns (flows, adjust). flows = sorted [(date, amount)] with + deposit / - withdrawal.
    Rows with type 'adjust' are summed into a one-off calibration to the account value."""
    flows, adjust = [], 0.0
    if not os.path.exists(path):
        return flows, adjust
    try:
        df = pd.read_csv(path)
    except Exception:
        return flows, adjust
    for r in df.itertuples():
        try:
            amt = float(r.amount)
        except (TypeError, ValueError):
            continue
        if amt != amt:
            continue
        typ = str(getattr(r, "type", "flow")).strip().lower()
        if typ == "adjust":
            adjust += amt
            continue
        try:
            d = pd.to_datetime(r.date).date()
        except Exception:
            continue
        flows.append((d, amt))
    return sorted(flows), adjust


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
    flows, adjust = load_flows()
    flows = [(d, a) for d, a in flows if INCEPTION <= d <= today]      # nothing before inception counts
    opening = sum(a for d, a in flows if d == INCEPTION)
    if opening <= 0 and temp_capital and temp_capital > 0:              # typed into the sidebar instead
        flows = sorted(flows + [(INCEPTION, float(temp_capital))])
        opening = float(temp_capital)
    if opening <= 0:
        return dict(status="setup")                                     # the fixed opening value is required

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

    invested = float(sum(a for _, a in flows))
    abs_rs = value - invested
    abs_pct = (abs_rs / invested * 100.0) if invested > 0 else float("nan")
    irr = xirr([(d, -a) for d, a in flows] + [(today, value)])
    return dict(status="ok", value=value, invested=invested, abs_rs=abs_rs, abs_pct=abs_pct,
                irr_pct=(irr * 100.0 if irr is not None else float("nan")),
                open_pnl=open_pnl, n_pos=len(bundles), liability=liability, adjust=adjust,
                days=(today - INCEPTION).days, n_flows=len(flows), opening=opening, src=src,
                detail=detail, updated=now.strftime("%H:%M:%S"))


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
