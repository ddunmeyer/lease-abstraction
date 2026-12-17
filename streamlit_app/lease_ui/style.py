"""Design system for the Lease Abstraction Demo: brand header, KPI cards, pipeline stepper,
confidence bars, badges and footer. Colours: red #E30613, black, white, light grey #F2F2F2, mid grey #6E6E6E.
"""
import base64
import html
import pathlib
from datetime import date, datetime, timezone

import streamlit as st

RED, BLACK, WHITE, LIGHT, MID = "#E30613", "#000000", "#FFFFFF", "#F2F2F2", "#6E6E6E"
GREEN, AMBER = "#1E7B34", "#B86E00"
AUTHOR = "David Dunmeyer"
ASSETS = pathlib.Path(__file__).resolve().parents[1] / "assets"
LOGO_NAMES = ("logo.svg", "logo.png")

STATUS = {
    "UPLOADED": ("Uploaded", MID, "Waiting for the upload to register"),
    "SCANNING": ("Scanning", BLACK, "GuardDuty is scanning the file for malware"),
    "PROCESSING": ("Processing", BLACK, "Reading text, masking PII and extracting fields"),
    "INFECTED": ("Infected", RED, "Malware found. The file stays locked in quarantine."),
    "SCAN_FAILED": ("Scan failed", RED, "The file could not be scanned, so it stays locked in quarantine."),
    "BLOCKED_PII": ("Blocked: PII", RED, "Sensitive identifiers remained after masking. Nothing more was sent to the model."),
    "BLOCKED_INJECTION": ("Blocked", RED, "The guardrail flagged possible prompt injection."),
    "FAILED": ("Failed", RED, "The pipeline hit an error. See the CloudWatch dashboard."),
    "PENDING_REVIEW": ("Needs review", AMBER, "Some fields are below 0.85 confidence and need a person to check them."),
    "APPROVED": ("Approved", GREEN, "Fields stored and renewal alerts scheduled."),
}
BAD = {"INFECTED", "SCAN_FAILED", "BLOCKED_PII", "BLOCKED_INJECTION", "FAILED"}
TERMINAL = BAD | {"PENDING_REVIEW", "APPROVED"}

# fields whose values are sentences: edited in wrapping text areas so nothing is cut off or overlapped
LONG_FIELDS = {"property_address", "rent_escalation", "renewal_option", "termination_rights"}

STAGES = ["Uploaded", "Malware scan", "Read & OCR", "Mask PII", "AI extraction", "Human review", "Approved"]

