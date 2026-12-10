import streamlit as st

st.set_page_config(page_title="Option Selling Scanner", layout="wide")

pg = st.navigation([
    st.Page("scanner_page.py", title="All-market scanner", default=True),
    st.Page("shock_page.py", title="Post-shock scanner"),
])
pg.run()
