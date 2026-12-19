from datetime import datetime

import pandas as pd
import streamlit as st

import engine
import scanner
import ui

_, store = engine.start_all(st.secrets["DHAN_CLIENT_ID"], st.secrets["DHAN_ACCESS_TOKEN"], engine.RUN_MAIN)

ui.hero("Post-Shock Scanner", "Stocks that moved sharply, and the premium-selling trades on them", "⚡")

now = datetime.now(scanner.IST)
if now.weekday() > 4 or not (9 * 60 + 15 <= now.hour * 60 + now.minute <= 15 * 60 + 30):
    st.warning("Market is closed - bid/ask prices may be zero or stale, so results will be thin.")

# ---------- sidebar ----------
with st.sidebar:
    exp_box = st.container()   # expiry picker is filled in once data is available
    st.radio("Quick preset", ["Custom", "Conservative", "Balanced", "Aggressive"], horizontal=True,
             key="sh_preset", on_change=ui.apply_preset, args=("sh_",))
    st.header("Shock filters")
    min_shock = st.number_input("Min shock size %", 0.0, 40.0, 8.0, 1.0)
    direction = st.selectbox("Shock direction", ["Both", "Fell (down)", "Surged (up)"])
    max_days = st.slider("Shock within last N sessions", 1, 10, 5)
    max_today = st.number_input("Max today's move % (has it settled?)", 0.0, 15.0, 3.0, 0.5)
    min_ivbase = st.number_input("Min IV / pre-shock vol (premium still inflated?)", 0.0, 5.0, 1.2, 0.1)

    st.header("Trade filters")
    min_pop = st.slider("Min POP %", 85, 99, 90, key="sh_min_pop")
    min_ret = st.number_input("Min return % on margin", 0.0, 100.0, 1.0, 0.5, key="sh_min_ret")
    min_ann = st.number_input("Min annualised return % (0 = off)", 0, 100000, 0, 10)
    sort_by = st.selectbox("Sort by", ["Annualised return", "Return % on margin", "Return per day", "POP"])
    st.subheader("Capital / margin")
    max_margin = st.number_input("Max margin per trade, Rs (0 = off)", 0, 100_000_000, 0, 5000)
    min_margin = st.number_input("Min margin per trade, Rs (0 = off)", 0, 100_000_000, 0, 5000)
    only_real = st.checkbox("Only rows with real Dhan margin (recommended)", False, key="sh_only_real")
    max_stop_loss = st.number_input("Max loss at stop, Rs (0 = off)", 0, 100_000_000, 0, 500)
    strategies = st.multiselect(
        "Strategies",
        ["Bull Put Spread", "Bear Call Spread", "Iron Condor", "Short Strangle",
         "Short Put", "Short Call"],
        default=["Bull Put Spread", "Bear Call Spread", "Iron Condor"])
    st.caption("Naked strategies are off by default: right after a shock they carry the biggest gap risk.")
    min_sigma = st.number_input("Min breakeven distance (x expected move)", 0.0, 5.0, 1.2, 0.1, key="sh_min_sigma")
    dte_rng = st.slider("Days to expiry", 0, 60, (2, 45))
    max_spread = st.slider("Max bid-ask spread % (any leg)", 1, 50, 15, key="sh_max_spread")
    min_oi = st.number_input("Min open interest (every leg)", 0, 10_000_000, 500, 500, key="sh_min_oi")
    hide_events = st.checkbox("Hide rows with an event before expiry", True, key="sh_hide_events")
    view = st.radio("View", ["Best trade per stock & strategy", "All matching trades"])
    max_rows = st.number_input("Max rows shown", 20, 2000, 200, 20)

# ---------- status ----------
ui.chips([
    (f"Scanner: {store.status}", ""),
    (f"Price history {store.hist_done}/{store.hist_total}", "ok" if store.hist_done >= store.hist_total > 0 else "warn"),
    (f"{len(store.candidates)} shocked stocks (>= {scanner.SHOCK_MIN_PCT:g}%)", "ok" if store.candidates else ""),
    ("last option pull " + (store.last_ok.strftime("%H:%M:%S") if store.last_ok else "-"), ""),
])
st.caption(engine.margin_status())
if store.hist_total and store.hist_done < store.hist_total:
    st.info("First run loads about 2 years of daily prices for every F&O stock (roughly 15-25 minutes). "
            "Shocked stocks and their trades appear as soon as they are found.")

