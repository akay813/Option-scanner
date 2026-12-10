from datetime import datetime

import pandas as pd
import streamlit as st
from streamlit_autorefresh import st_autorefresh

import engine
import scanner

st_autorefresh(interval=30_000, key="refresh_shock")
_, store = engine.start_all(st.secrets["DHAN_CLIENT_ID"], st.secrets["DHAN_ACCESS_TOKEN"], engine.RUN_MAIN)

st.title("Post-shock premium scanner")
st.caption("Finds F&O stocks that moved sharply in the last 10 sessions, then lists option-selling "
           "trades with probability and return. Always check the news behind the move first: "
           "an earnings gap is very different from unresolved news.")

now = datetime.now(scanner.IST)
if now.weekday() > 4 or not (9 * 60 + 15 <= now.hour * 60 + now.minute <= 15 * 60 + 30):
    st.warning("Market is closed - bid/ask prices may be zero or stale, so results will be thin.")

# ---------- sidebar ----------
with st.sidebar:
    st.header("Shock filters")
    min_shock = st.number_input("Min shock size %", 0.0, 40.0, 8.0, 1.0)
    direction = st.selectbox("Shock direction", ["Both", "Fell (down)", "Surged (up)"])
    max_days = st.slider("Shock within last N sessions", 1, 10, 5)
    max_today = st.number_input("Max today's move % (has it settled?)", 0.0, 15.0, 3.0, 0.5)
    min_ivbase = st.number_input("Min IV / pre-shock vol (premium still inflated?)", 0.0, 5.0, 1.2, 0.1)

    st.header("Trade filters")
    min_pop = st.slider("Min POP %", 85, 99, 90)
    min_ret = st.number_input("Min return % on margin", 0.0, 100.0, 1.0, 0.5)
    strategies = st.multiselect(
        "Strategies",
        ["Bull Put Spread", "Bear Call Spread", "Iron Condor", "Short Strangle",
         "Short Put", "Short Call"],
        default=["Bull Put Spread", "Bear Call Spread", "Iron Condor"])
    st.caption("Naked strategies are off by default: right after a shock they carry the biggest gap risk.")
    min_sigma = st.number_input("Min breakeven distance (x expected move)", 0.0, 5.0, 1.2, 0.1)
    dte_rng = st.slider("Days to expiry", 0, 60, (2, 45))
    max_spread = st.slider("Max bid-ask spread % (any leg)", 1, 50, 15)
    min_oi = st.number_input("Min open interest (every leg)", 0, 10_000_000, 500, 500)
    hide_events = st.checkbox("Hide rows with an event before expiry", True)
    view = st.radio("View", ["Best trade per stock & strategy", "All matching trades"])
    max_rows = st.number_input("Max rows shown", 20, 2000, 200, 20)

# ---------- status ----------
st.caption(f"Status: {store.status} | Price history loaded: {store.hist_done}/{store.hist_total} | "
           f"Shocked stocks found (>= {scanner.SHOCK_MIN_PCT:g}%): {len(store.candidates)} | "
           f"Last option pull: {store.last_ok.strftime('%H:%M:%S') if store.last_ok else '-'}")
if store.hist_total and store.hist_done < store.hist_total:
    st.info("First run loads about 2 years of daily prices for every F&O stock (roughly 15-25 minutes). "
            "Shocked stocks and their trades appear as soon as they are found.")

# ---------- shocked stocks ----------
st.subheader("Shocked stocks")
if store.candidates:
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
    df = pd.DataFrame(rows)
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
    df = df.sort_values("ret_pct", ascending=False)
    if view.startswith("Best"):
        df = df.groupby(["underlying", "strategy"]).head(1)
    df = df.head(int(max_rows))

    st.write(f"**{len(df)} trades match**")
    order = ["underlying", "shock_pct", "shock_days_ago", "move_today_pct", "iv_vs_base",
             "expiry", "dte", "strategy", "legs", "spot", "pop_pct", "pop_rv_pct", "hist_hit_pct",
             "profit_rs", "margin_est", "ret_pct", "ret_per_day", "max_loss", "reward_risk",
             "be_sigma", "be_dist_pct", "vega_1pt", "theta_day", "oi_wall", "trend", "event",
             "max_spread_pct", "min_oi", "updated"]
    st.dataframe(df[[c for c in order if c in df.columns]], use_container_width=True, hide_index=True)
    with st.expander("How to read this"):
        st.markdown("""
- **iv_vs_base**: today's ATM implied vol / the stock's normal vol before the shock. About 1.3+ means premiums are still inflated and have room to fall.
- **pop_pct**: probability of profit from option-implied vol. **pop_rv_pct**: same using recent realized vol (includes the shock, so it is conservative). **hist_hit_pct**: how often price ended inside these breakevens over similar periods in the last ~2 years.
- **ret_pct / ret_per_day**: profit as % of margin (spreads: the max loss), total and per day.
- **be_sigma**: nearest breakeven in expected-move units. Above 1.5 is comfortable.
- **vega_1pt**: Rs change if IV rises 1 point. Negative means you earn when IV falls, which is the point of this strategy.
- **oi_wall**: "-ok" means the short strike is beyond the biggest open-interest strike on that side.
- **margin_est** is exact for spreads and condors (max loss) but only rough for naked trades.
""")
    st.caption("Reminder: a shock can be followed by a second shock (news, regulator, results). "
               "Prefer defined-risk trades and small size.")

if store.errors:
    with st.expander(f"Errors ({len(store.errors)})"):
        st.json(store.errors)
