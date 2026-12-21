"""ledger.py - rebuilds performance from Dhan's trade history (stateless: nothing is stored anywhere).

How it works
- Every option trade since (inception - LOOKBACK_DAYS) is fetched and grouped into contracts, then into
  strategies ("bundles") by underlying + expiry.
- A bundle's profit is recognised when all its contracts are flat or expired (realised). Bundles still open
  are marked to market at today's prices (unrealised, only when the period ends today).
- Account value on any date = opening value + later deposits/withdrawals + realised profit recognised so far.
- The opening value and the deposits/withdrawals are read automatically from Dhan's ledger (GET /v2/ledger):
  opening value = ledger cash balance before inception + positions carried in, valued at cost.
"""
import re
import time
from collections import defaultdict
from datetime import date, datetime, timedelta

import numpy as np
import pandas as pd

import perf
import scanner

LEDGER_STATE = {"trades": [], "updated": None, "error": "", "raw": 0, "skipped": 0,
                "entries": [], "ledger_updated": None, "ledger_error": ""}
LEDGER_LOOKBACK_DAYS = 180
SETTINGS = {"same_day": False}      # True: trades are in the ledger cash on the trade date (no next-day lag)
LOOKBACK_DAYS = 45      # fetch this far before inception so positions opened earlier can be matched
REFRESH = 300           # seconds between trade-history refreshes
CHARGE_KEYS = ("sebitax", "stt", "brokeragecharges", "servicetax", "exchangetransactioncharges", "stampduty")


# ---------- fetching and parsing ----------
def _norm(d):
    return {str(k).lower().replace("_", ""): v for k, v in d.items()}


def _num(v, default=0.0):
    try:
        x = float(str(v).replace(",", "")) if isinstance(v, str) else float(v)
        return x if x == x else default
    except (TypeError, ValueError):
        return default


def _items(res):
    if isinstance(res, list):
        return res
    if isinstance(res, dict) and "narration" in {str(k).lower() for k in res}:     # a single ledger entry
        return [res]
    if isinstance(res, dict):
        d = res.get("data", res.get("trades"))
        if isinstance(d, list):
            return d
    return []


def parse_trade(t):
    """One Dhan trade -> option trade dict, or None if it is not an option trade we can place."""
    n = _norm(t)
    try:
        sid = str(int(float(n.get("securityid"))))
    except (TypeError, ValueError):
        return None
    side_raw = str(n.get("transactiontype", "")).upper()
    side = 1 if side_raw.startswith("B") else (-1 if side_raw.startswith("S") else None)
    qty = int(_num(n.get("tradedquantity", n.get("quantity"))))
    px = _num(n.get("tradedprice", n.get("price")))
    if side is None or qty <= 0:
        return None
    dt = pd.to_datetime(n.get("exchangetime") or n.get("createtime") or n.get("updatetime"), errors="coerce")
    if dt is pd.NaT or dt != dt:
        return None
    under = exp = K = typ = None
    info = scanner.OPT_REV.get(sid)
    if info:
        under, exp, K, typ = info
    else:
        sym = str(n.get("tradingsymbol") or n.get("customsymbol") or "")
        m = re.match(r"^(.*)-[A-Za-z]{3}\d{4}-([\d.]+)-(CE|PE)$", sym)
        e = pd.to_datetime(n.get("drvexpirydate"), errors="coerce")
        if m and e is not pd.NaT and e == e and e.year > 2000:
            under, K, typ, exp = m.group(1), float(m.group(2)), m.group(3), e.strftime("%Y-%m-%d")
    if not (under and exp and K and typ):
        return None
    charges = sum(_num(n.get(k)) for k in CHARGE_KEYS)
    return dict(sid=sid, side=side, qty=qty, px=px, dt=dt.to_pydatetime(), date=dt.date(), under=under,
                expiry=exp, K=float(K), typ=typ, charges=charges)


def parse_all(raw):
    seen, out, skipped = set(), [], 0
    for t in raw:
        n = _norm(t)
        key = (n.get("exchangetradeid"), n.get("orderid"), str(n.get("exchangetime") or n.get("createtime")),
               n.get("tradedquantity"), n.get("tradedprice"), n.get("securityid"))
        if key in seen:
            continue
        seen.add(key)
        p = parse_trade(t)
        if p:
            out.append(p)
        else:
            skipped += 1
    return out, skipped


