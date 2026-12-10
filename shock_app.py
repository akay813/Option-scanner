import streamlit as st

import engine

engine.RUN_MAIN = False          # this app runs ONLY the post-shock scanner
st.set_page_config(page_title="Post-shock scanner", layout="wide")
st.navigation([st.Page("shock_page.py", title="Post-shock scanner")]).run()
