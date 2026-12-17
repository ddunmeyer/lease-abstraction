from datetime import date

import pandas as pd
import streamlit as st

from common.fields import DATE_FIELDS, FIELDS, parse_iso
from lease_ui import aws, style

identity = aws.whoami()
style.apply("Lease portfolio", identity)
style.sidebar(identity)
style.page_title("Step 3", "Lease portfolio and renewal alerts",
                 "Every approved lease, with its renewal notice deadline and the one-time alerts scheduled 90 and 30 "
                 "days before it. Missing a notice deadline can cost the renewal, so it is tracked, not the lease end date.")

if done := st.session_state.pop("last_correction", None):
    st.success(f"Correction saved. Alerts now: 90-day **{done['a90'] or 'skipped'}**, 30-day **{done['a30'] or 'skipped'}**.",
               icon=":material/event_available:")

approved = aws.leases_by_status("APPROVED")
if not approved:
    st.markdown('<div class="lad-empty"><div class="big">🏢</div><b>No approved leases yet</b><br/>'
                '<span class="lad-muted">Run a sample on the Upload page. Clean leases are approved automatically.'
                '</span></div>', unsafe_allow_html=True)
    style.footer()
    st.stop()


def who(arn: str | None) -> str:
    return "-" if not arn else ("Auto" if arn == "auto" else arn.rsplit("/", 1)[-1])


today = date.today()
rows = []
for l in approved:
    deadline = l.get("renewalNoticeDeadline")
    rows.append({
        "Tenant": l.get("tenant") or "-",
        "Property": l.get("propertyAddress") or "-",
        "Notice deadline": parse_iso(deadline),
        "Days left": style.days_until(deadline),
        "90-day alert": parse_iso(l.get("alert90At")),
        "30-day alert": parse_iso(l.get("alert30At")),
        "Approved by": who(l.get("approvedBy")),
        "Lease id": l["leaseId"][:8],
        "_id": l["leaseId"],
    })

future = sorted([r for r in rows if r["Days left"] is not None and r["Days left"] >= 0], key=lambda r: r["Days left"])
alerts = sum(1 for r in rows for k in ("90-day alert", "30-day alert") if r[k] and r[k] > today)
within_year = sum(1 for r in future if r["Days left"] <= 365)
nxt = future[0] if future else None
style.kpis([
    (len(rows), "Approved leases", f"{sum(r['Approved by'] == 'Auto' for r in rows)} auto-approved", style.GREEN),
    (alerts, "Alerts scheduled", "One-time EventBridge schedules", style.BLACK),
    (within_year, "Deadlines in 12 months", "Renewal notice deadlines", style.AMBER),
    (f"{nxt['Days left']} days" if nxt else "-", "Next notice deadline",
     f"{nxt['Tenant'][:28]}" if nxt else "None upcoming", style.RED),
])

st.markdown("### Upcoming notice deadlines")
seen, cards = set(), []
for r in future:  # one card per lease (re-running a sample creates duplicate records)
    k = (r["Tenant"], r["Notice deadline"])
    if k not in seen:
        seen.add(k)
        cards.append(r)
cards = cards[:4]
if cards:
    cols = st.columns(len(cards))
    for col, r in zip(cols, cards):
        color = style.urgency_color(r["Days left"])
        a90 = r["90-day alert"].isoformat() if r["90-day alert"] else "skipped"
        a30 = r["30-day alert"].isoformat() if r["30-day alert"] else "skipped"
        col.markdown(f"""
        <div class="lad-urgency" style="border-left-color:{color}">
          <div class="lad-days" style="color:{color}">{r['Days left']}<span style="font-size:.8rem"> days</span></div>
          <div style="font-weight:700;margin-top:6px">{style.esc(r['Tenant'])}</div>
          <div class="lad-muted">Notice due {r['Notice deadline'].isoformat()}</div>
          <div class="lad-muted">Alerts: {a90} · {a30}</div>
        </div>""", unsafe_allow_html=True)
else:
    st.caption("No upcoming notice deadlines.")

st.markdown("### All approved leases")
query = st.text_input("Search tenant or property", placeholder="Search tenant or property",
                      label_visibility="collapsed")
