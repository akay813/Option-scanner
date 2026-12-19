from datetime import datetime

import pandas as pd
import streamlit as st

import engine
import scanner
import ui

store, _ = engine.start_all(st.secrets["DHAN_CLIENT_ID"], st.secrets["DHAN_ACCESS_TOKEN"], engine.RUN_MAIN)

ui.hero("Option Selling Scanner", "High-probability premium selling across F&O, with real Dhan margins, exit plans and payoff charts", "🔎")

now = datetime.now(scanner.IST)
if now.weekday() > 4 or not (9 * 60 + 15 <= now.hour * 60 + now.minute <= 15 * 60 + 30):
    st.warning("Market is closed - bid/ask prices may be zero or stale, so results will be thin.")

# ---------- sidebar filters ----------
with st.sidebar:
    exp_box = st.container()   # expiry picker is filled in once data is available
    st.radio("Quick preset", ["Custom", "Conservative", "Balanced", "Aggressive"], horizontal=True,
             key="sc_preset", on_change=ui.apply_preset, args=("sc_",))
    st.header("Filters")
    min_pop = st.slider("Min POP %", 85, 99, 90, key="sc_min_pop")
    min_ret = st.number_input("Min return % on margin", 0.0, 100.0, 1.0, 0.5, key="sc_min_ret")
    min_ann = st.number_input("Min annualised return % (0 = off)", 0, 100000, 0, 10)
    sort_by = st.selectbox("Sort by", ["Annualised return", "Return % on margin", "Return per day", "POP"])
    st.subheader("Capital / margin")
    max_margin = st.number_input("Max margin per trade, Rs (0 = off)", 0, 100_000_000, 0, 5000)
    min_margin = st.number_input("Min margin per trade, Rs (0 = off)", 0, 100_000_000, 0, 5000)
    only_real = st.checkbox("Only rows with real Dhan margin (recommended)", False, key="sc_only_real")
    max_stop_loss = st.number_input("Max loss at stop, Rs (0 = off)", 0, 100_000_000, 0, 500)
    strategies = st.multiselect(
        "Strategies",
        ["Short Put", "Short Call", "Short Strangle", "Bull Put Spread",
         "Bear Call Spread", "Iron Condor"],
        default=["Short Put", "Short Call", "Short Strangle", "Bull Put Spread",
                 "Bear Call Spread", "Iron Condor"])
    kinds = st.multiselect("Underlying type", ["Index", "Stock"], default=["Index", "Stock"])
    defined_only = st.checkbox("Defined-risk only (spreads/condors)", False, key="sc_defined_only")
    max_spread = st.slider("Max bid-ask spread % (any leg)", 1, 50, 10, key="sc_max_spread")
    min_oi = st.number_input("Min open interest (every leg)", 0, 10_000_000, 1000, 500, key="sc_min_oi")
    st.subheader("Stress-test filters")
    min_pop_rv = st.slider("Min POP % at realized vol (0 = off)", 0, 99, 0)
    min_sigma = st.number_input("Min breakeven distance (x expected move)", 0.0, 5.0, 1.0, 0.1, key="sc_min_sigma")
    min_ivrv = st.number_input("Min IV / realized-vol ratio (0 = off)", 0.0, 5.0, 0.0, 0.1)
    min_rr = st.number_input("Min reward : risk (0 = off)", 0.0, 5.0, 0.0, 0.05)
    pos_ev = st.checkbox("Positive expected value only (needs history data)", False)
    dte_rng = st.slider("Days to expiry", 0, 60, (0, 60))
    st.subheader("Context filters")
    min_hit = st.slider("Min historical hit % (0 = off)", 0, 99, 0)
    hide_events = st.checkbox("Hide rows with an event before expiry", True, key="sc_hide_events")
    hide_trend = st.checkbox("Hide rows selling into a trend", False)
    hide_exposed = st.checkbox("Hide short strikes inside the OI wall", False, key="sc_hide_exposed")
    st.subheader("Post-shock mode")
    min_shock = st.number_input("Min recent 1-day shock % (0 = off)", 0.0, 30.0, 0.0, 1.0)
    max_shock_days = st.slider("Shock within last N sessions", 1, 10, 5)
    max_today = st.number_input("Max today's move % (settled)", 0.0, 10.0, 3.0, 0.5)
    min_ivbase = st.number_input("Min IV / pre-shock vol (0 = off)", 0.0, 5.0, 0.0, 0.1)
    max_rows = st.number_input("Max rows shown", 50, 2000, 300, 50)

