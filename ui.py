"""ui.py - shared look and feel: styling, KPI cards, charts, payoff diagram, trade explorer."""
import html
import re

import altair as alt
import numpy as np
import pandas as pd
import streamlit as st
from streamlit_autorefresh import st_autorefresh

CSS = """
<style>
@import url('https://fonts.googleapis.com/css2?family=Orbitron:wght@600;800&family=Space+Grotesk:wght@400;500;600;700&display=swap');

.stApp {
  font-family: 'Space Grotesk', 'Inter', system-ui, sans-serif;
  background:
    radial-gradient(1100px 560px at 8% -8%, rgba(0,229,255,.13), transparent 60%),
    radial-gradient(900px 520px at 100% 0%, rgba(168,85,247,.15), transparent 55%),
    radial-gradient(800px 500px at 50% 120%, rgba(34,211,160,.08), transparent 60%),
    #070b14;
}
.stApp::before {
  content: ""; position: fixed; inset: 0; pointer-events: none; z-index: 0;
  background-image: linear-gradient(rgba(255,255,255,.022) 1px, transparent 1px),
                    linear-gradient(90deg, rgba(255,255,255,.022) 1px, transparent 1px);
  background-size: 44px 44px;
  -webkit-mask-image: radial-gradient(circle at 50% 0%, #000 0%, transparent 78%);
          mask-image: radial-gradient(circle at 50% 0%, #000 0%, transparent 78%);
}
header[data-testid="stHeader"] {background: transparent;}
.block-container {padding-top: 1.1rem; padding-bottom: 3rem; max-width: 1600px;}
.stApp h1, .stApp h2, .stApp h3, .stApp h4 {font-family: 'Space Grotesk', sans-serif !important; letter-spacing: -0.01em;}
.stApp h2, .stApp h3 {font-weight: 700 !important;}

/* ---- hero banner ---- */
.hero {display: flex; align-items: center; gap: 16px; padding: 16px 22px; margin: 4px 0 14px 0;
  border-radius: 20px; border: 1px solid transparent;
  background: linear-gradient(#0a1122, #0a1122) padding-box,
              linear-gradient(120deg, #00e5ff, #a855f7, #22d3a0, #00e5ff) border-box;
  background-size: 100% 100%, 300% 300%; animation: sweep 9s linear infinite;
  box-shadow: 0 0 46px rgba(0,229,255,.12), 0 0 90px rgba(168,85,247,.08);}
.hero .ic {font-size: 2rem; filter: drop-shadow(0 0 10px rgba(0,229,255,.6));}
.hero .t {font-family: 'Orbitron', sans-serif; font-weight: 800; font-size: 1.45rem; letter-spacing: .06em;
  text-transform: uppercase; background: linear-gradient(90deg, #00e5ff, #a855f7 70%);
  -webkit-background-clip: text; background-clip: text; color: transparent;}
.hero .s {font-size: .86rem; opacity: .7; margin-top: 2px;}
.hero .live {margin-left: auto; font-size: .72rem; letter-spacing: .16em; color: #22d3a0; white-space: nowrap;}
.dot {display: inline-block; width: 8px; height: 8px; border-radius: 50%; background: #22d3a0; margin-right: 7px;
  box-shadow: 0 0 10px #22d3a0; animation: pulse 1.6s ease-in-out infinite;}
@keyframes pulse {0%,100% {opacity: 1; transform: scale(1);} 50% {opacity: .35; transform: scale(.7);}}
@keyframes sweep {0% {background-position: 0 0, 0% 50%;} 100% {background-position: 0 0, 300% 50%;}}

/* ---- performance strip ---- */
.perf-label {font-size: .68rem; letter-spacing: .2em; text-transform: uppercase; opacity: .55; margin: 2px 0 6px 2px;}
.perf-label b {color: #00e5ff; opacity: 1;}

/* ---- KPI cards ---- */
.kpi {position: relative; overflow: hidden; border-radius: 16px; padding: 13px 16px; margin-bottom: 8px;
  background: linear-gradient(160deg, rgba(255,255,255,.07), rgba(255,255,255,.015));
  border: 1px solid rgba(0,229,255,.17); backdrop-filter: blur(10px); -webkit-backdrop-filter: blur(10px);
  box-shadow: 0 10px 30px rgba(0,0,0,.35), inset 0 0 0 1px rgba(255,255,255,.02);
  transition: transform .18s ease, box-shadow .18s ease, border-color .18s ease;}
.kpi::before {content: ""; position: absolute; left: 0; top: 0; right: 0; height: 2px;
  background: linear-gradient(90deg, #00e5ff, #a855f7); opacity: .85;}
.kpi:hover {transform: translateY(-2px); border-color: rgba(0,229,255,.5);
  box-shadow: 0 14px 38px rgba(0,229,255,.16), inset 0 0 0 1px rgba(255,255,255,.03);}
.kpi .l {font-size: .66rem; text-transform: uppercase; letter-spacing: .12em; opacity: .62;}
.kpi .v {font-size: 1.5rem; font-weight: 700; line-height: 1.3; letter-spacing: -.01em;
  background: linear-gradient(90deg, #e6edf7, #9fe9ff); -webkit-background-clip: text; background-clip: text; color: transparent;}
.kpi .s {font-size: .72rem; opacity: .58;}
.kpi.good::before {background: linear-gradient(90deg, #22d3a0, #00e5ff);}
.kpi.good .v {background: linear-gradient(90deg, #22d3a0, #7dffe0); -webkit-background-clip: text; background-clip: text;}
.kpi.good {border-color: rgba(34,211,160,.4);}
.kpi.warn::before {background: linear-gradient(90deg, #f59e0b, #ffd166);}
.kpi.warn .v {background: linear-gradient(90deg, #f59e0b, #ffd166); -webkit-background-clip: text; background-clip: text;}
.kpi.warn {border-color: rgba(245,158,11,.4);}
.kpi.bad::before {background: linear-gradient(90deg, #ff4d6d, #ff8fa3);}
.kpi.bad .v {background: linear-gradient(90deg, #ff4d6d, #ff9db0); -webkit-background-clip: text; background-clip: text;}
.kpi.bad {border-color: rgba(255,77,109,.4);}
.kpi.big .v {font-size: 1.85rem; font-family: 'Orbitron', 'Space Grotesk', sans-serif; letter-spacing: .02em;}

/* ---- chips ---- */
.chip {display: inline-block; padding: 3px 12px; border-radius: 999px; font-size: .73rem; margin: 0 6px 7px 0;
  background: rgba(255,255,255,.045); border: 1px solid rgba(255,255,255,.13); letter-spacing: .02em;}
.chip.ok {background: rgba(34,211,160,.12); border-color: rgba(34,211,160,.5); color: #7dffe0; box-shadow: 0 0 12px rgba(34,211,160,.15);}
.chip.warn {background: rgba(245,158,11,.12); border-color: rgba(245,158,11,.5); color: #ffd166;}
.chip.bad {background: rgba(255,77,109,.12); border-color: rgba(255,77,109,.5); color: #ff9db0;}

/* ---- sidebar, tabs, buttons, tables ---- */
section[data-testid="stSidebar"] {background: linear-gradient(180deg, #0a1122 0%, #080d19 100%);
  border-right: 1px solid rgba(0,229,255,.14);}
.stTabs [data-baseweb="tab-list"] {gap: 6px; border-bottom: 1px solid rgba(255,255,255,.08);}
.stTabs [data-baseweb="tab"] {font-weight: 650; border-radius: 12px 12px 0 0; padding: 8px 18px;}
.stTabs [aria-selected="true"] {background: linear-gradient(180deg, rgba(0,229,255,.18), transparent); color: #00e5ff !important;}
.stButton > button, .stDownloadButton > button {border-radius: 12px; font-weight: 600; color: #e6edf7;
  background: linear-gradient(135deg, rgba(0,229,255,.16), rgba(168,85,247,.16));
  border: 1px solid rgba(0,229,255,.38); transition: all .18s ease;}
.stButton > button:hover, .stDownloadButton > button:hover {border-color: #00e5ff; box-shadow: 0 0 22px rgba(0,229,255,.3); transform: translateY(-1px);}
[data-testid="stDataFrame"] {border: 1px solid rgba(0,229,255,.18); border-radius: 16px; overflow: hidden;
  box-shadow: 0 0 34px rgba(0,229,255,.07);}
[data-testid="stExpander"] {border: 1px solid rgba(255,255,255,.09); border-radius: 14px; background: rgba(255,255,255,.02);}
[data-testid="stVerticalBlockBorderWrapper"] {border-radius: 18px;}
div[data-testid="stProgress"] div[role="progressbar"] > div, .stProgress > div > div > div > div {
  background-image: linear-gradient(90deg, #00e5ff, #22d3a0) !important;}
.stCodeBlock, [data-testid="stCode"] {border-radius: 14px; border: 1px solid rgba(168,85,247,.28);}
hr {border-color: rgba(255,255,255,.08) !important;}
::-webkit-scrollbar {width: 8px; height: 8px;}
::-webkit-scrollbar-thumb {background: rgba(0,229,255,.28); border-radius: 8px;}
</style>
"""