df = pd.DataFrame(rows).sort_values("Notice deadline", na_position="last")
if query:
    q = query.lower()
    df = df[df["Tenant"].str.lower().str.contains(q, regex=False) | df["Property"].str.lower().str.contains(q, regex=False)]
table = df.drop(columns=["_id"]).reset_index(drop=True)


def stripe(row):
    return ["background-color: #F2F2F2" if row.name % 2 else "" for _ in row]


st.dataframe(
    table.style.apply(stripe, axis=1), hide_index=True, width="stretch",
    column_config={
        "Tenant": st.column_config.TextColumn(width="medium"),
        "Property": st.column_config.TextColumn(width="large"),
        "Notice deadline": st.column_config.DateColumn(format="YYYY-MM-DD"),
        "Days left": st.column_config.NumberColumn(format="%d"),
        "90-day alert": st.column_config.DateColumn(format="YYYY-MM-DD"),
        "30-day alert": st.column_config.DateColumn(format="YYYY-MM-DD"),
        "Approved by": st.column_config.TextColumn(width="small"),
        "Lease id": st.column_config.TextColumn(width="small"),
    },
)
st.caption(f"{len(table)} of {len(rows)} leases. Alert dates already in the past are skipped and show as empty.")

st.markdown("### Lease detail")
options = df["_id"].tolist() or [r["_id"] for r in rows]
label_for = {r["_id"]: f"{r['Tenant']} · {r['Property']}" for r in rows}
choice = st.selectbox("Choose a lease", options=options, format_func=lambda i: label_for.get(i, i))
lease = next(l for l in approved if l["leaseId"] == choice)
lf = lease.get("fields") or {}

with st.container(border=True):
    st.markdown(f"#### {style.esc(lease.get('tenant') or '-')}")
    st.markdown(f"{style.badge('APPROVED')} &nbsp; <span class='lad-muted'>approved by "
                f"{style.esc(who(lease.get('approvedBy')))} · {style.esc((lease.get('approvedAt') or '')[:10])} · "
                f"lease {choice[:8]}</span>", unsafe_allow_html=True)
    for i in range(0, len(FIELDS), 2):
        cols = st.columns(2, gap="large")
        for col, (name, label) in zip(cols, list(FIELDS.items())[i:i + 2]):
            f = lf.get(name) or {}
            src = "corrected by reviewer" if f.get("source") == "reviewer" else (f"page {f['page']}" if f.get("page") else "no page")
            col.markdown(f'<div class="lad-fieldblock"><div class="lad-fact"><div class="k">{style.esc(label)}</div>'
                         f'<div class="val">{style.esc(f.get("value") or "-")}</div></div>'
                         f'{style.conf_bar(float(f.get("confidence") or 0))}'
                         f'<div class="lad-muted" style="font-size:.74rem">{style.esc(src)}</div></div>',
                         unsafe_allow_html=True)

    with st.expander("Correct this lease (updates the renewal alerts)", icon=":material/edit:"):
        with st.form(f"correct_{choice}", border=False):
            changes = {}
            cols = st.columns(2, gap="large")
            for i, (name, label) in enumerate(FIELDS.items()):
                original = (lf.get(name) or {}).get("value") or ""
                kwargs = dict(value=original, key=f"cx_{choice}_{name}",
                              placeholder="YYYY-MM-DD" if name in DATE_FIELDS else None)
                with cols[i % 2]:
                    new = (st.text_area(label, height=76, **kwargs) if name in style.LONG_FIELDS
                           else st.text_input(label, **kwargs))
                new = (new or "").strip()
                if new != original.strip():
                    changes[name] = new or None
            save = st.form_submit_button("Save correction and update alerts", type="primary",
                                         icon=":material/save:")
        if save:
            bad = [FIELDS[n] for n in changes if n in DATE_FIELDS and changes[n] and parse_iso(changes[n]) is None]
            if bad:
                st.error("Use YYYY-MM-DD for: " + ", ".join(bad))
            elif not changes:
                st.info("Nothing changed.")
            else:
                ok, payload = aws.approve(choice, changes)
                if ok:
                    st.session_state.last_correction = {"a90": payload.get("alert90At"), "a30": payload.get("alert30At")}
                    aws.status_counts.clear()
                    st.rerun()
                else:
                    st.error(f"Correction failed: {payload.get('error') or payload}")

style.footer()