def fetch_raw(api, start, end):
    out = []
    for page in range(60):
        items = _items(api.get(f"/trades/{start.isoformat()}/{end.isoformat()}/{page}"))
        if not items:
            break
        out.extend(items)
    return out


FLOW_STRONG = re.compile(r"PAYBNK|FUNDS?\s*(ADD|DEPOSIT|WITHDRAW)")
FLOW_WEAK = re.compile(r"FUNDS?\s*(TRANSFER|RECEIV|PAYIN|PAY-IN|PAYOUT|PAY-OUT)|PAY[\s-]?(IN|OUT)\b|"
                       r"\b(UPI|NEFT|IMPS|RTGS)\b|BANK\s*(RECEIPT|PAYMENT)")
NOT_FLOW = re.compile(r"OBLIGATION|BROKERAGE|\bSTT\b|CHARGES|SETTLEMENT|\bFNO\b|F&O|\bBILL\b|\bDP\b|\bAMC\b|"
                      r"INTEREST|PLEDGE|\bMTF\b")


def classify_flow(text, debit, credit):
    """Deposit (+) or withdrawal (-) amount if this ledger line is a fund transfer, else None."""
    t = text.upper()
    amount = credit - debit
    if amount == 0:
        return None
    if FLOW_STRONG.search(t):
        return amount
    if FLOW_WEAK.search(t) and not NOT_FLOW.search(t):
        return amount
    return None


def parse_ledger(raw):
    out = []
    for e in raw:
        n = _norm(e)
        d = pd.to_datetime(n.get("voucherdate"), errors="coerce")
        if d is pd.NaT or d != d:
            continue
        debit, credit, runbal = _num(n.get("debit")), _num(n.get("credit")), _num(n.get("runbal"))
        narr, desc = str(n.get("narration") or ""), str(n.get("voucherdesc") or "")
        out.append(dict(date=d.date(), narration=narr, voucherdesc=desc, debit=debit, credit=credit,
                        runbal=runbal, exchange=str(n.get("exchange") or ""),
                        flow=classify_flow(narr + " " + desc, debit, credit)))
    if len(out) > 1 and out[0]["date"] > out[-1]["date"]:      # newest-first -> oldest-first
        out.reverse()
    return sorted(out, key=lambda x: x["date"])                # stable: keeps order within a day


def fetch_ledger(api, start, end):
    return _items(api.get(f"/ledger?from-date={start.isoformat()}&to-date={end.isoformat()}"))


def prev_trading_day(d):
    d = d - timedelta(days=1)
    while d.weekday() >= 5:
        d -= timedelta(days=1)
    return d


def settled_cutoff():
    """Trades dated before this had settled into the ledger cash balance by the opening of inception day
    (F&O premium settles next day, so the last trading day before inception is still pending)."""
    if SETTINGS["same_day"]:
        return perf.INCEPTION
    return prev_trading_day(perf.INCEPTION)


def contract_split(ts, cutoff):
    """The part of a contract's trades that was already in the ledger cash balance at the opening."""
    S = [t for t in ts if t["date"] < cutoff]
    net = cash = ch = 0
    by = {1: [0, 0.0], -1: [0, 0.0]}
    for t in S:
        net += t["side"] * t["qty"]
        cash += -t["side"] * t["qty"] * t["px"]
        ch += t["charges"]
        by[t["side"]][0] += t["qty"]
        by[t["side"]][1] += t["qty"] * t["px"]
    entry = 0.0
    if net != 0:
        q, v = by[1 if net > 0 else -1]
        entry = v / q if q else 0.0
    return dict(net=net, entry=entry, cash=cash, ch=ch, cost_basis=net * entry)


def cost_basis_open(trades):
    by = defaultdict(list)
    for t in sorted(trades, key=lambda x: x["dt"]):
        by[t["sid"]].append(t)
    cutoff = settled_cutoff()
    return float(sum(contract_split(ts, cutoff)["cost_basis"] for ts in by.values()))