CSS = f"""
<style>
  :root {{ --red:{RED}; --black:{BLACK}; --light:{LIGHT}; --mid:{MID}; --green:{GREEN}; --amber:{AMBER}; }}
  html, body, [class*="css"], .stMarkdown, button, input, textarea {{
      font-family: "Segoe UI", "Helvetica Neue", Arial, sans-serif; }}
  header[data-testid="stHeader"] {{ background: transparent; height: 0; }}
  .block-container {{ padding-top: 1.1rem; padding-bottom: 1rem; max-width: 1280px; }}
  h1, h2, h3 {{ color: var(--black); letter-spacing: -.2px; }}

  /* ---------- brand header ---------- */
  .lad-hero {{ background: var(--black); color: #fff; border-radius: 10px; padding: 18px 26px;
               display: flex; align-items: center; justify-content: space-between; gap: 18px;
               position: relative; overflow: hidden; margin-bottom: 18px;
               box-shadow: 0 6px 24px rgba(0,0,0,.18); }}
  .lad-hero::after {{ content: ""; position: absolute; left: 0; right: 0; bottom: 0; height: 4px; background: var(--red); }}
  .lad-hero::before {{ content: ""; position: absolute; right: -60px; top: -80px; width: 260px; height: 260px;
                       border-radius: 50%; background: radial-gradient(circle, rgba(227,6,19,.35), rgba(227,6,19,0) 70%); }}
  .lad-brand {{ display: flex; align-items: center; gap: 18px; z-index: 1; }}
  .lad-brand img {{ height: 34px; width: auto; display: block; }}
  .lad-monogram {{ font-family: "Segoe UI", "Helvetica Neue", Arial, sans-serif;
                   font-weight: 800; font-size: 3rem; line-height: 1; letter-spacing: -1px; color: #fff; display: block;
                   padding: 0 4px; text-shadow: 0 2px 10px rgba(227,6,19,.45); }}
  .lad-divider {{ width: 1px; height: 38px; background: rgba(255,255,255,.28); }}
  .lad-title {{ font-size: 1.32rem; font-weight: 700; line-height: 1.15; color: #fff; margin: 0; }}
  .lad-sub {{ font-size: .83rem; color: #C9C9C9; margin-top: 3px; }}
  .lad-hero-right {{ display: flex; gap: 8px; align-items: center; z-index: 1; flex-wrap: wrap; justify-content: flex-end; }}
  .lad-pill {{ border: 1px solid rgba(255,255,255,.3); color: #fff; border-radius: 999px; padding: 4px 12px;
               font-size: .76rem; white-space: nowrap; }}
  .lad-pill.red {{ background: var(--red); border-color: var(--red); font-weight: 700; }}
  .lad-dot {{ display: inline-block; width: 8px; height: 8px; border-radius: 50%; background: #3DDC84;
              margin-right: 6px; box-shadow: 0 0 0 3px rgba(61,220,132,.25); }}

  .lad-page-title {{ font-size: 1.7rem; font-weight: 750; margin: 4px 0 2px 0; }}
  .lad-lede {{ color: var(--mid); font-size: .96rem; margin-bottom: 14px; }}
  .lad-muted {{ color: var(--mid); font-size: .86rem; }}
  .lad-eyebrow {{ color: var(--red); font-size: .72rem; font-weight: 800; letter-spacing: 1.4px; text-transform: uppercase; }}

  /* ---------- KPI cards ---------- */
  .lad-kpis {{ display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 12px; margin: 6px 0 18px 0; }}
  .lad-kpi {{ background: var(--light); border-radius: 10px; padding: 14px 16px; border-top: 4px solid var(--mid);
              transition: transform .15s ease, box-shadow .15s ease; }}
  .lad-kpi:hover {{ transform: translateY(-2px); box-shadow: 0 6px 18px rgba(0,0,0,.08); }}
  .lad-kpi .v {{ font-size: clamp(1.3rem, 2.4vw, 1.9rem); font-weight: 800; color: var(--black); line-height: 1.1; }}
  .lad-kpi .l {{ font-size: .78rem; font-weight: 700; color: var(--black); text-transform: uppercase; letter-spacing: .6px; margin-top: 4px; }}
  .lad-kpi .s {{ font-size: .78rem; color: var(--mid); margin-top: 2px; }}

  /* ---------- badges & chips ---------- */
  .lad-badge {{ display: inline-flex; align-items: center; gap: 6px; padding: 3px 11px; border-radius: 999px; color: #fff;
                font-size: .74rem; font-weight: 750; letter-spacing: .4px; text-transform: uppercase; vertical-align: middle; }}
  .lad-badge::before {{ content: ""; width: 6px; height: 6px; border-radius: 50%; background: rgba(255,255,255,.85); }}
  .lad-chip {{ display: inline-block; padding: 2px 9px; border-radius: 6px; font-size: .76rem; border: 1px solid #D6D6D6;
               color: var(--black); background: #fff; margin: 2px 6px 2px 0; white-space: nowrap; }}
  .lad-chip.red {{ border-color: var(--red); color: var(--red); font-weight: 700; background: #FFF4F5; }}
  .lad-chip.dark {{ background: var(--black); color: #fff; border-color: var(--black); }}

  /* ---------- pipeline stepper ---------- */
  .lad-steps {{ display: flex; align-items: flex-start; margin: 10px 0 4px 0; }}
  .lad-step {{ flex: 1; text-align: center; position: relative; min-width: 0; }}
  .lad-step:not(:last-child)::after {{ content: ""; position: absolute; top: 14px; left: calc(50% + 17px);
               width: calc(100% - 34px); height: 3px; background: #DADADA; border-radius: 2px; }}
  .lad-step.done:not(:last-child)::after {{ background: var(--black); }}
  .lad-step .c {{ width: 30px; height: 30px; border-radius: 50%; margin: 0 auto; display: flex; align-items: center;
                  justify-content: center; font-size: .8rem; font-weight: 800; background: #fff; color: var(--mid);
                  border: 2px solid #D0D0D0; position: relative; z-index: 1; }}
  .lad-step.done .c {{ background: var(--black); border-color: var(--black); color: #fff; }}
  .lad-step.active .c {{ border-color: var(--red); color: var(--red); animation: ladpulse 1.4s ease-out infinite; }}
  .lad-step.error .c {{ background: var(--red); border-color: var(--red); color: #fff; }}
  .lad-step.review .c {{ background: var(--amber); border-color: var(--amber); color: #fff; }}
  .lad-step.final .c {{ background: var(--green); border-color: var(--green); color: #fff; }}
  .lad-step.skip .c {{ background: #fff; border-style: dashed; color: var(--mid); }}
  .lad-step .t {{ font-size: .72rem; margin-top: 6px; color: var(--mid); line-height: 1.15; padding: 0 2px; }}
  .lad-step.done .t, .lad-step.final .t {{ color: var(--black); }}
  .lad-step.active .t, .lad-step.error .t {{ color: var(--red); font-weight: 700; }}
  .lad-step.review .t {{ color: var(--amber); font-weight: 700; }}
  @keyframes ladpulse {{ 0% {{ box-shadow: 0 0 0 0 rgba(227,6,19,.45); }} 100% {{ box-shadow: 0 0 0 12px rgba(227,6,19,0); }} }}

  /* ---------- confidence bar ---------- */
  .lad-conf {{ display: flex; flex-wrap: nowrap; align-items: center; gap: 6px; margin-top: 6px; width: 100%; }}
  .lad-conf .bar {{ flex: 1 1 auto; height: 7px; background: #E4E4E4; border-radius: 4px; overflow: hidden; min-width: 0; }}
  .lad-conf .bar > div {{ height: 100%; border-radius: 4px; }}
  .lad-conf .n {{ flex: 0 0 auto; font-size: .78rem; font-weight: 700; text-align: right; }}

  /* ---------- cards ---------- */
  .lad-card {{ background: var(--light); border-radius: 10px; padding: 14px 16px; }}
  .lad-facts {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(170px, 1fr)); gap: 10px 18px; margin-top: 8px; }}
  .lad-fact .k {{ font-size: .7rem; text-transform: uppercase; letter-spacing: .7px; color: var(--mid); font-weight: 700; }}
  .lad-fact .val {{ font-size: .92rem; color: var(--black); font-weight: 600; word-break: break-word; }}
  .lad-fieldblock {{ padding: 10px 0 12px 0; border-bottom: 1px solid #EFEFEF; }}
  .lad-how {{ display: flex; gap: 12px; padding: 9px 0; border-bottom: 1px solid #E6E6E6; }}
  .lad-how:last-child {{ border-bottom: 0; }}
  .lad-how .i {{ flex: 0 0 30px; height: 30px; border-radius: 8px; background: var(--black); color: #fff;
                 display: flex; align-items: center; justify-content: center; font-weight: 800; font-size: .8rem; }}
  .lad-how .h {{ font-weight: 700; font-size: .9rem; }}
  .lad-how .d {{ color: var(--mid); font-size: .8rem; line-height: 1.35; }}
  .lad-urgency {{ border-left: 5px solid var(--mid); background: #fff; border-radius: 8px; padding: 10px 14px;
                  box-shadow: 0 1px 4px rgba(0,0,0,.08); margin-bottom: 8px; }}
  .lad-days {{ font-size: 1.5rem; font-weight: 800; line-height: 1; }}
  .lad-empty {{ text-align: center; padding: 42px 20px; background: var(--light); border-radius: 12px; }}
  .lad-empty .big {{ font-size: 2.2rem; }}

  /* field rows in review */
  [class*="st-key-flag_"] {{ background: #FFF4F5; border: 1px solid #F6C6CA; border-left: 5px solid var(--red);
                             border-radius: 8px; padding: 8px 12px 4px 12px; }}
  [class*="st-key-ok_"] {{ background: #fff; border: 1px solid #ECECEC; border-left: 5px solid #D9D9D9;
                           border-radius: 8px; padding: 8px 12px 4px 12px; }}
  [class*="st-key-edited_"] {{ background: #fff; border: 1px solid #ECECEC; border-left: 5px solid var(--black);
                               border-radius: 8px; padding: 8px 12px 4px 12px; }}
  [class*="st-key-queue_sel"] button {{ border: 2px solid var(--red) !important; background: #FFF4F5 !important; }}
  [class*="st-key-samplerow_"] {{ border-bottom: 1px solid #ECECEC; padding: 6px 0; }}
  [class*="st-key-samplerow_"]:last-of-type {{ border-bottom: 0; }}
  [class*="st-key-sample_"] button {{ white-space: nowrap; }}
  [class*="st-key-queue_"] button {{ text-align: left; justify-content: flex-start; height: auto; min-height: 64px;
                                     padding: 10px 12px; }}
  [class*="st-key-queue_"] button * {{ white-space: normal !important; overflow: visible !important;
                                       text-overflow: clip !important; text-align: left; }}
  [class*="st-key-queue_"] button p {{ display: block !important; margin: 0 0 3px 0; line-height: 1.3; font-size: .86rem; }}
  [class*="st-key-queue_"] button p:last-child {{ color: var(--mid); font-size: .78rem; }}
  [class*="st-key-queue_"] button .stMarkdownEllipsis {{ display: block !important; }}

  /* sidebar */
  [data-testid="stSidebar"] {{ background: var(--light); }}
  [data-testid="stSidebarNav"] a {{ border-radius: 8px; }}
  [data-testid="stSidebarNav"] a[aria-current="page"] {{ background: #fff; border-left: 4px solid var(--red);
                                                         box-shadow: 0 1px 4px rgba(0,0,0,.06); }}
  [data-testid="stSidebarNav"] a[aria-current="page"] span {{ color: var(--red); font-weight: 750; }}
  .lad-side-card {{ background: #fff; border-radius: 10px; padding: 12px 14px; font-size: .82rem; color: var(--black);
                    border: 1px solid #E3E3E3; margin-top: 6px; }}
  .lad-side-card b {{ font-weight: 700; }}

  /* inputs: never let Streamlit's "Press Enter to submit" hint overlap typed text */
  [data-testid="InputInstructions"] {{ display: none !important; }}
  .stTextInput input, .stTextArea textarea {{ text-overflow: ellipsis; }}
  .stTextArea textarea {{ line-height: 1.4; resize: vertical; }}

  /* buttons & inputs */
  .stButton button, .stFormSubmitButton button, .stDownloadButton button {{ border-radius: 8px; font-weight: 650; }}
  .stButton button[kind="primary"], .stFormSubmitButton button[kind="primaryFormSubmit"] {{
      background: var(--red); border-color: var(--red); box-shadow: 0 3px 10px rgba(227,6,19,.25); }}
  .stButton button[kind="primary"]:hover {{ filter: brightness(.92); }}
  [data-testid="stFileUploaderDropzone"] {{ border: 2px dashed #C9C9C9; border-radius: 10px; background: #fff; padding: 22px; }}
  [data-testid="stFileUploaderDropzone"]:hover {{ border-color: var(--red); background: #FFF8F8; }}
  [data-testid="stVerticalBlockBorderWrapper"] {{ border-radius: 10px; }}

  .lad-footer {{ margin-top: 34px; padding: 16px 0 6px 0; border-top: 1px solid #E3E3E3; color: var(--mid);
                 font-size: .78rem; display: flex; justify-content: space-between; flex-wrap: wrap; gap: 8px; }}
  .lad-footer b {{ color: var(--black); }}
  @media (max-width: 760px) {{
    .lad-kpis {{ grid-template-columns: repeat(2, minmax(0, 1fr)); }}
    .lad-hero {{ flex-direction: column; align-items: flex-start; }}
    .lad-step .t {{ font-size: .6rem; }}
  }}
</style>
"""


