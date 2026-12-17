"""Lease Abstraction Demo (run from the project root: `streamlit run streamlit_app/app.py`).

Logo: save the official logo file as streamlit_app/assets/logo.svg (or logo.png). It appears in the header
and sidebar automatically; until then the header shows the company name as plain text.
"""
import pathlib
import sys

import streamlit as st

# share field definitions with the Lambda code (pure Python, no AWS imports)
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1] / "lambdas"))

from lease_ui import style  # noqa: E402

logo = style.logo_path()
st.set_page_config(page_title="Lease Abstraction Demo", page_icon=str(logo) if logo else "📄", layout="wide",
                   initial_sidebar_state="expanded")
if logo:
    st.logo(str(logo), size="large")

pages = [
    st.Page("views/upload.py", title="Upload & track", icon=":material/upload_file:", default=True),
    st.Page("views/review.py", title="Review queue", icon=":material/fact_check:"),
    st.Page("views/leases.py", title="Lease portfolio", icon=":material/apartment:"),
]
st.navigation(pages).run()