def balance_before(ents, d):
    """Closing ledger balance of the last day before d. Within a day the line whose balance no other line
    starts from is the end of the chain, so the answer does not depend on the order the API returned."""
    before = [e for e in ents if e["date"] < d]
    if not before:
        return 0.0, None, []
    day = [e for e in before if e["date"] == before[-1]["date"]]
    if len(day) == 1:
        return day[0]["runbal"], day[0]["date"], day
    starts = [round(e["runbal"] - e["credit"] + e["debit"], 2) for e in day]
    ends = [e for e in day if round(e["runbal"], 2) not in starts]
    return (ends[0]["runbal"] if len(ends) == 1 else day[-1]["runbal"]), day[0]["date"], day


def carried_in(trades):
    """Option positions open at the opening of inception day, split into what the opening cash already
    reflects (counted at cost) and what had not reached the ledger yet."""
    by = defaultdict(list)
    for t in sorted(trades, key=lambda x: x["dt"]):
        if t["date"] < perf.INCEPTION:
            by[t["sid"]].append(t)
    cutoff = settled_cutoff()
    rows = []
    for sid, ts in by.items():
        net_all = sum(t["side"] * t["qty"] for t in ts)
        if net_all == 0:
            continue
        sp = contract_split(ts, cutoff)
        t0 = ts[0]
        rows.append(dict(contract=f"{t0['under']} {t0['expiry']} {t0['K']:g}{t0['typ']}", net_qty=net_all,
                         last_trade=ts[-1]["date"], counted_qty=sp["net"], entry_price=round(sp["entry"], 2),
                         cost_counted=round(sp["cost_basis"]), not_in_ledger_qty=net_all - sp["net"]))
    return rows


def opening_breakdown():
    ents = LEDGER_STATE["entries"]
    cash, day, dayents = balance_before(ents, perf.INCEPTION)
    rows = carried_in(LEDGER_STATE["trades"])
    cb = sum(r["cost_counted"] for r in rows)
    lines = [e for e in ents if e["date"] < perf.INCEPTION][-8:]
    return dict(cash=cash, cash_date=day, cost_basis=cb, opening=cash + cb, carried=rows, lines=lines,
                settled_before=settled_cutoff(), same_day=SETTINGS["same_day"])


def auto_account():
    """Opening value and dated top-ups/withdrawals read from the Dhan ledger (None if not available yet)."""
    if LEDGER_STATE["ledger_updated"] is None:
        return None
    ents = LEDGER_STATE["entries"]
    cash = balance_before(ents, perf.INCEPTION)[0]
    cb = cost_basis_open(LEDGER_STATE["trades"])
    flows = [(e["date"], e["flow"], e["narration"]) for e in ents if e["flow"] and e["date"] >= perf.INCEPTION]
    return dict(opening=cash + cb, cash=cash, cost_basis=cb, flows=flows)


def run_ledger_worker(api):
    while True:
        try:
            today = datetime.now(scanner.IST).date()
            raw = fetch_raw(api, perf.INCEPTION - timedelta(days=LOOKBACK_DAYS), today)
            try:
                raw += _items(api.get("/trades"))          # today's trade book
            except Exception:
                pass
            trades, skipped = parse_all(raw)
            LEDGER_STATE.update(trades=trades, raw=len(raw), skipped=skipped,
                                updated=datetime.now(scanner.IST), error="")
        except Exception as e:
            LEDGER_STATE["error"] = str(e)[:300]
        try:
            today = datetime.now(scanner.IST).date()
            ents = parse_ledger(fetch_ledger(api, perf.INCEPTION - timedelta(days=LEDGER_LOOKBACK_DAYS), today))
            LEDGER_STATE.update(entries=ents, ledger_updated=datetime.now(scanner.IST), ledger_error="")
        except Exception as e:
            LEDGER_STATE["ledger_error"] = str(e)[:300]
        time.sleep(REFRESH)


# ---------- strategies ----------
def classify(legs):
    sh = [l for l in legs if l["side"] < 0]
    lg = [l for l in legs if l["side"] > 0]
    if not sh:
        return "Long options"
    if not lg:
        if len(sh) == 1:
            return "Short Put" if sh[0]["typ"] == "PE" else "Short Call"
        if len(sh) == 2 and {l["typ"] for l in sh} == {"CE", "PE"}:
            return "Short Strangle"
        return "Other"
    if len(sh) == 1 and len(lg) == 1 and sh[0]["typ"] == lg[0]["typ"]:
        return "Bull Put Spread" if sh[0]["typ"] == "PE" else "Bear Call Spread"
    if len(sh) == 2 and len(lg) == 2:
        return "Iron Condor"
    return "Other"