def esc(v) -> str:
    return html.escape("" if v is None else str(v))


def logo_path() -> pathlib.Path | None:
    for name in LOGO_NAMES:
        p = ASSETS / name
        if p.exists():
            return p
    return None


@st.cache_data(show_spinner=False)
def _logo_data_uri(path: str, mtime: float) -> str:
    p = pathlib.Path(path)
    mime = "image/svg+xml" if p.suffix == ".svg" else "image/png"
    return f"data:{mime};base64,{base64.b64encode(p.read_bytes()).decode()}"


def brand_html() -> str:
    p = logo_path()
    if p:
        return f'<img src="{_logo_data_uri(str(p), p.stat().st_mtime)}" alt="Logo"/>'
    return '<span class="lad-monogram" aria-label="EMG">EMG</span>'  # bold "EMG" wordmark


def apply(page: str, identity: str = "", region: str = "us-east-1") -> None:
    st.markdown(CSS, unsafe_allow_html=True)
    who = f'<span class="lad-pill"><span class="lad-dot"></span>{esc(identity)} · {esc(region)}</span>' if identity else ""
    st.markdown(f"""
    <div class="lad-hero">
      <div class="lad-brand">{brand_html()}<div class="lad-divider"></div>
        <div><div class="lad-title">Lease Abstraction Demo</div>
             <div class="lad-sub">AI-assisted lease abstraction with security built in · {esc(page)}</div></div>
      </div>
      <div class="lad-hero-right">{who}<span class="lad-pill red">Demo by {AUTHOR}</span></div>
    </div>""", unsafe_allow_html=True)