# ---------- shocked stocks ----------
st.subheader("Shocked stocks")
if store.candidates:
    top = store.candidates[:6]
    ui.kpi_row([(c["underlying"], f"{c['shock_pct']:+.1f}%",
                 f"{c['shock_days_ago']} sessions ago | normal vol {c['normal_vol_pct']:.0f}%",
                 "bad" if c["shock_pct"] < 0 else "good") for c in top])
    with st.expander(f"All {len(store.candidates)} shocked stocks"):
        st.dataframe(pd.DataFrame(store.candidates), use_container_width=True, hide_index=True)
        st.caption("shock_pct = biggest 1-3 day move in the last 10 sessions (negative = fell). "
                   "normal_vol_pct = the stock's annualised volatility before the shock.")
else:
    st.write("None yet.")

# ---------- trades ----------
st.subheader("Trades")
rows = [r for lst in list(store.rows.values()) for r in lst]
if not rows:
    st.info("No option data yet for shocked stocks.")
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
    for c in ("event", "trend", "oi_wall"):
        df[c] = df[c].fillna("")
    df = df[(df.shock_pct.abs() >= min_shock) & (df.shock_days_ago <= max_days)
            & (df.move_today_pct.abs() <= max_today)]
    if direction == "Fell (down)":
        df = df[df.shock_pct < 0]
    elif direction == "Surged (up)":
        df = df[df.shock_pct > 0]
    if min_ivbase > 0:
        df = df[df.iv_vs_base >= min_ivbase]
    df = df[(df.pop_pct >= min_pop) & (df.ret_pct >= min_ret) & df.strategy.isin(strategies)
            & (df.be_sigma >= min_sigma) & (df.dte >= dte_rng[0]) & (df.dte <= dte_rng[1])
            & (df.max_spread_pct <= max_spread) & (df.min_oi >= min_oi)]
    if hide_events:
        df = df[df.event == ""]
    sort_col = {"Annualised return": "ret_annual_pct", "Return % on margin": "ret_pct", "Return per day": "ret_per_day", "POP": "pop_pct"}[sort_by]
    df = df.sort_values(sort_col, ascending=False)
    if view.startswith("Best"):
        df = df.groupby(["underlying", "strategy"]).head(1)
    df = df.head(int(max_rows))

    order = ["underlying", "shock_pct", "shock_days_ago", "move_today_pct", "iv_vs_base",
             "expiry", "dte", "strategy", "legs", "spot", "pop_pct", "pop_rv_pct", "hist_hit_pct",
             "profit_rs", "margin_rs", "margin_src", "ret_pct", "ret_annual_pct", "ret_per_day", "exit_target",
             "exit_stop", "stop_loss_rs", "stop_spot_dn", "stop_spot_up", "max_loss", "reward_risk",
             "be_sigma", "be_dist_pct", "vega_1pt", "theta_day", "oi_wall", "trend", "event",
             "max_spread_pct", "min_oi", "updated"]
    essential = ["underlying", "shock_pct", "iv_vs_base", "expiry", "dte", "strategy", "legs", "pop_pct",
                 "profit_rs", "margin_rs", "ret_pct", "ret_annual_pct", "reward_risk", "be_sigma", "stop_loss_rs"]
    ui.explorer(df, "shock", order, essential)
    with st.expander("How to read this"):
        st.markdown("""
- **iv_vs_base**: today's ATM implied vol / the stock's normal vol before the shock. About 1.3+ means premiums are still inflated and have room to fall.
- **pop_pct**: probability of profit from option-implied vol. **pop_rv_pct**: same using recent realized vol (includes the shock, so it is conservative). **hist_hit_pct**: how often price ended inside these breakevens over similar periods in the last ~2 years.
- **ret_pct / ret_per_day**: profit as % of margin (spreads: the max loss), total and per day.
- **be_sigma**: nearest breakeven in expected-move units. Above 1.5 is comfortable.
- **vega_1pt**: Rs change if IV rises 1 point. Negative means you earn when IV falls, which is the point of this strategy.
- **oi_wall**: "-ok" means the short strike is beyond the biggest open-interest strike on that side.
- **ret_annual_pct**: return on margin scaled to a year (ret_pct x 365 / days to expiry, with days floored at 1). Use it to compare trades with different expiries.
- **margin_rs / margin_src**: Dhan's real margin when margin_src = Dhan (fetched in the background for rows with POP 90%+), otherwise a rough estimate. ret_pct uses this margin.
- **Exit plan**: exit_target = buy back at this premium to bank about half the credit. exit_stop = buy back at this premium to cut the loss (2x the credit, capped for spreads). stop_loss_rs = rupee loss if that stop fills. stop_spot_dn / stop_spot_up = approximate underlying price at which the stop premium is reached (model estimate, use it as an alert level).
- Stops can slip: stock options can gap or have wide spreads, so a real exit may be worse than shown.
""")
    st.caption("Reminder: a shock can be followed by a second shock (news, regulator, results). "
               "Prefer defined-risk trades and small size.")

if store.errors:
    with st.expander(f"Errors ({len(store.errors)})"):
        st.json(store.errors)
