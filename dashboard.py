"""Streamlit dashboard.  Run:  streamlit run dashboard.py"""
import io

import pandas as pd
import plotly.express as px
import streamlit as st

from app import db
from app.ingest import MappingError, clean_inventory, list_mappings, read_raw
from app.pipeline import run_import, seed_demo

st.set_page_config(page_title="Inventory Integration Platform", page_icon="📦", layout="wide")

st.markdown(
    """
    <style>
      .block-container {padding-top: 2rem; max-width: 1200px;}
      h1, h2, h3 {letter-spacing: -0.02em; font-weight: 600;}
      [data-testid="stMetric"] {background: #14181d; border: 1px solid #232932;
                                border-radius: 10px; padding: 14px 16px;}
      [data-testid="stMetricLabel"] {color: #8b93a0;}
      .muted {color: #8b93a0; font-size: 0.9rem;}
    </style>
    """,
    unsafe_allow_html=True,
)

PLOT = dict(template="plotly_dark")
TRANSPARENT = dict(paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)")
GREEN, AMBER, RED = "#4ade80", "#fbbf24", "#f87171"


@st.cache_resource
def get_conn():
    conn = db.connect()
    seed_demo(conn)  # first visit: load the three sample files so the app is never empty
    return conn


conn = get_conn()
mappings = {m["name"]: m for m in list_mappings()}

# ---------------- header + sidebar ----------------
st.title("Customer Inventory Integration")
st.markdown(
    '<p class="muted">Messy customer exports in, one clean inventory out. '
    "Each customer has a mapping file; every import is validated, logged and auditable.</p>",
    unsafe_allow_html=True,
)

with st.sidebar:
    st.subheader("Demo")
    st.caption("Resets the database to the three sample customers.")
    if st.button("Reset demo data", width="stretch"):
        db.reset_all(conn)
        seed_demo(conn)
        st.rerun()
    st.divider()
    st.subheader("Customers")
    for name, m in mappings.items():
        st.caption(f"**{name}** · dates `{m['date_format']}`")

tab_over, tab_import, tab_inv, tab_hist = st.tabs(["Overview", "Import", "Inventory", "History & data quality"])

# ---------------- overview ----------------
with tab_over:
    s = db.summary(conn)
    c = st.columns(5)
    c[0].metric("Customers", s["customers"])
    c[1].metric("Parts tracked", f"{s['parts']:,}")
    c[2].metric("Units on hand", f"{s['units']:,}")
    c[3].metric("Inventory value (cost)", f"${s['inventory_cost_value']:,.0f}")
    c[4].metric("Low-stock parts", s["low_stock_parts"])

    inv = db.inventory_df(conn)
    if inv.empty:
        st.info("No data yet. Use the Import tab or Reset demo data in the sidebar.")
    else:
        left, right = st.columns(2)
        by_cust = inv.groupby("customer", as_index=False).agg(units=("quantity", "sum"))
        fig = px.bar(by_cust, x="customer", y="units", title="Units on hand by customer", **PLOT)
        fig.update_traces(marker_color=GREEN)
        fig.update_layout(xaxis_title=None, yaxis_title=None, height=340, **TRANSPARENT)
        left.plotly_chart(fig, width="stretch")

        low = inv[inv["quantity"] <= db.LOW_STOCK_THRESHOLD][["customer", "part_number", "description", "quantity"]]
        right.markdown(f"**Low stock** (quantity ≤ {db.LOW_STOCK_THRESHOLD})")
        right.dataframe(low, hide_index=True, width="stretch", height=300)

# ---------------- import ----------------
with tab_import:
    st.markdown("**1. Pick the customer and upload their export**")
    cust_name = st.selectbox("Customer", list(mappings), label_visibility="collapsed")
    mapping = mappings[cust_name]
    st.caption("Expected columns: " + ", ".join(f"`{c}`" for c in mapping["columns"]))
    upload = st.file_uploader("CSV export", type=["csv"], label_visibility="collapsed")

    if upload is not None:
        data = upload.getvalue()
        try:
            raw = read_raw(io.BytesIO(data))
            result = clean_inventory(raw, mapping)
        except MappingError as exc:
            st.error(f"{exc}")
            st.stop()
        except Exception as exc:  # unreadable file, empty file, bad encoding
            st.error(f"Could not read this file as CSV: {exc}")
            st.stop()

        st.markdown("**2. Review before loading**")
        m = st.columns(4)
        m[0].metric("Rows read", result.rows_read)
        m[1].metric("Will load", len(result.clean))
        m[2].metric("Rejected", result.rows_rejected)
        m[3].metric("Warnings", result.rows_warned)

        a, b = st.columns(2)
        a.caption("Customer's raw file")
        a.dataframe(raw.head(8), hide_index=True, width="stretch")
        b.caption("Standard format after mapping and cleaning")
        b.dataframe(
            result.clean.drop(columns="source_row").head(8), hide_index=True, width="stretch"
        )

        if not result.issues.empty:
            st.caption("Issues found (error = row rejected, warning = row loaded)")
            st.dataframe(result.issues, hide_index=True, width="stretch")

        st.markdown("**3. Load into the database**")
        if st.button("Load into database", type="primary"):
            summary = run_import(conn, mapping["slug"], io.BytesIO(data), upload.name)
            st.success(
                f"Import #{summary['run_id']} done: {summary['rows_inserted']} new, "
                f"{summary['rows_updated']} updated, {summary['rows_stale']} skipped as stale, "
                f"{summary['rows_rejected']} rejected."
            )

# ---------------- inventory ----------------
with tab_inv:
    f1, f2, f3 = st.columns([2, 3, 1.5])
    options = {"All customers": None} | {n: m["slug"] for n, m in mappings.items()}
    pick = f1.selectbox("Customer filter", list(options))
    term = f2.text_input("Search part number or description")
    only_low = f3.checkbox("Low stock only")
    inv = db.inventory_df(conn, options[pick], term or None, only_low)
    st.caption(f"{len(inv)} parts")
    st.dataframe(
        inv.drop(columns="slug"),
        hide_index=True,
        width="stretch",
        column_config={
            "unit_cost": st.column_config.NumberColumn("unit cost", format="$%.2f"),
            "retail_price": st.column_config.NumberColumn("retail price", format="$%.2f"),
        },
    )
    st.download_button("Download CSV", inv.to_csv(index=False), "inventory.csv", "text/csv")

# ---------------- history & quality ----------------
with tab_hist:
    runs = db.imports_df(conn)
    if runs.empty:
        st.info("No imports yet.")
    else:
        st.markdown("**Import history**")
        st.dataframe(runs, hide_index=True, width="stretch")

        q = runs.assign(label=runs["run_id"].astype(str) + " · " + runs["customer"])
        q = q.melt(id_vars="label", value_vars=["rows_rejected", "rows_warned"], var_name="type", value_name="rows")
        q["type"] = q["type"].map({"rows_rejected": "Rejected", "rows_warned": "Warnings"})
        fig = px.bar(
            q, x="label", y="rows", color="type", barmode="group",
            color_discrete_map={"Rejected": RED, "Warnings": AMBER},
            title="Data quality by import", **PLOT,
        )
        fig.update_layout(xaxis_title=None, yaxis_title=None, height=320, legend_title=None, **TRANSPARENT)
        st.plotly_chart(fig, width="stretch")

        st.markdown("**Issue log**")
        sev = st.multiselect("Severity", ["error", "warning"], default=["error", "warning"])
        issues = db.issues_df(conn)
        st.dataframe(issues[issues["severity"].isin(sev)], hide_index=True, width="stretch")
