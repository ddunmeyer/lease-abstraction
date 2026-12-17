import streamlit as st

from common.fields import CONFIDENCE_THRESHOLD, DATE_FIELDS, FIELDS, parse_iso
from lease_ui import aws, style

identity = aws.whoami()
style.apply("Review queue", identity)
style.sidebar(identity)
style.page_title("Step 2", "Review low-confidence leases",
                 f"Fields under {CONFIDENCE_THRESHOLD:.2f} confidence are flagged in red. Check them against the page "
                 "shown, correct anything wrong, then approve. Approval is signed with your AWS identity and schedules "
                 "the 90- and 30-day renewal alerts.")

# result of the last approval (shown once, after the rerun)
if done := st.session_state.pop("last_approval", None):
    st.success(f"**{done['tenant']}** approved. "
               f"{len(done['changed'])} field(s) corrected. Renewal alerts: 90-day **{done['a90'] or 'skipped'}**, "
               f"30-day **{done['a30'] or 'skipped'}**.", icon=":material/task_alt:")

pending = aws.leases_by_status("PENDING_REVIEW")
if not pending:
    st.markdown('<div class="lad-empty"><div class="big">✅</div><b>You are all caught up</b><br/>'
                '<span class="lad-muted">No leases are waiting for review. Run the "Vague draft" sample on the '
                'Upload page to see one arrive here.</span></div>', unsafe_allow_html=True)
    style.footer()
    st.stop()

ids = [p["leaseId"] for p in pending]
if st.session_state.get("review_selected") not in ids:
    st.session_state.review_selected = ids[0]
selected = st.session_state.review_selected

queue_col, detail_col = st.columns([1, 3], gap="large")

with queue_col:
    st.markdown(f'<div class="lad-eyebrow">Queue · {len(pending)} waiting</div>', unsafe_allow_html=True)
    for p in pending:
        lid = p["leaseId"]
        flagged = len(p.get("lowConfidenceFields") or [])
        waited = style.elapsed(p.get("updatedAt"))
        key = f"queue_sel_{lid}" if lid == selected else f"queue_{lid}"
        label = f"**{p.get('tenant') or 'Unknown tenant'}**\n\n{flagged} flagged · waiting {waited}"
        if st.button(label, key=key, width="stretch"):
            st.session_state.review_selected = lid
            st.rerun()

lease = next(p for p in pending if p["leaseId"] == selected)
lid = lease["leaseId"]
fields = lease.get("fields") or {}
low = set(lease.get("lowConfidenceFields") or [])

with detail_col:
    head_l, head_r = st.columns([3, 1])
    head_l.markdown(f"### {style.esc(lease.get('tenant') or 'Unknown tenant')}")
    head_l.markdown(f"{style.badge('PENDING_REVIEW')} &nbsp; <span class='lad-muted'>"
                    f"{style.esc(lease.get('propertyAddress') or 'Address not found')} · lease {lid[:8]} · "
                    f"{lease.get('pageCount', '-')} page(s)</span>", unsafe_allow_html=True)
    confident = len(FIELDS) - len(low)
    head_r.markdown(f'<div class="lad-card" style="text-align:center"><div class="lad-days">{confident}/{len(FIELDS)}</div>'
                    f'<div class="lad-muted">fields confident</div></div>', unsafe_allow_html=True)
    st.progress(confident / len(FIELDS))
    if lease.get("piiMaskedCounts"):
        st.markdown("".join(style.chip(f"{k} × {v} masked before AI", "dark")
                            for k, v in lease["piiMaskedCounts"].items()), unsafe_allow_html=True)

    only_flagged = st.toggle("Show only fields that need review", value=False, key=f"only_{lid}")

    changes, errors = {}, []
    for name, label in FIELDS.items():
        f = fields.get(name) or {}
        original = f.get("value") or ""
        conf = float(f.get("confidence") or 0)
        flagged = name in low or conf < CONFIDENCE_THRESHOLD
        widget_key = f"rv_{lid}_{name}"
        current = st.session_state.get(widget_key, original)
        edited = (current or "").strip() != original.strip()
        if only_flagged and not flagged and not edited:
            continue
        box = "edited" if edited else ("flag" if flagged else "ok")
        with st.container(key=f"{box}_{lid}_{name}"):
            in_col, meta_col = st.columns([3.2, 1.3])
            with in_col:
                kwargs = dict(value=original, key=widget_key,
                              placeholder="YYYY-MM-DD" if name in DATE_FIELDS else "Not found in the lease")
                if name in style.LONG_FIELDS:
                    value = st.text_area(label, height=76, **kwargs)
                else:
                    value = st.text_input(label, **kwargs)
            with meta_col:
                tag = ("Edited", "dark") if edited else (("Needs review", "red") if flagged else ("Confident", ""))
                page = f.get("page")
                st.markdown(f'<div style="height:1.6rem"></div>{style.chip(tag[0], tag[1])}'
                            f'{style.chip(f"page {page}" if page else "no page")}{style.conf_bar(conf)}',
                            unsafe_allow_html=True)
        value = (value or "").strip()
        if name in DATE_FIELDS and value and parse_iso(value) is None:
            errors.append(f"{label}: use YYYY-MM-DD")
        if value != original.strip():
            changes[name] = value or None

    st.markdown("")
    act_l, act_r = st.columns([3, 1])
    if errors:
        act_l.error(" · ".join(errors), icon=":material/error:")
    else:
        act_l.markdown(f'<span class="lad-muted">{len(changes)} change(s) will be saved. '
                       f'Approved by <b>{style.esc(identity)}</b> (from your signed AWS request).</span>',
                       unsafe_allow_html=True)
    if act_r.button("Approve lease", type="primary", icon=":material/task_alt:", disabled=bool(errors),
                    width="stretch", key=f"approve_{lid}"):
        with st.spinner("Approving and scheduling renewal alerts..."):
            ok, payload = aws.approve(lid, changes)
        if ok:
            st.session_state.last_approval = {
                "tenant": (changes.get("tenant") or lease.get("tenant") or "Lease"),
                "changed": payload.get("changedFields") or [],
                "a90": payload.get("alert90At"), "a30": payload.get("alert30At")}
            st.session_state.pop("review_selected", None)
            aws.status_counts.clear()
            st.rerun()
        else:
            st.error(f"Approve failed: {payload.get('error') or payload.get('message') or payload}")

style.footer()
