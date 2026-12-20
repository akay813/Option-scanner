import streamlit as st

st.set_page_config(page_title="Option Selling Scanner", page_icon="📈", layout="wide")

import engine  # noqa: E402  (must come after set_page_config)
import ui  # noqa: E402

ui.setup_chrome()
engine.start_all(st.secrets["DHAN_CLIENT_ID"], st.secrets["DHAN_ACCESS_TOKEN"], engine.RUN_MAIN)
ui.performance_banner()

pg = st.navigation([
    st.Page("overview_page.py", title="Overview", icon="📊", default=True),
    st.Page("performance_page.py", title="Performance", icon="📈"),
    st.Page("scanner_page.py", title="Scanner", icon="🔎"),
    st.Page("shock_page.py", title="Post-shock", icon="⚡"),
    st.Page("exit_page.py", title="Exit advisor", icon="🚪"),
])
pg.run()