# ---------- small helpers ----------
def ok(v):
    return v is not None and v == v


def inr(x):
    """Rupees with Indian digit grouping."""
    if not ok(x):
        return "-"
    n = int(round(abs(float(x))))
    s = str(n)
    if len(s) > 3:
        head, tail = s[:-3], s[-3:]
        head = re.sub(r"(\d)(?=(\d\d)+$)", r"\1,", head)
        s = head + "," + tail
    return ("-" if x < 0 else "") + "Rs " + s


def pct(x, d=1):
    return "-" if not ok(x) else f"{float(x):.{d}f}%"


def setup_chrome():
    """CSS plus the global auto-refresh control (call once, from the router file)."""
    st.markdown(CSS, unsafe_allow_html=True)
    with st.sidebar:
        auto = st.toggle("Auto-refresh", value=True, key="auto_refresh")
        secs = st.select_slider("Refresh every (seconds)", options=[15, 30, 60, 120], value=30,
                                key="refresh_secs", disabled=not auto)
        st.divider()
    if auto:
        st_autorefresh(interval=int(secs) * 1000, key="global_refresh")


def hero(title, subtitle, icon=""):
    st.markdown(
        f'<div class="hero"><div class="ic">{html.escape(icon)}</div>'
        f'<div><div class="t">{html.escape(title)}</div><div class="s">{html.escape(subtitle)}</div></div>'
        f'<div class="live"><span class="dot"></span>LIVE</div></div>', unsafe_allow_html=True)


