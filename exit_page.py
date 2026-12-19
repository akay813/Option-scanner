from datetime import datetime

import numpy as np
import pandas as pd
import streamlit as st

import engine
import scanner
import ui

main_store, shock_store = engine.start_all(
    st.secrets["DHAN_CLIENT_ID"], st.secrets["DHAN_ACCESS_TOKEN"], engine.RUN_MAIN)

ui.hero("Exit Advisor", "Reads your open positions from Dhan (read-only) and tells you what to close early and redeploy", "🚪")

# ---------- sidebar: rules ----------
with st.sidebar:
    st.header("Exit rules")
    target = st.slider("Exit when this % of max profit is captured", 30, 95, 60)
    gamma_days = st.slider("Final-days rule: days left at or below", 0, 7, 2)
    gamma_cap = st.slider("...and % captured at least", 10, 90, 40)
    st.header("Redeploy rule")
    min_cap_redeploy = st.slider("Only consider redeploying if captured at least %", 10, 90, 30)
    ratio = st.number_input("Exit if remaining return/day < this x best new trade", 0.1, 2.0, 0.5, 0.1)
    st.header("Risk rules")
    stop_mult = st.number_input("Stop when cost to close reaches x credit", 1.2, 5.0, float(scanner.STOP_MULT), 0.1)
    prox = st.number_input("Warn when spot is within % of a short strike", 0.0, 10.0, 1.0, 0.5)
    st.header("Best new trades (benchmark)")
    bench_pop = st.slider("Min POP % of new trades", 85, 99, 90)
    bench_n = st.number_input("Average the top N new trades", 3, 50, 10, 1)

params = dict(target_capture=target, gamma_days=gamma_days, gamma_capture=gamma_cap,
              min_capture_redeploy=min_cap_redeploy, redeploy_ratio=ratio,
              stop_mult=stop_mult, proximity=prox)

# ---------- benchmark: what a freed rupee of margin could earn on new trades ----------
rows = [r for s in (main_store, shock_store) for lst in list(s.rows.values()) for r in lst]
cand = pd.DataFrame()
bench_day = bench_ann = None
if rows:
    cand = engine.apply_real_margin(pd.DataFrame(rows))
    cand = cand[(cand.margin_src == "Dhan") & (cand.pop_pct >= bench_pop) & (cand.be_sigma >= 1.2)
                & (cand.max_spread_pct <= 15) & (cand.min_oi >= 500)]
    if len(cand):
        top = cand.sort_values("ret_per_day", ascending=False).head(int(bench_n))
        bench_day = float(top.ret_per_day.mean())
        bench_ann = float(top.ret_annual_pct.mean())

# ---------- positions ----------
ps = scanner.POS_STATE
upd = ps["updated"].strftime("%H:%M:%S") if ps["updated"] else "-"
st.caption(f"Open option legs found: {ps['n_positions']} | last refresh: {upd} | "
           f"best new trades earn about "
           f"{('%.2f' % bench_day) + '%/day (' + ('%.0f' % bench_ann) + '% annualised)' if bench_day else 'n/a (no real-margin trades yet)'}")
if ps["error"]:
    st.error(f"Could not read positions: {ps['error']}")

bundles = list(ps["bundles"])
if not bundles:
    st.info("No open option positions found yet. This page groups your Dhan option positions by "
            "stock/index and expiry, and treats each group as one strategy. It refreshes every minute.")
