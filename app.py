import threading
from datetime import datetime

import pandas as pd
import streamlit as st
from streamlit_autorefresh import st_autorefresh

import scanner

st.set_page_config(page_title="Option Selling Scanner", layout="wide")
st_autorefresh(interval=30_000, key="refresh")   # page refresh every 30s


@st.cache_resource
def start(client_id, token):
    store = scanner.Store()
    threading.Thread(target=scanner.run_scanner, args=(client_id, token, store),
                     daemon=True).start()
    return store


store = start(st.secrets["DHAN_CLIENT_ID"], st.secrets["DHAN_ACCESS_TOKEN"])

st.title("High-probability option selling scanner")

now = datetime.now(scanner.IST)
if now.weekday() > 4 or not (9 * 60 + 15 <= now.hour * 60 + now.minute <= 15 * 60 + 30):
    st.warning("Market is closed - bid/ask prices may be zero or stale, so results will be thin.")

# ---------- sidebar filters ----------
with st.sidebar:
    st.header("Filters")
    min_pop = st.slider("Min POP %", 85, 99, 90)
    min_ret = st.number_input("Min return % on margin", 0.0, 100.0, 1.0, 0.5)
    strategies = st.multiselect(
        "Strategies",
        ["Short Put", "Short Call", "Short Strangle", "Bull Put Spread",
         "Bear Call Spread", "Iron Condor"],
        default=["Short Put", "Short Call", "Short Strangle", "Bull Put Spread",
                 "Bear Call Spread", "Iron Condor"])
    kinds = st.multiselect("Underlying type", ["Index", "Stock"], default=["Index", "Stock"])
    defined_only = st.checkbox("Defined-risk only (spreads/condors)", False)
    max_spread = st.slider("Max bid-ask spread % (any leg)", 1, 50, 10)
    min_oi = st.number_input("Min open interest (every leg)", 0, 10_000_000, 1000, 500)
    max_rows = st.number_input("Max rows shown", 50, 2000, 300, 50)

# ---------- data ----------
rows = [r for lst in list(store.rows.values()) for r in lst]
st.caption(f"Status: {store.status} | Chains loaded: {len(store.rows)} | "
           f"Underlyings in universe: {store.n_universe} | "
           f"Last successful pull: {store.last_ok.strftime('%H:%M:%S') if store.last_ok else '-'}")

if not rows:
    st.info("Waiting for first data... the first scan takes a minute or two.")
else:
    df = pd.DataFrame(rows)
    df = df[(df.pop_pct >= min_pop) & (df.ret_pct >= min_ret)
            & df.strategy.isin(strategies) & df.kind.isin(kinds)
            & (df.max_spread_pct <= max_spread) & (df.min_oi >= min_oi)]
    if defined_only:
        df = df[df.max_loss.notna()]
    df = df.sort_values("ret_pct", ascending=False).head(int(max_rows))
    st.write(f"**{len(df)} strategies match**")
    st.dataframe(df, use_container_width=True, hide_index=True)
    st.caption("margin_est is a rough estimate for naked sells - confirm in Dhan before trading. "
               "stress_5pct_loss = loss if spot moves 5% against you at expiry.")

if store.errors:
    with st.expander(f"Errors ({len(store.errors)})"):
        st.json(store.errors)