def performance_banner():
    """Live absolute return and IRR since inception, shown at the top of every page."""
    import perf
    with st.sidebar:
        with st.expander("Performance setup"):
            st.caption("The opening value and your top-ups and withdrawals are read automatically from Dhan's ledger. "
                       "Only use these boxes to override them.")
            temp = st.number_input(f"Opening value override on {perf.INCEPTION.strftime('%d %b %Y')} (Rs, 0 = automatic)",
                                   0, 1_000_000_000, 0, 10_000, key="perf_temp_capital",
                                   help="Optional. Leave 0 to use the value read from Dhan's ledger.")
            same = st.checkbox("Trades reach the ledger cash on the trade date", False, key="perf_same_day",
                               help="Default assumes F&O premium settles into the ledger the next day. Tick this if your "
                                    "ledger posts trades the same day. It changes the opening value.")
            over = st.number_input("Account value override (Rs, 0 = use Dhan)", 0, 1_000_000_000, 0, 10_000,
                                   key="perf_override",
                                   help="Use this if the Dhan-based value does not match the Dhan app.")
    import ledger
    ledger.SETTINGS["same_day"] = bool(same)
    res = perf.compute(temp_capital=float(temp or 0), override_value=float(over or 0))
    since = perf.INCEPTION.strftime("%d %b %Y")
    if res["status"] == "setup":
        st.markdown(f'<div class="perf-label"><b>PORTFOLIO</b> &nbsp;since {since}</div>', unsafe_allow_html=True)
        chips([(f"Could not read your opening value from Dhan's ledger yet (needs a positive cash balance before {since}). "
                "Wait for the first refresh, or type an override in the sidebar > Performance setup", "warn")])
        return
    if res["status"] == "nofunds":
        st.markdown(f'<div class="perf-label"><b>PORTFOLIO</b> &nbsp;since {since}</div>', unsafe_allow_html=True)
        chips([("Waiting for Dhan fund data" + (f" ({res['error']})" if res.get("error") else "")
                + " - or enter an account value override in the sidebar", "warn")])
        return
    sg = lambda x, f: ("+" if x >= 0 else "-") + f(abs(x))
    tone = "good" if res["abs_rs"] >= 0 else "bad"
    st.markdown(
        f'<div class="perf-label"><b>PORTFOLIO</b> &nbsp;since {since} &nbsp;|&nbsp; day {res["days"]} '
        f'&nbsp;|&nbsp; live {res["updated"]} &nbsp;|&nbsp; value from {res["src"]} &nbsp;|&nbsp; '
        f'opening: {res.get("opening_src", "")}</div>', unsafe_allow_html=True)
    kpi_row([
        ("Absolute return", sg(res["abs_pct"], lambda v: f"{v:.2f}%") if ok(res["abs_pct"]) else "-",
         sg(res["abs_rs"], inr), tone, "big"),
        ("IRR (annualised)", sg(res["irr_pct"], lambda v: f"{v:.1f}%") if ok(res["irr_pct"]) else "-",
         (f"annualised from only {res['days']} days: treat with caution" if res["days"] < 90 else "money-weighted (XIRR)"),
         tone, "big"),
        ("Account value", inr(res["value"]),
         (f"opening {inr(res['opening'])} + top-ups {inr(res['flows_net'])} + profit {inr(res['abs_rs'])}"
          if ok(res.get("flows_net")) else "live, open trades marked to market"), "", ""),
        ("Starting value", inr(res["opening"]),
         f"fixed, opening {since}" + (f" + {res['n_flows'] - 1} top-up/withdrawal(s)" if res["n_flows"] > 1 else ""), "", ""),
        ("Open P&L", inr(res["open_pnl"]), f"{res['n_pos']} open strategies",
         "good" if res["open_pnl"] > 0 else ("bad" if res["open_pnl"] < 0 else ""), ""),
    ])


