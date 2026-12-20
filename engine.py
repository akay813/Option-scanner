"""engine.py - starts both background scanners once and shares them across pages."""
import threading

import numpy as np
import pandas as pd
import streamlit as st

import ledger
import scanner


RUN_MAIN = True   # set to False by shock_app.py so only the post-shock scanner runs


@st.cache_resource
def start_all(client_id, token, run_main=True):
    api = scanner.Api(client_id, token)          # one shared rate limit
    main_store, shock_store = scanner.Store(), scanner.Store()
    main_store.api = shock_store.api = api
    if run_main:
        threading.Thread(target=scanner.run_scanner, args=(api, main_store), daemon=True).start()
    threading.Thread(target=scanner.run_shock_scanner, args=(api, shock_store), daemon=True).start()
    margin_api = scanner.Api(client_id, token)      # separate pacing from the option-chain scanners
    threading.Thread(target=scanner.run_margin_worker, args=(margin_api, [main_store, shock_store]),
                     daemon=True).start()
    threading.Thread(target=scanner.run_positions_worker, args=(api, margin_api), daemon=True).start()
    threading.Thread(target=ledger.run_ledger_worker, args=(api,), daemon=True).start()
    return main_store, shock_store


def margin_check_ui(store, df, key):
    """Button that asks Dhan for the REAL margin of the top rows of a table."""
    st.subheader("Real margin check (Dhan)")
    n = st.number_input("Rows to check (from the top of the table above)", 1, 10, 5, key=key + "_n")
    if st.button("Get real margin from Dhan", key=key + "_b"):
        out = []
        with st.spinner("Asking Dhan's margin calculator..."):
            for r in df.head(int(n)).to_dict("records"):
                rec = scanner.fetch_margin(store.api, r)
                ok = bool(rec["real"])
                m = dict(real_margin=rec["real"], hedge_benefit=rec["hedge"] or 0) if ok else None
                err = rec["err"]
                out.append(dict(
                    underlying=r["underlying"], strategy=r["strategy"], legs=r["legs"],
                    profit_rs=r["profit_rs"], est_margin=r["margin_est"],
                    real_margin=round(m["real_margin"]) if ok else None,
                    hedge_benefit=round(m["hedge_benefit"]) if ok else None,
                    real_ret_pct=round(r["profit_rs"] / m["real_margin"] * 100, 2) if ok else None,
                    note=err or ""))
        st.session_state[key + "_res"] = out
    if st.session_state.get(key + "_res"):
        st.dataframe(pd.DataFrame(st.session_state[key + "_res"]),
                     use_container_width=True, hide_index=True)
        st.caption("Uses the overnight (MARGIN) product. Dhan's option-chain screen may default to "
                   "Intraday, which shows a lower margin. Place the BUY leg first to get the hedge benefit.")


def apply_real_margin(df):
    """Replace estimated margin with Dhan's real margin wherever it has been fetched."""
    df = df.copy()
    real, hedge = [], []
    for k in zip(df.underlying, df.expiry, df.legs):
        c = scanner.MARGIN_CACHE.get(k)
        ok = bool(c and c.get("real"))
        real.append(c["real"] if ok else np.nan)
        hedge.append(c["hedge"] if ok else np.nan)
    df["margin_real"] = real
    df["hedge_benefit"] = hedge
    has = df["margin_real"].notna()
    df["margin_rs"] = np.where(has, df["margin_real"], df["margin_est"]).round(0)
    df["margin_src"] = np.where(has, "Dhan", "est")
    df["ret_pct"] = np.where(has, df["profit_rs"] / df["margin_real"] * 100, df["ret_pct"]).round(2)
    df["ret_per_day"] = (df["ret_pct"] / df["dte"]).round(3)
    df["ret_annual_pct"] = (df["ret_pct"] * 365 / df["dte"].clip(lower=1.0)).round(1)
    return df


def margin_status():
    m = scanner.MARGIN_STATS
    pct = (100.0 * m["have"] / m["total"]) if m["total"] else 0.0
    txt = (f"Real margin coverage: {m['have']} of {m['total']} rows ({pct:.0f}%) | "
           f"{m['queued']} waiting, {m['failed']} failed lookups | contract ids: {len(scanner.OPT_IDS)}")
    if scanner.OPT_ID_ERROR:
        txt += f" ({scanner.OPT_ID_ERROR})"
    if m.get("last_error"):
        txt += f" | last problem: {m['last_error']}"
    return txt