def page_title(eyebrow: str, title: str, lede: str) -> None:
    st.markdown(f'<div class="lad-eyebrow">{esc(eyebrow)}</div><div class="lad-page-title">{esc(title)}</div>'
                f'<div class="lad-lede">{esc(lede)}</div>', unsafe_allow_html=True)


def footer() -> None:
    st.markdown(f"""
    <div class="lad-footer">
      <span>Lease Abstraction Demo · a demo by <b>{AUTHOR}</b> · synthetic data only</span>
      <span>AWS GuardDuty · Textract · Comprehend · Bedrock (Nova Pro + Guardrails) · Step Functions · DynamoDB</span>
    </div>""", unsafe_allow_html=True)


def kpis(cards: list[tuple]) -> None:
    """cards: [(value, label, sub, accent_color)]"""
    html_cards = "".join(
        f'<div class="lad-kpi" style="border-top-color:{c[3]}"><div class="v">{esc(c[0])}</div>'
        f'<div class="l">{esc(c[1])}</div><div class="s">{esc(c[2])}</div></div>' for c in cards)
    st.markdown(f'<div class="lad-kpis">{html_cards}</div>', unsafe_allow_html=True)


def badge(status: str) -> str:
    label, color, _ = STATUS.get(status, (status.replace("_", " ").title(), MID, ""))
    return f'<span class="lad-badge" style="background:{color}">{esc(label)}</span>'