def chips(items):
    """items: list of (text, tone) with tone in '', 'ok', 'warn', 'bad'."""
    st.markdown("".join(f'<span class="chip {t}">{html.escape(str(x))}</span>' for x, t in items),
                unsafe_allow_html=True)


def kpi_row(items):
    """items: list of (label, value, sub, tone)."""
    cols = st.columns(len(items))
    for c, item in zip(cols, items):
        label, value, sub, tone = item[:4]
        extra = item[4] if len(item) > 4 else ""
        c.markdown(
            f'<div class="kpi {tone or ""} {extra}"><div class="l">{html.escape(str(label))}</div>'
            f'<div class="v">{html.escape(str(value))}</div>'
            f'<div class="s">{html.escape(str(sub or ""))}</div></div>', unsafe_allow_html=True)


STRATS = ["Bull Put Spread", "Bear Call Spread", "Iron Condor", "Short Strangle", "Short Put", "Short Call"]
NEON = ["#00e5ff", "#a855f7", "#22d3a0", "#f59e0b", "#ff4d8d", "#60a5fa"]


def _strat_color(legend=True):
    return alt.Color("strategy:N", scale=alt.Scale(domain=STRATS, range=NEON),
                     legend=alt.Legend(title=None, orient="bottom") if legend else None)


def style_chart(ch):
    try:
        return (ch.configure_view(strokeWidth=0)
                  .configure_axis(gridOpacity=0.12, labelFontSize=11, titleFontSize=12)
                  .configure_legend(labelFontSize=11))
    except Exception:
        return ch


def show_chart(chart):
    chart = style_chart(chart)
    try:
        st.altair_chart(chart, use_container_width=True)
    except TypeError:
        st.altair_chart(chart)


# ---------- presets ----------
PRESETS = {
    "Conservative": dict(min_pop=95, min_ret=0.5, min_sigma=1.5, defined_only=True, max_spread=8,
                         min_oi=5000, hide_events=True, hide_exposed=True, only_real=True),
    "Balanced": dict(min_pop=92, min_ret=1.0, min_sigma=1.2, defined_only=False, max_spread=10,
                     min_oi=1000, hide_events=True, hide_exposed=False, only_real=True),
    "Aggressive": dict(min_pop=88, min_ret=2.0, min_sigma=1.0, defined_only=False, max_spread=15,
                       min_oi=500, hide_events=True, hide_exposed=False, only_real=False),
}


def apply_preset(prefix):
    """Callback: copy a preset's values into this page's (prefixed) widget keys."""
    p = PRESETS.get(st.session_state.get(prefix + "preset"))
    if p:
        for k, v in p.items():
            st.session_state[prefix + k] = v


