import pathlib
import time

import streamlit as st

from lease_ui import aws, style

SAMPLES_DIR = pathlib.Path(__file__).resolve().parents[2] / "samples" / "leases"
SAMPLES = [
    ("lease_01_northwind.pdf", "Office lease", "Clean, 2 pages"),
    ("lease_02_harborview.pdf", "Multi-page lease", "Terms across 4 pages"),
    ("lease_03_bluebird.pdf", "Personal guaranty", "Contains a fake SSN"),
    ("lease_04_summit.pdf", "Scanned page", "Page 2 is an image"),
    ("lease_05_crescent.pdf", "Vague draft", "Goes to human review"),
]

try:
    aws.outputs()
    identity = aws.whoami()
except Exception as e:  # stack not deployed / no credentials
    style.apply("Upload & track")
    st.error(f"Could not reach the LeaseAbstractionStack ({type(e).__name__}). "
             "Deploy the stack and set AWS_PROFILE before starting the app.")
    st.stop()

style.apply("Upload & track", identity)
style.sidebar(identity)

if "uploads" not in st.session_state:
    st.session_state.uploads = []  # [{id, name, at}], kept only in this browser session


def submit(data: bytes, name: str) -> None:
    if not data.startswith(b"%PDF"):
        st.toast("That file is not a PDF.", icon=":material/error:")
        return
    lease_id = aws.upload_pdf(data)
    st.session_state.uploads.insert(0, {"id": lease_id, "name": name, "at": time.time()})
    aws.status_counts.clear()
    st.toast(f"{name} is in quarantine. GuardDuty is scanning it now.", icon=":material/shield:")


@st.fragment(run_every=10)
def kpi_strip():
    c = aws.status_counts()
    in_flight = c["SCANNING"] + c["PROCESSING"]
    stopped = c["INFECTED"] + c["SCAN_FAILED"] + c["BLOCKED_PII"] + c["BLOCKED_INJECTION"] + c["FAILED"]
    style.kpis([
        (c["APPROVED"], "Approved leases", "Stored, alerts scheduled", style.GREEN),
        (c["PENDING_REVIEW"], "Awaiting review", "Below 0.85 confidence", style.AMBER),
        (in_flight, "In the pipeline", "Scanning or processing", style.BLACK),
        (stopped, "Stopped safely", "Malware, failed scan or PII", style.RED),
    ])


style.page_title("Step 1", "Upload a lease and watch it move through the pipeline",
                 "Every file lands in a locked quarantine bucket under a random id. Nothing can read it until "
                 "GuardDuty finds no threats. The file name never leaves this computer.")
kpi_strip()

left, right = st.columns([3, 2], gap="large")
with left:
    with st.container(border=True):
        st.markdown("#### Upload a lease PDF")
        file = st.file_uploader("Drag and drop a lease PDF, or browse", type=["pdf"], label_visibility="collapsed")
        if st.button("Upload to quarantine", type="primary", icon=":material/lock:", disabled=file is None,
                     width="stretch"):
            submit(file.getvalue(), file.name)

    with st.container(border=True):
        st.markdown("#### No PDF handy? Run a sample")
        st.markdown('<span class="lad-muted">Synthetic leases that each show a different part of the pipeline.</span>',
                    unsafe_allow_html=True)
        for fname, title, desc in SAMPLES:
            with st.container(key=f"samplerow_{fname.split('.')[0]}"):
                text_col, btn_col = st.columns([4, 1], vertical_alignment="center")
                text_col.markdown(f'<div style="line-height:1.25"><b>{style.esc(title)}</b><br/>'
                                  f'<span class="lad-muted">{style.esc(desc)}</span></div>', unsafe_allow_html=True)
                if btn_col.button("Run", key=f"sample_{fname}", icon=":material/play_arrow:", width="stretch"):
                    submit((SAMPLES_DIR / fname).read_bytes(), f"Sample: {title}")

