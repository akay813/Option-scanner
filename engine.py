"""engine.py - starts both background scanners once and shares them across pages."""
import threading

import streamlit as st

import scanner


RUN_MAIN = True   # set to False by shock_app.py so only the post-shock scanner runs


@st.cache_resource
def start_all(client_id, token, run_main=True):
    api = scanner.Api(client_id, token)          # one shared rate limit
    main_store, shock_store = scanner.Store(), scanner.Store()
    if run_main:
        threading.Thread(target=scanner.run_scanner, args=(api, main_store), daemon=True).start()
    threading.Thread(target=scanner.run_shock_scanner, args=(api, shock_store), daemon=True).start()
    return main_store, shock_store