# ---------- trade legs, payoff and ticket ----------
def parse_legs(row):
    legs = re.findall(r"(Sell|Buy) ([\d.]+)(CE|PE)", str(row["legs"]))
    prices = [float(x) for x in str(row.get("prices", "")).split(",") if x]
    out = []
    for i, (sd, k, t) in enumerate(legs):
        out.append(dict(side=-1 if sd == "Sell" else 1, K=float(k), typ=t,
                        price=prices[i] if i < len(prices) else 0.0))
    return out


def payoff_df(row):
    legs = parse_legs(row)
    lot = int(row.get("lot") or 1)
    S = float(row["spot"])
    ks = [l["K"] for l in legs] or [S]
    lo = min([S * 0.85] + [k * 0.97 for k in ks])
    hi = max([S * 1.15] + [k * 1.03 for k in ks])
    xs = np.linspace(lo, hi, 400)
    y = np.zeros_like(xs)
    for l in legs:
        intr = np.maximum(xs - l["K"], 0) if l["typ"] == "CE" else np.maximum(l["K"] - xs, 0)
        y += l["side"] * (intr - l["price"]) * lot
    return pd.DataFrame(dict(spot=xs, pnl=y, gain=np.maximum(y, 0), loss=np.minimum(y, 0))), legs


def _crossings(xs, y):
    out = []
    for i in range(len(xs) - 1):
        if (y[i] > 0 and y[i + 1] <= 0) or (y[i] <= 0 and y[i + 1] > 0):
            out.append(float(xs[i] + (0 - y[i]) * (xs[i + 1] - xs[i]) / (y[i + 1] - y[i])))
    return out


def payoff_chart(row):
    d, legs = payoff_df(row)
    S = float(row["spot"])
    marks = [dict(spot=S, label="Spot")]
    for b in _crossings(d.spot.values, d.pnl.values):
        marks.append(dict(spot=b, label="Breakeven"))
    for k in ("stop_spot_dn", "stop_spot_up"):
        v = row.get(k)
        if ok(v):
            marks.append(dict(spot=float(v), label="Stop alert level"))
    m = pd.DataFrame(marks)
    xax = alt.X("spot:Q", title="Price at expiry", scale=alt.Scale(zero=False))
    ytitle = "Profit / loss per lot (Rs)"
    base = alt.Chart(d).encode(x=xax)
    gain = base.mark_area(opacity=0.35, color="#22d3a0").encode(y=alt.Y("gain:Q", title=ytitle))
    loss = base.mark_area(opacity=0.35, color="#ff4d6d").encode(y=alt.Y("loss:Q", title=ytitle))
    line = base.mark_line(color="#00e5ff", strokeWidth=2.5).encode(
        y=alt.Y("pnl:Q", title=ytitle),
        tooltip=[alt.Tooltip("spot:Q", format=".2f", title="Price"),
                 alt.Tooltip("pnl:Q", format=",.0f", title="P&L (Rs)")])
    rules = alt.Chart(m).mark_rule(strokeDash=[5, 3], strokeWidth=2).encode(
        x=alt.X("spot:Q", title="Price at expiry", scale=alt.Scale(zero=False)),
        color=alt.Color("label:N", legend=alt.Legend(title=None, orient="bottom"),
                        scale=alt.Scale(domain=["Spot", "Breakeven", "Stop alert level"],
                                        range=["#60a5fa", "#f59e0b", "#ff4d6d"])),
        tooltip=[alt.Tooltip("label:N", title=""), alt.Tooltip("spot:Q", format=".2f", title="Price")])
    return alt.layer(gain, loss, line, rules).properties(height=330).interactive()


def ticket_text(row):
    legs = parse_legs(row)
    lot = int(row.get("lot") or 1)
    lines = [f"{row['strategy']} | {row['underlying']} | expiry {row['expiry']} | 1 lot = {lot} units", ""]
    for l in sorted(legs, key=lambda x: -x["side"]):          # buy (hedge) legs first
        lines.append(f"{'BUY ' if l['side'] > 0 else 'SELL'} {l['K']:g} {l['typ']}  x{lot}  @ about {l['price']:.2f}")
    lines += ["", f"Credit about {inr(row['profit_rs'])} | margin about {inr(row['margin_rs'])} ({row['margin_src']})"]
    if ok(row.get("exit_target")):
        lines.append(f"Profit target: buy back near {row['exit_target']:.2f} per share (about half the credit)")
    if ok(row.get("exit_stop")):
        lines.append(f"Stop: buy back near {row['exit_stop']:.2f} per share (loss about {inr(row.get('stop_loss_rs'))})")
    lv = []
    if ok(row.get("stop_spot_dn")):
        lv.append(f"below {row['stop_spot_dn']:.2f}")
    if ok(row.get("stop_spot_up")):
        lv.append(f"above {row['stop_spot_up']:.2f}")
    if lv:
        lines.append("Alert on the underlying: " + " or ".join(lv))
    return "\n".join(lines)


