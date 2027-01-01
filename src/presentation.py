"""Layout and visuals for the Streamlit workspace. All dynamic text is escaped."""
from html import escape
from pathlib import Path
from urllib.parse import quote

import pandas as pd
import streamlit as st

CSS = Path(__file__).with_name("workspace.css")

# Small, local line illustrations keep the app independent of external icon services.
ICONS = {
    "logo": '<path d="M6 21V3h12v18l-3-2-3 2-3-2z"/><path d="M9 7h6m-6 4h3m-2 4 2 2 4-4"/>',
    "scan": '<path d="M3 8V4h4m10 0h4v4M3 16v4h4m10 0h4v-4M2 12h20M8 8h8m-8 8h5"/>',
    "match": '<rect x="3" y="3" width="13" height="17" rx="2"/><path d="M7 7h5m-5 4h3m-3 4h2"/><circle cx="16" cy="15" r="4.5"/><path d="m19.5 18.5 3 3"/>',
    "check": '<path d="M12 2 3 6v5c0 5 4 9 9 11 5-2 9-6 9-11V6z"/><path d="m8 12 3 3 5-6"/>',
    "info": '<circle cx="12" cy="12" r="9"/><path d="M12 16v-4m0-4h.01"/>',
    "file": '<path d="M5 21V3h9l5 5v13zM14 3v6h5M9 13h6m-6 4h4"/>',
}


def icon(name):
    svg = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24" fill="none" '
           'stroke="black" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round">'
           + ICONS[name] + '</svg>')
    return f"""<i aria-hidden="true" class="iq-icon" style="mask-image:url('data:image/svg+xml,{quote(svg)}')"></i>"""


def masthead(configured):
    st.html(CSS)
    status = "Image extraction configured" if configured else "PDF text extraction only"
    st.html(f"""
        <div class="iq-brand">
          <div class="iq-mark">{icon("logo")}</div>
          <h1>Invoice<span>IQ</span></h1>
          <div class="iq-area">Accounts payable</div>
          <div class="iq-service {'iq-enabled' if configured else ''}">{status}</div>
        </div>""")


def page_intro(title, description):
    st.html(f'<div class="iq-intro"><h2>{escape(title)}</h2><p>{escape(description)}</p></div>')


def upload_guide():
    steps = [
        ("scan", "Extract details", "Read digital PDFs locally or send scans for image extraction when you choose."),
        ("match", "Match purchase orders", "Compare supplier, quantity and GST-inclusive totals against available balances."),
        ("check", "Review and record", "Resolve discrepancies and record approvals for this session."),
    ]
    rows = "".join(
        f'<li><span>{icon(symbol)}</span><div><strong>{title}</strong><p>{body}</p></div></li>'
        for symbol, title, body in steps
    )
    st.html(f'<aside class="iq-guide"><h3>How it works</h3><ol>{rows}</ol></aside>')


def upload_specs():
    st.html(f'<div class="iq-specs">{icon("file")} One invoice per PDF <span>·</span> '
            'Up to 10 pages <span>·</span> 10 MB per file</div>')


def session_notice():
    st.html(f'<div class="iq-notice">{icon("info")}<span><strong>Demo workspace</strong> '
            'Use synthetic invoices only. Approvals and review notes stay in this session.</span></div>')


def invoice_identity(entry):
    inv = entry.invoice
    title = escape(inv.vendor_name or "Unknown supplier")
    number = escape(inv.invoice_number or "Number missing")
    st.html(f'<div class="iq-identity"><strong>{title}</strong><span>{number} · {escape(entry.method)}</span></div>')


def field_list(title, rows):
    """Labels and values wrap independently on narrow review panels."""
    fields = "".join(
        f'<div><dt>{escape(label)}</dt><dd>{escape(str(value)) if value is not None else "—"}</dd></div>'
        for label, value in rows
    )
    st.html(f'<div class="iq-fields"><strong>{escape(title)}</strong><dl>{fields}</dl></div>')


def summary_cards(entries):
    labels = [("APPROVED", "Approved"), ("MANUAL_REVIEW", "Manual review"),
              ("REJECTED", "Rejected"), ("DUPLICATE", "Duplicate")]
    counts = {code: sum(e.status == code for e in entries) for code, _ in labels}
    counts["INCOMPLETE"] = len(entries) - sum(counts.values())
    cards = "".join(
        f'<div class="iq-count iq-{code.lower()}"><span>{label}</span><strong>{counts[code]}</strong></div>'
        for code, label in [*labels, ("INCOMPLETE", "Incomplete")]
    )
    st.html(f'<div class="iq-summary">{cards}</div>')


def status_table(rows, **kwargs):
    """Keep decision codes intact for sorting and export. Style their display values."""
    colors = {
        "APPROVED": ("#056649", "#ebf8f2"),
        "MANUAL_REVIEW": ("#935405", "#fff5df"),
        "REJECTED": ("#a92840", "#fff0f2"),
        "DUPLICATE": ("#6938bc", "#f3efff"),
        "PAID": ("#274ab1", "#eff4ff"),
        "OPEN": ("#056649", "#ebf8f2"),
    }

    def style(value):
        text, fill = colors.get(value, ("#435572", "#f3f6fc"))
        return f"color: {text}; background-color: {fill}"

    frame = pd.DataFrame(rows)
    if not frame.empty:
        frame = (frame.style.map(style, subset=["Status"])
                 .format({"Status": lambda value: value.replace("_", " ").capitalize()}, na_rep="—"))
    st.dataframe(frame, hide_index=True, width="stretch", row_height=39, **kwargs)


def utilization(repo, orders, balances, format_money):
    rows = []
    for order in orders:
        used, available = balances[order.po_id]
        percent = min(100, max(0, float(100 * used / order.gross_amount)))
        tone = "all" if not available else "high" if percent >= 80 else "normal"
        rows.append(f"""
          <li>
            <div class="iq-supplier"><strong>{escape(order.po_id)}</strong>
              <span>{escape(repo.vendors[order.vendor_id].legal_name)}</span></div>
            <div class="iq-bar iq-{tone}">
              <div><i style="width:{percent:.3f}%"></i></div><span>{percent:.0f}%</span>
            </div>
            <div class="iq-funds"><strong>{format_money(available)} left</strong>
              <span>{format_money(used)} of {format_money(order.gross_amount)} used</span></div>
          </li>""")
    st.html('<ul class="iq-usage">' + ''.join(rows) + '</ul>')
