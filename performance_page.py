from datetime import datetime, timedelta

import pandas as pd
import streamlit as st

import engine
import ledger
import perf
import scanner
import ui

engine.start_all(st.secrets["DHAN_CLIENT_ID"], st.secrets["DHAN_ACCESS_TOKEN"], engine.RUN_MAIN)

ui.hero("Performance", "Live absolute return and IRR since inception, and who contributed to it", "📈")

now = datetime.now(scanner.IST)
today = now.date()
inc = perf.INCEPTION

PRESETS = ["Since inception", "This week", "Last 7 days", "Month to date", "Custom"]


def _range_for(name):
    if name == "This week":
        s = today - timedelta(days=today.weekday())
    elif name == "Last 7 days":
        s = today - timedelta(days=6)
    elif name == "Month to date":
        s = today.replace(day=1)
    else:
        s = inc
    return (max(inc, s), today)


def _on_preset():
    p = st.session_state.get("pf_preset", "Since inception")
    if p != "Custom":
        st.session_state["pf_range"] = _range_for(p)


def _on_slider():
    st.session_state["pf_preset"] = "Custom"


if today < inc:
    st.info(f"Inception is {inc.strftime('%d %b %Y')}. Performance will appear from that date.")
else:
    with st.sidebar:
        st.header("Period")
        st.selectbox("Quick period", PRESETS, key="pf_preset", on_change=_on_preset)
        rng = st.slider("Start - end date", min_value=inc, max_value=today, value=(inc, today),
                        key="pf_range", format="DD MMM YYYY", on_change=_on_slider)
        group = st.selectbox("Break up contributors by", list(ledger.GROUPS), key="pf_group")

    preset = st.session_state.get("pf_preset", "Since inception")
    s, e = _range_for(preset) if preset != "Custom" else (rng[0], rng[1])

    res = ledger.analyse(s, e, group,
                         temp_capital=float(st.session_state.get("perf_temp_capital", 0) or 0),
                         override_value=float(st.session_state.get("perf_override", 0) or 0), now=now)
    ls = ledger.LEDGER_STATE
    ui.chips([
        (f"Period {s.strftime('%d %b %Y')} to {e.strftime('%d %b %Y')}", ""),
        (f"{len(ls['trades'])} option trades read", "ok" if ls["trades"] else "warn"),
        ("ledger updated " + (ls["updated"].strftime("%H:%M:%S") if ls["updated"] else "-"), ""),
    ])

    if res["status"] == "setup":
        st.info(f"I could not read your opening value from Dhan's ledger yet"
                + (f" (last problem: {res['error']})" if res.get("error") else "")
                + f". It is the cash balance before {inc.strftime('%d %b %Y')}. You can also type an override in "
                  "the sidebar > Performance setup.")
    elif res["status"] == "noledger":
        st.warning("Waiting for Dhan's trade history" + (f" - last problem: {res['error']}" if res.get("error") else "")
                   + ". The top banner still shows the funds-based estimate.")
    else:
        sg = lambda x, f: ("+" if x >= 0 else "-") + f(abs(x))
        h = res["headline"]
        tone = "good" if res["v_end"] - res["v_start"] >= 0 else "bad"
        # flows inside this period (top-ups / withdrawals read from the ledger)
        flows = [(d, a) for d, a, _, _ in perf.resolve(float(st.session_state.get("perf_temp_capital", 0) or 0), today)["flows"]
                 if res["start"] <= d <= res["end"]]
        abs_rs = res["v_end"] - res["v_start"] - sum(a for _, a in flows)
        pct = abs_rs / res["v_start"] * 100 if res["v_start"] > 0 else float("nan")
        irr = perf.xirr([(res["start"], -res["v_start"])] + [(d, -a) for d, a in flows] + [(res["end"], res["v_end"])])
        irr_pct = irr * 100 if irr is not None else float("nan")
        days = (res["end"] - res["start"]).days + 1
        ui.kpi_row([
            ("Absolute return", sg(pct, lambda v: f"{v:.2f}%") if ui.ok(pct) else "-", sg(abs_rs, ui.inr), tone, "big"),
            ("IRR (annualised)", sg(irr_pct, lambda v: f"{v:.1f}%") if ui.ok(irr_pct) else "-",
             f"annualised from {days} day(s)" + (": treat with caution" if days < 90 else ""), tone, "big"),
            ("Value at start", ui.inr(res["v_start"]), f"as on {res['start'].strftime('%d %b %Y')}", "", ""),
            ("Value at end", ui.inr(res["v_end"]), f"as on {res['end'].strftime('%d %b %Y')}", "", ""),
        ])
        ui.kpi_row([
            ("Realised profit", ui.inr(res["realized"]), "strategies closed or expired in the period",
             "good" if res["realized"] > 0 else ("bad" if res["realized"] < 0 else "")),
            ("Unrealised (open)", ui.inr(res["unrealized"]),
             "marked to market, shown when the period ends today" if res["end"] == today else "not shown for past end dates", ""),
            ("Strategies counted", f"{res['n_bundles']}", "closed in period" + (" + open now" if res["end"] == today else ""), ""),
            ("Win rate", ui.pct(res["win_rate"], 0), "of those strategies", ""),
        ])

        a = res["auto"] or {}
        t_eq, t_co, t_dt = st.tabs(["📈 Equity curve", "🧩 Contributors", "📒 Details and checks"])

        with t_eq:
            if len(res["curve"]) < 2:
                st.info("Pick a longer period to see the curve.")
            else:
                ui.show_chart(ui.equity_chart(res["curve"]))
                st.markdown("**Profit recognised each day**")
                ui.show_chart(ui.daily_bars(res["curve"]))
            st.caption("A strategy's profit is recognised on the day it is fully closed or expires. "
                       "Open strategies are marked to market only on the final point (today).")

        with t_co:
            cdf = res["contributors"]
            if cdf is None or cdf.empty:
                st.info("No strategies were closed in this period yet.")
            else:
                st.markdown(f"**Contributors by {group.lower()}**")
                ui.show_chart(ui.contributor_bars(cdf))
                C = st.column_config
                cfg = {"contributor": C.TextColumn("Contributor"),
                       "pnl": C.NumberColumn("P&L Rs", format="%d"),
                       "contribution_pct": C.NumberColumn("Contribution to portfolio %", format="%.2f"),
                       "own_return_pct": C.NumberColumn("Own return % (on avg capital)", format="%.2f"),
                       "own_irr_pct": C.NumberColumn("Own IRR % (annualised)", format="%.0f"),
                       "avg_capital": C.NumberColumn("Avg capital Rs", format="%d"),
                       "strategies": C.NumberColumn("Strategies", format="%d"),
                       "win_rate_pct": C.NumberColumn("Win %", format="%.0f"),
                       "avg_days_held": C.NumberColumn("Avg days held", format="%.1f")}
                st.caption("Tap a row to see its individual strategies. Own return = profit / average capital used; "
                           "own IRR annualises the return on the margin deployed, using entry and exit dates.")
                idx = ui._table(cdf.reset_index(drop=True), "pf_contrib", cfg)
                if idx is not None and idx < len(cdf):
                    who = cdf.reset_index(drop=True).iloc[idx]["contributor"]
                    b = res["bundles"]
                    st.markdown(f"### {who}: strategies")
                    st.dataframe(b[b.group_key == who].drop(columns=["group_key"]), hide_index=True,
                                 use_container_width=True)

        with t_dt:
            st.markdown("**Opening value (fixed starting point)**")
            if res["opening_src"].startswith("automatic"):
                bd = ledger.opening_breakdown()
                st.markdown(f"Ledger cash balance at the end of {bd['cash_date']}: **{ui.inr(bd['cash'])}**, plus positions "
                            f"carried in valued at cost: **{ui.inr(bd['cost_basis'])}** = **{ui.inr(res['opening'])}**.")
                st.caption("Positions are counted only if their trades had reached the ledger cash by the opening "
                           f"(trades before {bd['settled_before']}; "
                           + ("setting: trades reach the ledger the same day)." if bd["same_day"] else "setting: next-day settlement).")
                           )
                if bd["lines"]:
                    st.markdown("Last ledger lines before inception:")
                    st.dataframe(pd.DataFrame(bd["lines"])[["date", "exchange", "narration", "voucherdesc", "debit", "credit", "runbal"]],
                                 hide_index=True, use_container_width=True)
                if bd["carried"]:
                    st.markdown("Positions open at the opening:")
                    st.dataframe(pd.DataFrame(bd["carried"]), hide_index=True, use_container_width=True)
                else:
                    st.caption("No option positions were open at the opening.")
            else:
                st.markdown(f"**{ui.inr(res['opening'])}** (source: {res['opening_src']}).")
            st.markdown("**Top-ups and withdrawals used for the IRR**")
            if res["flows_table"].empty:
                st.write("None detected since inception.")
            else:
                st.dataframe(res["flows_table"], hide_index=True, use_container_width=True)
                st.caption("Detected from the Dhan ledger by narration (fund transfers). If one is wrong or missing, add a row to "
                           "portfolio.csv with type flow (add) or ignore (remove).")
            with st.expander("Raw Dhan ledger lines since inception (to check what was treated as a top-up)"):
                since = [e for e in ls["entries"] if e["date"] >= inc]
                if since:
                    st.dataframe(pd.DataFrame(since)[["date", "exchange", "narration", "voucherdesc", "debit", "credit", "runbal", "flow"]],
                                 hide_index=True, use_container_width=True)
                else:
                    st.write("No ledger lines since inception.")
            st.markdown("**All strategies in the period**")
            if res["bundles"].empty:
                st.write("None.")
            else:
                st.dataframe(res["bundles"].drop(columns=["group_key"]), hide_index=True, use_container_width=True)
            st.markdown("**Notes and assumptions**")
            for n in res["notes"]:
                st.markdown(f"- {n}")
            st.markdown("- Account value on a date = opening value + later deposits/withdrawals + profit recognised so far. "
                        "Charges are included when Dhan reports them on the trade.")
            st.markdown("- Equity and futures trades, dividends and interest are not included.")
            funds = perf.compute_funds(float(st.session_state.get("perf_temp_capital", 0) or 0),
                                       float(st.session_state.get("perf_override", 0) or 0), now)
            if funds.get("status") == "ok" and res["end"] == today:
                diff = res["v_end"] - funds["value"]
                st.markdown(f"**Reconciliation with Dhan funds:** ledger value {ui.inr(res['v_end'])} vs funds-based "
                            f"{ui.inr(funds['value'])} (difference {ui.inr(diff)}). Differences come from charges, "
                            "interest, holdings, trades the ledger could not read, or the funds formula.")
            st.caption(f"Trade history: {ls['raw']} raw rows, {len(ls['trades'])} option trades used, "
                       f"{ls['skipped']} skipped (non-option or duplicates). Ledger: {len(ls['entries'])} entries"
                       + (f" (problem: {ls['ledger_error']})" if ls["ledger_error"] else "") + ".")