# ---------- table config ----------
def _cfg(cols):
    C = st.column_config
    cfg = {
        "underlying": C.TextColumn("Stock", width="small"),
        "expiry": C.TextColumn("Expiry", width="small"),
        "dte": C.NumberColumn("Days", format="%.0f", width="small"),
        "strategy": C.TextColumn("Strategy"),
        "legs": C.TextColumn("Legs", width="large"),
        "spot": C.NumberColumn("Spot", format="%.2f"),
        "pop_pct": C.ProgressColumn("POP %", min_value=80, max_value=100, format="%.1f"),
        "pop_rv_pct": C.NumberColumn("POP realized %", format="%.1f"),
        "hist_hit_pct": C.NumberColumn("Hist hit %", format="%.0f"),
        "profit_rs": C.NumberColumn("Profit Rs", format="%d"),
        "margin_rs": C.NumberColumn("Margin Rs", format="%d"),
        "margin_src": C.TextColumn("Margin src", width="small"),
        "ret_pct": C.NumberColumn("Return %", format="%.2f"),
        "ret_annual_pct": C.NumberColumn("Annualised %", format="%.0f"),
        "ret_per_day": C.NumberColumn("Return/day %", format="%.3f"),
        "reward_risk": C.NumberColumn("Reward:risk", format="%.2f"),
        "be_sigma": C.NumberColumn("Cushion (sigma)", format="%.2f"),
        "be_dist_pct": C.NumberColumn("Cushion %", format="%.1f"),
        "stop_loss_rs": C.NumberColumn("Loss at stop Rs", format="%d"),
        "max_loss": C.NumberColumn("Max loss Rs", format="%d"),
        "shock_pct": C.NumberColumn("Shock %", format="%.1f"),
        "iv_vs_base": C.NumberColumn("IV vs normal", format="%.2f"),
    }
    return {k: v for k, v in cfg.items() if k in cols}


def _table(view, key, cfg=None):
    cfg = cfg if cfg is not None else _cfg(view.columns)
    try:
        ev = st.dataframe(view, column_config=cfg, hide_index=True, use_container_width=True,
                          on_select="rerun", selection_mode="single-row", key=key + "_tbl")
    except TypeError:
        st.dataframe(view, column_config=cfg, hide_index=True, use_container_width=True)
        return None
    try:
        rows = list(ev.selection.rows)
    except AttributeError:
        rows = list((ev or {}).get("selection", {}).get("rows", []))
    return rows[0] if rows else None


# ---------- performance charts ----------
def equity_chart(curve):
    d = curve.copy()
    d["date"] = pd.to_datetime(d["date"])
    area = alt.Chart(d).mark_area(opacity=0.22, color="#00e5ff", line={"color": "#00e5ff", "strokeWidth": 2.5}).encode(
        x=alt.X("date:T", title=None),
        y=alt.Y("value:Q", title="Account value (Rs)", scale=alt.Scale(zero=False)),
        tooltip=[alt.Tooltip("date:T", title="Date"), alt.Tooltip("value:Q", format=",.0f", title="Value (Rs)"),
                 alt.Tooltip("daily_pnl:Q", format=",.0f", title="Day P&L (Rs)")])
    pts = alt.Chart(d).mark_point(color="#00e5ff", size=45, filled=True).encode(x="date:T", y="value:Q")
    return alt.layer(area, pts).properties(height=300).interactive()


def daily_bars(curve):
    d = curve.copy()
    d["date"] = pd.to_datetime(d["date"])
    return alt.Chart(d).mark_bar(cornerRadiusTopLeft=3, cornerRadiusTopRight=3).encode(
        x=alt.X("date:T", title=None), y=alt.Y("daily_pnl:Q", title="Profit recognised that day (Rs)"),
        color=alt.condition("datum.daily_pnl >= 0", alt.value("#22d3a0"), alt.value("#ff4d6d")),
        tooltip=[alt.Tooltip("date:T", title="Date"), alt.Tooltip("daily_pnl:Q", format=",.0f", title="Rs")]
    ).properties(height=220)


