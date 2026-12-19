import streamlit as st

st.set_page_config(page_title="Post-shock scanner", page_icon="⚡", layout="wide")

import engine  # noqa: E402
import ui  # noqa: E402

engine.RUN_MAIN = False          # this app runs ONLY the post-shock scanner
ui.setup_chrome()
engine.start_all(st.secrets["DHAN_CLIENT_ID"], st.secrets["DHAN_ACCESS_TOKEN"], engine.RUN_MAIN)
ui.performance_banner()
st.navigation([st.Page("shock_page.py", title="Post-shock", icon="⚡")]).run()