def est_margin(legs, kind):
    """Rough margin for a strategy when Dhan's real figure is not available (past trades)."""
    shorts = [l["K"] for l in legs if l["side"] < 0] or [l["K"] for l in legs]
    S = float(np.mean(shorts))
    units = max(l["qty"] for l in legs)
    xs = np.array(sorted(set([0.0, S * 3, S * 20] + [l["K"] for l in legs])))
    legs_q = [dict(K=l["K"], typ=l["typ"], side=l["side"], qty=l["qty"], entry=l["entry"]) for l in legs]
    y = scanner.pnl_q(legs_q, xs)
    defined = abs(y[-1] - y[-2]) < 1e-6 and y[0] >= y[1] - 1e-6
    if defined:
        return max(float(-min(y)), scanner.MARGIN_FLOOR_PCT[kind] * S * units)
    mult = 1.1 if sum(1 for l in legs if l["side"] < 0) >= 2 else 1.0
    return scanner.MARGIN_PCT[kind] * S * units * mult


def _close_on(under, d):
    h = scanner.HIST_CACHE.get(under)
    if not h or not h[1] or not h[1].get("dates"):
        return None
    for dd, c in zip(h[1]["dates"], h[1]["closes"]):
        if dd == d:
            return float(c)
    return None


def build_bundles(trades, today, pos_bundles):
    now_map, margin_map = {}, {}
    for b in pos_bundles:
        if b.get("error"):
            continue
        margin_map[(b["underlying"], b["expiry"])] = b.get("margin_rs")
        for l in b.get("legs_detail", []):
            now_map[l["sid"]] = l["now"]
    by = defaultdict(list)
    for t in sorted(trades, key=lambda x: x["dt"]):
        by[t["sid"]].append(t)

    cutoff = settled_cutoff()
    contracts, worthless, unpriced = [], 0, 0
    for sid, ts in by.items():
        sp = contract_split(ts, cutoff)
        net, cash, ch, last_flat, maxabs = 0, 0.0, 0.0, None, 0
        side0, eq, ev = ts[0]["side"], 0, 0.0
        for t in ts:
            net += t["side"] * t["qty"]
            cash += -t["side"] * t["qty"] * t["px"]
            ch += t["charges"]
            maxabs = max(maxabs, abs(net))
            if t["side"] == side0:
                eq += t["qty"]
                ev += t["qty"] * t["px"]
            if net == 0:
                last_flat = t["date"]
        t0 = ts[0]
        c = dict(sid=sid, under=t0["under"], expiry=t0["expiry"], K=t0["K"], typ=t0["typ"], side=side0,
                 qty=maxabs, entry=(ev / eq if eq else t0["px"]), net=net, cash=cash, charges=ch,
                 open_date=t0["date"])
        exp_d = date.fromisoformat(t0["expiry"])
        base = -sp["cash"] - sp["cost_basis"] - (-sp["ch"])     # removes what the opening value already holds
        if net == 0:
            c.update(status="closed", close_date=last_flat or ts[-1]["date"], pnl=cash - ch + base)
        elif exp_d < today:
            S = _close_on(t0["under"], exp_d)
            if S is None:
                intr, worthless = 0.0, worthless + 1
            else:
                intr = max(S - t0["K"], 0) if t0["typ"] == "CE" else max(t0["K"] - S, 0)
            c.update(status="expired", close_date=exp_d, pnl=cash + net * intr - ch + base)
        else:
            now = now_map.get(sid)
            if now is None:
                now, unpriced = c["entry"], unpriced + 1
            c.update(status="open", close_date=None, pnl=cash + net * now - ch + base)
        contracts.append(c)

    groups = defaultdict(list)
    for c in contracts:
        groups[(c["under"], c["expiry"])].append(c)
    bundles = []
    for (under, exp), cs in groups.items():
        done = all(c["status"] != "open" for c in cs)
        legs = [dict(K=c["K"], typ=c["typ"], side=c["side"], qty=c["qty"], entry=c["entry"]) for c in cs]
        kind = "Index" if under in scanner.INDICES else "Stock"
        real = margin_map.get((under, exp)) if not done else None
        if real == real and real:
            m, basis = float(real), "Dhan"
        else:
            m, basis = est_margin(legs, kind), "est"
        od = min(c["open_date"] for c in cs)
        bundles.append(dict(under=under, expiry=exp, strategy=classify(legs), kind=kind,
                            status="closed" if done else "open", open_date=od,
                            close_date=(max(c["close_date"] for c in cs) if done else None),
                            pnl=float(sum(c["pnl"] for c in cs)), margin=m, basis=basis,
                            legacy=od < perf.INCEPTION, n_contracts=len(cs)))
    return bundles, dict(worthless=worthless, unpriced=unpriced, contracts=len(contracts))