def contributor_bars(df):
    d = df[["contributor", "pnl"]].copy()
    return alt.Chart(d).mark_bar(cornerRadiusTopRight=4, cornerRadiusBottomRight=4).encode(
        y=alt.Y("contributor:N", sort="-x", title=None), x=alt.X("pnl:Q", title="P&L (Rs)"),
        color=alt.condition("datum.pnl >= 0", alt.value("#22d3a0"), alt.value("#ff4d6d")),
        tooltip=[alt.Tooltip("contributor:N", title=""), alt.Tooltip("pnl:Q", format=",.0f", title="P&L (Rs)")]
    ).properties(height=max(120, 34 * len(d)))


# ---------- trade detail ----------
def trade_detail(row):
    r = dict(row)
    st.markdown(f"### {r['underlying']} - {r['strategy']} - {r['expiry']} ({r['dte']:.0f} days)")
    pop_tone = "good" if r["pop_pct"] >= 95 else ("warn" if r["pop_pct"] < 90 else "")
    defined = ok(r.get("max_loss"))
    kpi_row([
        ("Probability of profit", pct(r["pop_pct"]), f"at realized vol: {pct(r.get('pop_rv_pct'))}", pop_tone),
        ("Return on margin", pct(r["ret_pct"], 2), f"{pct(r['ret_annual_pct'], 0)} annualised", "good" if r["ret_annual_pct"] >= 18 else ""),
        ("Margin", inr(r["margin_rs"]), "real (Dhan)" if r["margin_src"] == "Dhan" else "estimate only", "" if r["margin_src"] == "Dhan" else "warn"),
        ("Max profit", inr(r["profit_rs"]), f"reward:risk {r['reward_risk']:.2f}" if ok(r.get("reward_risk")) else "", ""),
        ("Max loss" if defined else "5% stress loss", inr(r["max_loss"] if defined else r.get("stress_5pct_loss")),
         "defined risk" if defined else "open-ended risk", "" if defined else "bad"),
        ("Breakeven cushion", f"{r['be_sigma']:.1f} sigma" if ok(r.get("be_sigma")) else "-",
         pct(r.get("be_dist_pct")) + " from spot" if ok(r.get("be_dist_pct")) else "", ""),
    ])
    left, right = st.columns([3, 2])
    with left:
        show_chart(payoff_chart(r))
    with right:
        st.markdown("**Trade ticket** (buy leg first)")
        st.code(ticket_text(r), language=None)
        flags = []
        if r.get("event"):
            flags.append((f"Event: {r['event']}", "bad"))
        if r.get("trend"):
            flags.append((f"Selling into a trend: {r['trend']}", "warn"))
        if "exposed" in str(r.get("oi_wall", "")):
            flags.append(("Short strike inside the OI wall", "warn"))
        if ok(r.get("ev_rs")) and r["ev_rs"] < 0:
            flags.append(("Negative expected value at realized vol", "warn"))
        if ok(r.get("hist_hit_pct")):
            flags.append((f"Held {r['hist_hit_pct']:.0f}% of the time in the last ~2 years", "ok" if r["hist_hit_pct"] >= 90 else ""))
        if r["margin_src"] != "Dhan":
            flags.append(("Margin is an estimate - confirm in Dhan", "warn"))
        if flags:
            chips(flags)