def explain(status: str) -> str:
    return STATUS.get(status, ("", "", ""))[2]


def chip(text: str, kind: str = "") -> str:
    return f'<span class="lad-chip {kind}">{esc(text)}</span>'


def conf_bar(conf: float) -> str:
    pct = max(0, min(100, round(conf * 100)))
    color = GREEN if conf >= 0.85 else (AMBER if conf >= 0.5 else RED)
    return (f'<div class="lad-conf"><div class="bar"><div style="width:{pct}%;background:{color}"></div></div>'
            f'<span class="n" style="color:{color}">{conf:.2f}</span></div>')


def stage_state(item: dict) -> tuple[int, str]:
    """Return (stage index, state) where state is active|error|review|final."""
    status = item.get("status", "UPLOADED")
    if status == "UPLOADED":
        return 0, "active"
    if status == "SCANNING":
        return 1, "active"
    if status in ("INFECTED", "SCAN_FAILED"):
        return 1, "error"
    progress = 4 if item.get("fields") else (4 if item.get("maskedKey") else 2)
    if status == "PROCESSING":
        return progress, "active"
    if status == "BLOCKED_PII":
        return (3 if str(item.get("statusReason", "")).startswith("REGEX") else 4), "error"
    if status == "BLOCKED_INJECTION":
        return 4, "error"
    if status == "FAILED":
        return progress, "error"
    if status == "PENDING_REVIEW":
        return 5, "review"
    if status == "APPROVED":
        return 6, "final"
    return 0, "active"