# ---------- the analysis ----------
GROUPS = {"Underlying": lambda b: b["under"], "Strategy": lambda b: b["strategy"],
          "Expiry": lambda b: b["expiry"], "Index vs Stock": lambda b: b["kind"]}


def analyse(start, end, group="Underlying", temp_capital=0.0, override_value=0.0, now=None):
    now = now or datetime.now(scanner.IST)
    today = now.date()
    if LEDGER_STATE["updated"] is None:
        return dict(status="noledger", error=LEDGER_STATE["error"] or LEDGER_STATE["ledger_error"])
    rs = perf.resolve(temp_capital, today)
    if rs is None:
        return dict(status="setup", error=LEDGER_STATE["ledger_error"])
    opening = rs["opening"]
    flows = [(d, a) for d, a, _, _ in rs["flows"]]

    start, end = max(start, perf.INCEPTION), min(end, today)
    if start > end:
        start = end
    bundles, meta = build_bundles(LEDGER_STATE["trades"], today, scanner.POS_STATE.get("bundles", []))
    # bundles that closed before inception are not part of this performance
    bundles = [b for b in bundles if b["status"] == "open" or b["close_date"] >= perf.INCEPTION]

    later = flows
    closed = [b for b in bundles if b["status"] == "closed"]
    opens = [b for b in bundles if b["status"] == "open"]
    v_start = (opening + sum(a for d, a in later if d < start)
               + sum(b["pnl"] for b in closed if b["close_date"] < start))
    in_flows = [(d, a) for d, a in later if start <= d <= end]
    realized_in = [b for b in closed if start <= b["close_date"] <= end]
    realized = float(sum(b["pnl"] for b in realized_in))
    unreal = float(sum(b["pnl"] for b in opens)) if end == today else 0.0
    v_end = v_start + sum(a for _, a in in_flows) + realized + unreal
    if override_value and override_value > 0 and end == today:
        v_end = float(override_value)
    abs_rs = v_end - v_start - sum(a for _, a in in_flows)
    abs_pct = abs_rs / v_start * 100.0 if v_start > 0 else float("nan")
    irr = perf.xirr([(start, -v_start)] + [(d, -a) for d, a in in_flows] + [(end, v_end)]) if v_start > 0 else None
    open_pnl_all = float(sum(b["pnl"] for b in opens))

    # equity curve
    days = pd.date_range(start, end, freq="D")
    rows, cum = [], 0.0
    for d in days:
        d0 = d.date()
        dp = sum(b["pnl"] for b in realized_in if b["close_date"] == d0)
        fl = sum(a for dd, a in in_flows if dd == d0)
        cum += dp + fl
        val = v_start + cum + (unreal if d0 == end else 0.0)
        rows.append(dict(date=d0, value=val, daily_pnl=dp + (unreal if d0 == end else 0.0)))
    curve = pd.DataFrame(rows)

    # contributors
    keyf = GROUPS.get(group, GROUPS["Underlying"])
    period_days = max((end - start).days + 1, 1)
    counted = realized_in + (opens if end == today else [])
    agg = defaultdict(lambda: dict(pnl=0.0, n=0, wins=0, capdays=0.0, held=0.0, flows=[]))
    brows = []
    for b in counted:
        d0 = max(b["open_date"], start)
        d1 = b["close_date"] if b["status"] == "closed" else end
        if d1 <= d0:
            d1 = d0 + timedelta(days=1)
        held = max((d1 - d0).days, 1)
        a = agg[keyf(b)]
        a["pnl"] += b["pnl"]
        a["n"] += 1
        a["wins"] += 1 if b["pnl"] > 0 else 0
        a["capdays"] += b["margin"] * held
        a["held"] += held
        a["flows"] += [(d0, -b["margin"]), (d1, b["margin"] + b["pnl"])]
        ret = b["pnl"] / b["margin"] * 100 if b["margin"] > 0 else float("nan")
        brows.append(dict(group_key=keyf(b), underlying=b["under"], expiry=b["expiry"], strategy=b["strategy"],
                          status=b["status"], opened=b["open_date"], closed=b["close_date"], days_held=held,
                          pnl=round(b["pnl"]), margin=round(b["margin"]), margin_basis=b["basis"],
                          return_on_margin_pct=round(ret, 2),
                          annualised_pct=round(ret * 365 / held, 0) if ret == ret else float("nan"),
                          legacy=b["legacy"]))
    crows = []
    for k, a in agg.items():
        avg_cap = a["capdays"] / period_days
        own = a["pnl"] / avg_cap * 100 if avg_cap > 0 else float("nan")
        ir = perf.xirr(a["flows"])
        crows.append(dict(contributor=k, pnl=round(a["pnl"]),
                          contribution_pct=round(a["pnl"] / v_start * 100, 2) if v_start > 0 else float("nan"),
                          avg_capital=round(avg_cap), own_return_pct=round(own, 2) if own == own else float("nan"),
                          own_irr_pct=round(ir * 100, 1) if ir is not None else float("nan"),
                          strategies=a["n"], win_rate_pct=round(a["wins"] / a["n"] * 100, 0),
                          avg_days_held=round(a["held"] / a["n"], 1)))
    contributors = pd.DataFrame(crows).sort_values("pnl", ascending=False) if crows else pd.DataFrame()
    bund_df = pd.DataFrame(brows)

    notes = []
    legacy_n = sum(1 for b in counted if b["legacy"])
    if legacy_n:
        notes.append(f"{legacy_n} strateg{'y was' if legacy_n == 1 else 'ies were'} already open at inception: they are "
                     "carried in the opening value at cost, so only the profit after inception is counted.")
    if meta["worthless"]:
        notes.append(f"{meta['worthless']} expired contract(s) had no underlying price available and were treated "
                     "as expiring worthless.")
    if meta["unpriced"]:
        notes.append(f"{meta['unpriced']} open contract(s) had no live price yet and are carried at entry price.")
    if any(b["basis"] == "est" for b in counted):
        notes.append("Capital for past strategies is a rough margin estimate (Dhan only gives real margin for "
                     "positions that are open now). Returns on capital and IRR per contributor are therefore estimates.")
    if end != today and opens:
        notes.append("Strategies still open are excluded because their value on an earlier date is not available.")
    if (end - start).days < 90:
        notes.append(f"IRR is annualised from only {(end - start).days + 1} day(s): treat it with caution.")

    headline = dict(status="ok", value=v_end, opening=opening, invested=opening, abs_rs=abs_rs, abs_pct=abs_pct,
                    irr_pct=(irr * 100.0 if irr is not None else float("nan")), open_pnl=open_pnl_all,
                    n_pos=len(opens), liability=0.0, adjust=0.0, days=(today - perf.INCEPTION).days,
                    n_flows=1 + len(flows), flows_net=float(sum(a for _, a in flows)), opening_src=rs["opening_src"],
                    src="trade ledger", detail={},
                    updated=now.strftime("%H:%M:%S"))
    ft = pd.DataFrame([dict(date=d, amount=a, kind="Top-up" if a > 0 else "Withdrawal", source=src, note=note)
                       for d, a, note, src in rs["flows"]])
    return dict(status="ok", headline=headline, start=start, end=end, v_start=v_start, v_end=v_end,
                opening=opening, opening_src=rs["opening_src"], flows_table=ft, auto=rs["auto"],
                realized=realized, unrealized=unreal, curve=curve, contributors=contributors,
                bundles=bund_df, notes=notes, n_bundles=len(counted),
                win_rate=(sum(1 for b in counted if b["pnl"] > 0) / len(counted) * 100 if counted else float("nan")))


def headline(temp_capital=0.0, override_value=0.0, now=None):
    """Same numbers as the Performance page's default view (inception -> today), for the top banner."""
    now = now or datetime.now(scanner.IST)
    r = analyse(perf.INCEPTION, now.date(), "Underlying", temp_capital, override_value, now)
    return r["headline"] if r["status"] == "ok" else r