# ---------- charts ----------
def charts(df):
    cols = ["underlying", "strategy", "legs", "pop_pct", "ret_annual_pct", "ret_pct", "margin_rs", "dte"]
    d = df[cols].copy().replace([np.inf, -np.inf], np.nan).dropna(subset=["pop_pct", "ret_annual_pct"])
    if d.empty:
        st.info("Nothing to chart yet.")
        return
    d["margin_rs"] = d["margin_rs"].fillna(0)
    q = float(d.ret_annual_pct.quantile(0.97))
    cap = q * 1.25 if q == q and q > 0 else 100.0
    st.markdown("**Probability vs annualised return** (bubble size = margin; scroll or drag to zoom)")
    sc = alt.Chart(d).mark_circle(opacity=0.75, clip=True).encode(
        x=alt.X("pop_pct:Q", title="Probability of profit %", scale=alt.Scale(zero=False)),
        y=alt.Y("ret_annual_pct:Q", title="Annualised return %", scale=alt.Scale(domain=[0, cap])),
        size=alt.Size("margin_rs:Q", legend=None, scale=alt.Scale(range=[40, 500])),
        color=_strat_color(),
        tooltip=[alt.Tooltip("underlying:N", title="Stock"), alt.Tooltip("strategy:N"),
                 alt.Tooltip("legs:N"), alt.Tooltip("pop_pct:Q", format=".1f", title="POP %"),
                 alt.Tooltip("ret_annual_pct:Q", format=".0f", title="Annualised %"),
                 alt.Tooltip("ret_pct:Q", format=".2f", title="Return %"),
                 alt.Tooltip("margin_rs:Q", format=",.0f", title="Margin Rs"),
                 alt.Tooltip("dte:Q", format=".0f", title="Days")]).properties(height=360).interactive()
    show_chart(sc)
    c1, c2 = st.columns(2)
    with c1:
        st.markdown("**Trades by strategy**")
        cnt = d.groupby("strategy").size().reset_index(name="trades")
        show_chart(alt.Chart(cnt).mark_bar(cornerRadiusTopLeft=4, cornerRadiusTopRight=4).encode(
            x=alt.X("strategy:N", sort="-y", title=None),
            y=alt.Y("trades:Q", title="Trades"),
            color=_strat_color(legend=False),
            tooltip=["strategy:N", "trades:Q"]).properties(height=260))
    with c2:
        st.markdown("**Best annualised return by stock (top 15)**")
        best = d.sort_values("ret_annual_pct", ascending=False).groupby("underlying").head(1).head(15)
        show_chart(alt.Chart(best).mark_bar(cornerRadiusTopRight=4, cornerRadiusBottomRight=4).encode(
            y=alt.Y("underlying:N", sort="-x", title=None),
            x=alt.X("ret_annual_pct:Q", title="Annualised %"),
            color=alt.Color("pop_pct:Q", title="POP %", scale=alt.Scale(scheme="tealblues")),
            tooltip=["underlying:N", "strategy:N", alt.Tooltip("ret_annual_pct:Q", format=".0f"),
                     alt.Tooltip("pop_pct:Q", format=".1f")]).properties(height=260))


# ---------- the explorer ----------
def explorer(df, key, order, essential):
    d = df.reset_index(drop=True)
    if d.empty:
        st.info("No trades match these filters. Try a preset, lower the minimum POP or return, "
                "or untick 'Only rows with real Dhan margin' while margins are still loading.")
        return
    real = float((d.margin_src == "Dhan").mean() * 100)
    kpi_row([
        ("Trades", f"{len(d)}", "matching your filters", ""),
        ("Best annualised", pct(d.ret_annual_pct.max(), 0), "highest in this list", "good"),
        ("Median POP", pct(d.pop_pct.median()), "typical probability", ""),
        ("Median margin", inr(d.margin_rs.median()), "per trade", ""),
        ("Real margin", f"{real:.0f}%", "of rows verified by Dhan", "good" if real >= 90 else "warn"),
    ])
    tab_t, tab_c = st.tabs(["📋 Trades", "📈 Charts"])
    with tab_t:
        c1, c2 = st.columns([1, 4])
        allc = c1.toggle("All columns", False, key=key + "_allc")
        c2.caption("Tap the checkbox at the left of a row to open its payoff chart, trade ticket and exit plan.")
        cols = [c for c in (order if allc else essential) if c in d.columns]
        idx = _table(d[cols], key)
        export = d.drop(columns=[c for c in d.columns if c.startswith("_")])
        st.download_button("⬇️ Download these trades (CSV)", export.to_csv(index=False).encode("utf-8"),
                           file_name=f"{key}_trades.csv", mime="text/csv", key=key + "_dl")
        if idx is not None and idx < len(d):
            trade_detail(d.iloc[idx])
        else:
            labels = [f"{i + 1}. {r.underlying} | {r.strategy} | {r.legs} | POP {r.pop_pct:.0f}% | "
                      f"{r.ret_annual_pct:.0f}% annualised" for i, r in enumerate(d.head(40).itertuples())]
            with st.expander("🔍 Or pick a trade from a list to inspect"):
                pick = st.selectbox("Trade", labels, index=None, placeholder="Choose a trade...",
                                    key=key + "_pick")
            if pick is not None:
                trade_detail(d.iloc[labels.index(pick)])
    with tab_c:
        charts(d)