with right:
    steps = [
        ("1", "Quarantine + malware scan", "GuardDuty scans and tags the file. A bucket policy blocks every read until it is clean."),
        ("2", "Read every page", "Textract reads typed and scanned pages, with page numbers kept."),
        ("3", "Mask sensitive data", "Comprehend hides SSNs, bank, card and ID numbers. Names and addresses stay."),
        ("4", "Double-check for PII", "A rule-based check blocks the lease if anything risky survived masking."),
        ("5", "AI extraction", "Amazon Nova Pro, behind a Bedrock Guardrail, returns 11 fields with confidence and page."),
        ("6", "Review and alerts", "Low-confidence leases go to a person. Approval schedules 90- and 30-day renewal alerts."),
    ]
    rows = "".join(f'<div class="lad-how"><div class="i">{n}</div><div><div class="h">{h}</div>'
                   f'<div class="d">{d}</div></div></div>' for n, h, d in steps)
    st.markdown(f'<div class="lad-card"><div class="lad-eyebrow">What happens to your file</div>{rows}</div>',
                unsafe_allow_html=True)

st.markdown("### Live pipeline")


@st.fragment(run_every=3)
def live_status():
    uploads = st.session_state.uploads
    if not uploads:
        st.markdown('<div class="lad-empty"><div class="big">📄</div><b>No uploads yet in this session</b><br/>'
                    '<span class="lad-muted">Upload a PDF or run a sample above to watch it move through each stage '
                    'in real time.</span></div>', unsafe_allow_html=True)
        return
    for u in uploads[:12]:
        item = aws.get_lease(u["id"]) or {"status": "UPLOADED"}
        status = item.get("status", "UPLOADED")
        done = status in style.TERMINAL
        took = style.elapsed(item.get("createdAt"), item.get("updatedAt") if done else None)
        with st.container(border=True):
            top_l, top_r = st.columns([5, 2])
            top_l.markdown(f"**{style.esc(u['name'])}** &nbsp; {style.badge(status)}", unsafe_allow_html=True)
            top_r.markdown(f'<div style="text-align:right" class="lad-muted">'
                           f'{"Finished in" if done else "Running for"} <b>{took or "-"}</b></div>',
                           unsafe_allow_html=True)
            st.markdown(style.stepper(item), unsafe_allow_html=True)
            reason = f" · reason {item['statusReason']}" if item.get("statusReason") and status != "PENDING_REVIEW" else ""
            st.markdown(f'<span class="lad-muted">{style.esc(style.explain(status))}{style.esc(reason)}</span>',
                        unsafe_allow_html=True)
            if item.get("piiMaskedCounts"):
                chips = "".join(style.chip(f"{k} × {v} masked", "dark") for k, v in item["piiMaskedCounts"].items())
                st.markdown(chips, unsafe_allow_html=True)
            fields = item.get("fields") or {}
            if status == "APPROVED":
                who = "auto-approved (all fields ≥ 0.85)" if item.get("approvedBy") == "auto" else "approved by a reviewer"
                st.markdown(style.facts([
                    ("Tenant", item.get("tenant")),
                    ("Property", item.get("propertyAddress")),
                    ("Base rent", (fields.get("base_rent") or {}).get("value")),
                    ("Renewal notice deadline", item.get("renewalNoticeDeadline")),
                    ("90-day alert", item.get("alert90At") or "skipped (date passed)"),
                    ("30-day alert", item.get("alert30At") or "skipped (date passed)"),
                ]), unsafe_allow_html=True)
                st.caption(f"Lease {u['id'][:8]} · {who}")
            elif status == "PENDING_REVIEW":
                flagged = len(item.get("lowConfidenceFields") or [])
                c1, c2 = st.columns([4, 1])
                c1.markdown(f'<span class="lad-muted">{flagged} of 11 fields need a person to confirm them.</span>',
                            unsafe_allow_html=True)
                if c2.button("Review now", key=f"rv_{u['id']}", type="primary", icon=":material/fact_check:",
                             width="stretch"):
                    st.session_state.review_selected = u["id"]
                    st.switch_page("views/review.py")


live_status()
style.footer()