def stepper(item: dict) -> str:
    idx, state = stage_state(item)
    auto = item.get("status") == "APPROVED" and item.get("approvedBy") == "auto"
    parts = []
    for i, name in enumerate(STAGES):
        if i < idx:
            cls, mark = "done", "✓"
            if i == 5 and auto:
                cls, mark, name = "done skip", "–", "Review (auto)"
        elif i == idx:
            cls = {"active": "active", "error": "error", "review": "review", "final": "final"}[state]
            mark = {"active": str(i + 1), "error": "!", "review": "?", "final": "✓"}[state]
        else:
            cls, mark = "", str(i + 1)
        parts.append(f'<div class="lad-step {cls}"><div class="c">{mark}</div><div class="t">{esc(name)}</div></div>')
    return f'<div class="lad-steps">{"".join(parts)}</div>'


def facts(pairs: list[tuple[str, str]]) -> str:
    cells = "".join(f'<div class="lad-fact"><div class="k">{esc(k)}</div><div class="val">{esc(v or "-")}</div></div>'
                    for k, v in pairs)
    return f'<div class="lad-facts">{cells}</div>'


def elapsed(start_iso: str | None, end_iso: str | None = None) -> str:
    if not start_iso:
        return ""
    try:
        start = datetime.fromisoformat(start_iso.replace("Z", "+00:00"))
        end = datetime.fromisoformat(end_iso.replace("Z", "+00:00")) if end_iso else datetime.now(timezone.utc)
    except ValueError:
        return ""
    secs = max(0, int((end - start).total_seconds()))
    return f"{secs}s" if secs < 120 else f"{secs // 60}m {secs % 60}s" if secs < 3600 else f"{secs // 3600}h {secs % 3600 // 60}m"


def days_until(iso: str | None) -> int | None:
    try:
        return (date.fromisoformat(iso) - date.today()).days if iso else None
    except ValueError:
        return None


def urgency_color(days: int | None) -> str:
    if days is None:
        return MID
    if days < 0:
        return MID
    return RED if days <= 90 else AMBER if days <= 180 else GREEN


def sidebar(identity: str) -> None:
    with st.sidebar:
        st.markdown(f"""
        <div class="lad-side-card"><div class="lad-eyebrow">Demo</div>
          <b>Lease Abstraction Demo</b><br/>Built by <b>{AUTHOR}</b><br/>
          <span class="lad-muted">Synthetic leases only. Values shown come from PII-masked text.</span></div>
        <div class="lad-side-card"><span class="lad-dot"></span><b>Connected</b> to AWS<br/>
          <span class="lad-muted">Identity {esc(identity)} · us-east-1<br/>Stack LeaseAbstractionStack</span></div>
        """, unsafe_allow_html=True)