else:
    out = []
    for b in bundles:
        if b.get("error"):
            out.append(dict(underlying=b["underlying"], expiry=b["expiry"], advice="?",
                            reason=b["error"]))
            continue
        label, why = scanner.advise(b, params, bench_day)
        icon = {"STOP": "🔴 STOP", "EXIT": "🟢 EXIT", "WATCH": "🟡 WATCH", "HOLD": "⚪ HOLD"}.get(label, label)
        d = dict(b)
        d["advice"], d["reason"] = icon, why
        d["hold_ret_annual"] = (round(b["hold_ret_per_day"] * 365, 0)
                                if b.get("hold_ret_per_day") == b.get("hold_ret_per_day") else np.nan)
        out.append(d)
    df = pd.DataFrame(out)
    tone_of = {"🔴 STOP": "bad", "🟢 EXIT": "good", "🟡 WATCH": "warn", "⚪ HOLD": ""}
    for _, r in df.iterrows():
        with st.container(border=True):
            top_l, top_r = st.columns([3, 2])
            top_l.markdown(f"### {r.get('advice', '?')}  -  {r['underlying']}  ({r['expiry']})")
            top_r.markdown(f"_{r.get('reason', '')}_")
            if "legs" not in r or not isinstance(r.get("legs"), str):
                continue
            st.caption(f"{r['legs']}   |   spot {r['spot']}   |   {r['dte_left']} days left")
            cap = r.get("captured_pct")
            if ui.ok(cap):
                st.progress(float(min(max(cap, 0.0), 100.0)) / 100.0,
                            text=f"{cap:.0f}% of the maximum profit captured")
            ui.kpi_row([
                ("Profit now", ui.inr(r["profit_now_rs"]), f"credit {ui.inr(r['credit_rs'])}",
                 "good" if r["profit_now_rs"] > 0 else "bad"),
                ("Cost to close", ui.inr(r["cost_to_close_rs"]), "buy back at ask", ""),
                ("Margin tied up", ui.inr(r["margin_rs"]), r.get("margin_note") or "real (Dhan)", ""),
                ("Remaining return", ui.pct(r.get("remaining_ret_pct"), 2),
                 (f"{r['remaining_ret_annual']:.0f}% annualised" if ui.ok(r.get("remaining_ret_annual")) else "-")
                 + (f" | new trades ~{bench_ann:.0f}%" if bench_ann else ""),
                 "" if not (bench_ann and ui.ok(r.get("remaining_ret_annual")))
                 else ("good" if r["remaining_ret_annual"] >= bench_ann else "warn")),
                ("Distance to short strike", ui.pct(r.get("short_dist_pct")), "spot to nearest short", 
                 "warn" if ui.ok(r.get("short_dist_pct")) and r["short_dist_pct"] <= prox else ""),
                ("Chance still profitable", ui.pct(r.get("pop_now_pct"), 0), "model, at expiry", ""),
            ])
    with st.expander("Table view"):
        order = ["advice", "reason", "underlying", "expiry", "dte_left", "legs", "spot", "credit_rs",
                 "cost_to_close_rs", "profit_now_rs", "captured_pct", "margin_rs", "remaining_ret_pct",
                 "remaining_ret_annual", "hold_ret_per_day", "short_dist_pct", "pop_now_pct", "max_loss_rs", "stress_5pct_rs",
                 "margin_note", "updated"]
        st.dataframe(df[[c for c in order if c in df.columns]], use_container_width=True, hide_index=True)

    good = df[df.advice.isin(["🟢 EXIT", "🔴 STOP"])] if "advice" in df else pd.DataFrame()
    freed = float(good.margin_rs.sum()) if len(good) and "margin_rs" in good else 0.0
    prof = float(df.profit_now_rs.sum()) if "profit_now_rs" in df else 0.0
    st.write(f"**Open profit across positions: Rs {prof:,.0f}** | "
             f"**Margin freed if you act on EXIT/STOP rows: Rs {freed:,.0f}**")

    if freed > 0 and len(cand):
        st.subheader("What the freed margin could go into")
        ideas = cand[cand.margin_rs <= freed].sort_values("ret_annual_pct", ascending=False).head(10)
        if len(ideas):
            cols = ["underlying", "expiry", "dte", "strategy", "legs", "pop_pct", "profit_rs",
                    "margin_rs", "ret_pct", "ret_annual_pct", "reward_risk", "be_sigma", "stop_loss_rs"]
            st.dataframe(ideas[[c for c in cols if c in ideas.columns]], column_config=ui._cfg(cols),
                         use_container_width=True, hide_index=True)
        else:
            st.write("No scanner trade fits within that much margin right now.")

    with st.expander("How the advice works"):
        st.markdown(f"""
- **STOP**: cost to close has reached {stop_mult:g}x the credit you received, or a short strike is in the money.
- **EXIT (target)**: you have captured at least {target}% of the maximum profit. The rest is small money for the margin and risk still tied up.
- **EXIT (final days)**: {gamma_days} days or fewer left and at least {gamma_cap}% captured. The remaining profit is tiny while gamma (sudden price sensitivity) rises.
- **Remaining return**: the most you can still earn if the position expires worthless = cost to close / margin, shown as a % of margin and annualised (x 365 / days left, days floored at 1). Compare it with the annualised return of new trades.
- **EXIT (redeploy)**: the most you can still earn per day on this margin (`hold_ret_per_day`, best case = cost to close / margin / days left) is below {ratio:g}x what the best new trades earn per day, and at least {min_cap_redeploy}% is captured.
- **WATCH**: spot is within {prox:g}% of a short strike.
- **captured_pct** = profit so far / credit received. **cost_to_close_rs** uses ask for your short legs and bid for your long legs. **margin_rs** is Dhan's real margin for the position.
- Legs of the same stock and expiry are treated as ONE strategy. If you run two separate strategies on the same stock and expiry, read the group as a whole.
- Entry prices come from the average prices Dhan reports. If you traded in several fills or adjusted legs, check them.
""")