# ---------- data ----------
rows = [r for lst in list(store.rows.values()) for r in lst]
ui.chips([
    (f"Scanner: {store.status}", ""),
    (f"{len(store.rows)} chains loaded", "ok" if store.rows else "warn"),
    (f"{store.n_universe} underlyings", ""),
    ("last pull " + (store.last_ok.strftime("%H:%M:%S") if store.last_ok else "-"), ""),
])
st.caption(engine.margin_status())

if not rows:
    st.info("Waiting for first data... the first scan takes a minute or two.")
else:
    df = engine.apply_real_margin(pd.DataFrame(rows))
    exp_opts = sorted(df.expiry.unique())
    exp_lbl = {e: f"{e} ({df.loc[df.expiry == e, 'dte'].iloc[0]:.0f}d)" for e in exp_opts}
    with exp_box:
        exp_sel = st.multiselect("Expiries to show", exp_opts, default=exp_opts,
                                 format_func=lambda e: exp_lbl[e])
    df = df[df.expiry.isin(exp_sel)]
    if min_ann > 0:
        df = df[df.ret_annual_pct >= min_ann]
    if max_margin > 0 or min_margin > 0 or only_real:
        pending = int((df.margin_src != "Dhan").sum())
        df = df[df.margin_src == "Dhan"]            # margin filters use REAL Dhan margins only
        if pending:
            st.caption(f"{pending} rows are hidden while a margin filter is on: "
                       "Dhan's real margin hasn't arrived for them yet.")
        if max_margin > 0:
            df = df[df.margin_rs <= max_margin]
        if min_margin > 0:
            df = df[df.margin_rs >= min_margin]
    if max_stop_loss > 0:
        df = df[df.stop_loss_rs <= max_stop_loss]
    df = df[(df.pop_pct >= min_pop) & (df.ret_pct >= min_ret)
            & df.strategy.isin(strategies) & df.kind.isin(kinds)
            & (df.max_spread_pct <= max_spread) & (df.min_oi >= min_oi)]
    if defined_only:
        df = df[df.max_loss.notna()]
    df = df[(df.dte >= dte_rng[0]) & (df.dte <= dte_rng[1])]
    if min_sigma > 0:
        df = df[df.be_sigma >= min_sigma]
    if min_pop_rv > 0:
        df = df[df.pop_rv_pct >= min_pop_rv]
    if min_ivrv > 0:
        df = df[df.iv_rv >= min_ivrv]
    if min_rr > 0:
        df = df[df.reward_risk >= min_rr]
    if pos_ev:
        df = df[df.ev_rs > 0]
    for c in ("event", "trend", "oi_wall"):
        df[c] = df[c].fillna("")
    if min_hit > 0:
        df = df[df.hist_hit_pct >= min_hit]
    if hide_events:
        df = df[df.event == ""]
    if hide_trend:
        df = df[df.trend == ""]
    if hide_exposed:
        df = df[~df.oi_wall.str.contains("exposed")]
    if min_shock > 0:
        df = df[(df.shock_pct.abs() >= min_shock) & (df.shock_days_ago <= max_shock_days)
                & (df.move_today_pct.abs() <= max_today)]
    if min_ivbase > 0:
        df = df[df.iv_vs_base >= min_ivbase]
    sort_col = {"Annualised return": "ret_annual_pct", "Return % on margin": "ret_pct", "Return per day": "ret_per_day", "POP": "pop_pct"}[sort_by]
    df = df.sort_values(sort_col, ascending=False).head(int(max_rows))
    order = ["underlying", "expiry", "dte", "strategy", "legs", "spot", "pop_pct",
             "pop_rv_pct", "profit_rs", "margin_rs", "margin_src", "ret_pct", "ret_annual_pct", "ret_per_day",
             "exit_target", "exit_stop", "stop_loss_rs", "stop_spot_dn", "stop_spot_up",
             "reward_risk", "ev_rs", "be_sigma", "be_dist_pct", "iv_rv", "max_loss",
             "stress_5pct_loss", "theta_day", "vega_1pt", "hist_hit_pct", "trend",
             "trend_5d_pct", "oi_wall", "event", "shock_pct", "shock_days_ago",
             "move_today_pct", "iv_vs_base", "min_oi", "max_spread_pct", "kind", "updated"]
    essential = ["underlying", "expiry", "dte", "strategy", "legs", "pop_pct", "profit_rs", "margin_rs",
                 "ret_pct", "ret_annual_pct", "reward_risk", "be_sigma", "stop_loss_rs"]
    ui.explorer(df, "scan", order, essential)
    with st.expander("What do the columns mean?"):
        st.markdown("""
- **pop_pct**: probability of profit using option-implied volatility.
- **pop_rv_pct**: same, but using the stock's *realized* volatility (last 30 days). A big gap below pop_pct is a warning.
- **ret_pct / ret_per_day**: profit as % of estimated margin, total and per day to expiry.
- **reward_risk**: profit / max loss (spreads, condors) or profit / 5% stress loss (naked).
- **ev_rs**: expected profit in Rs if prices move with realized volatility. Negative = options are cheap vs how the stock really moves.
- **be_sigma**: distance of nearest breakeven from spot, in expected-move (1 sigma) units. Above 1.5 is comfortable.
- **iv_rv**: ATM implied vol / realized vol. Above 1 favours sellers.
- **theta_day**: Rs earned per day from time decay. **vega_1pt**: Rs change if IV rises 1 point (negative = you lose).
- **hist_hit_pct**: in the last ~2 years, how often did price end inside these breakevens over the same number of days?
- **trend**: "Falling" = you sold puts into a drop, "Rising" = you sold calls into a rally.
- **oi_wall**: "-ok" = short strike sits beyond the biggest open-interest strike; "-exposed" = it doesn't.
- **event**: results/other event dates from your optional events.csv that fall before expiry.
- **shock_pct / shock_days_ago**: biggest 1-day move in the last 10 sessions and how many sessions ago. **move_today_pct**: today's move so far. **iv_vs_base**: today's ATM IV / the stock's normal vol before the shock (above 1.3 = premiums still inflated).
- **ret_annual_pct**: return on margin scaled to a year (ret_pct x 365 / days to expiry, with days floored at 1). Use it to compare trades with different expiries.
- **margin_rs / margin_src**: Dhan's real margin when margin_src = Dhan (fetched in the background for rows with POP 90%+), otherwise a rough estimate. ret_pct uses this margin.
- **Exit plan**: exit_target = buy back at this premium to bank about half the credit. exit_stop = buy back at this premium to cut the loss (2x the credit, capped for spreads). stop_loss_rs = rupee loss if that stop fills. stop_spot_dn / stop_spot_up = approximate underlying price at which the stop premium is reached (model estimate, use it as an alert level).
- Stops can slip: stock options can gap or have wide spreads, so a real exit may be worse than shown.
""")
    st.caption("History-based columns (pop_rv_pct, ev_rs, iv_rv) are blank for an underlying until its "
               "price history loads. If they stay blank, check the Errors box for '(history)' entries.")

if store.errors:
    with st.expander(f"Errors ({len(store.errors)})"):
        st.json(store.errors)
