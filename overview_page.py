from datetime import datetime

import pandas as pd
import streamlit as st

import engine
import scanner
import ui

main_store, shock_store = engine.start_all(
    st.secrets["DHAN_CLIENT_ID"], st.secrets["DHAN_ACCESS_TOKEN"], engine.RUN_MAIN)

ui.hero("Overview", "Best trades, shocked stocks and your open positions at a glance", "📊")

now = datetime.now(scanner.IST)
is_open = now.weekday() <= 4 and (9 * 60 + 15 <= now.hour * 60 + now.minute <= 15 * 60 + 30)
m = scanner.MARGIN_STATS
cov = (100.0 * m["have"] / m["total"]) if m["total"] else 0.0
ui.chips([
    ("Market open" if is_open else "Market closed", "ok" if is_open else "warn"),
    (f"Scanner: {main_store.status}", ""),
    (f"{len(main_store.rows) + len(shock_store.rows)} chains loaded", "ok" if main_store.rows else "warn"),
    (f"Real margin coverage {cov:.0f}%", "ok" if cov >= 90 else "warn"),
    ("last pull " + (main_store.last_ok.strftime("%H:%M:%S") if main_store.last_ok else "-"), ""),
])

# ---------- the quality screen behind the headline numbers ----------
rows = [r for s in (main_store, shock_store) for lst in list(s.rows.values()) for r in lst]
df = pd.DataFrame()
if rows:
    d = engine.apply_real_margin(pd.DataFrame(rows))
    for c in ("event", "trend", "oi_wall"):
        d[c] = d[c].fillna("")
    d = d[(d.margin_src == "Dhan") & (d.pop_pct >= 90) & (d.be_sigma >= 1.2)
          & (d.max_spread_pct <= 15) & (d.min_oi >= 500) & (d.event == "")
          & (d.ret_pct >= 0.5)]
    df = d.sort_values("ret_annual_pct", ascending=False).drop_duplicates(
        subset=["underlying", "expiry", "legs"]).head(500).reset_index(drop=True)

bundles = [b for b in scanner.POS_STATE["bundles"] if not b.get("error")]
pnl = sum(b.get("profit_now_rs", 0) for b in bundles) if bundles else 0
act = 0
if bundles:
    p = dict(target_capture=60, gamma_days=2, gamma_capture=40, min_capture_redeploy=30,
             redeploy_ratio=0.5, stop_mult=scanner.STOP_MULT, proximity=1.0)
    act = sum(1 for b in bundles if scanner.advise(b, p, None)[0] in ("EXIT", "STOP"))

ui.kpi_row([
    ("Quality trades", f"{len(df)}", "POP 90%+, real margin, wide cushion", "good" if len(df) else ""),
    ("Best annualised", ui.pct(df.ret_annual_pct.max(), 0) if len(df) else "-", "among those trades", "good" if len(df) else ""),
    ("Shocked stocks", f"{len(shock_store.candidates)}", "moved 6%+ in the last 10 sessions", ""),
    ("Open positions", f"{len(bundles)}", "strategies on Dhan", ""),
    ("Open profit", ui.inr(pnl), "across positions", "good" if pnl > 0 else ("bad" if pnl < 0 else "")),
    ("Need action", f"{act}", "EXIT or STOP signals", "warn" if act else ""),
])

if df.empty:
    st.info("No trades pass the quality screen yet. The scanner and the real-margin lookups are still "
            "filling in - give it a few minutes after a restart, or open the scanner pages for details.")
else:
    st.subheader("Top ideas right now")
    st.caption("Screen: real Dhan margin, POP 90%+, breakeven cushion 1.2 sigma+, tight spreads, "
               "no event before expiry. Sorted by annualised return. Open the scanner page for filters.")
    top = df.head(10)
    cols = ["underlying", "expiry", "dte", "strategy", "legs", "pop_pct", "profit_rs", "margin_rs",
            "ret_pct", "ret_annual_pct", "reward_risk", "be_sigma", "stop_loss_rs"]
    st.dataframe(top[[c for c in cols if c in top.columns]], column_config=ui._cfg(cols),
                 hide_index=True, use_container_width=True)
    st.subheader("Where the opportunities are")
    ui.charts(df)

if shock_store.candidates:
    st.subheader("Shocked stocks")
    ui.kpi_row([(c["underlying"], f"{c['shock_pct']:+.1f}%",
                 f"{c['shock_days_ago']} sessions ago", "bad" if c["shock_pct"] < 0 else "good")
                for c in shock_store.candidates[:6]])
    st.caption("Open the Post-shock scanner page for the trades on these stocks.")
