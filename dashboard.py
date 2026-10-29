import os
import io
import gzip
import streamlit as st
import pandas as pd
import plotly.express as px

st.set_page_config(
    page_title="UPPCL Master Billing MRI & HV Analysis",
    page_icon="⚡",
    layout="wide",
    initial_sidebar_state="expanded"
)

# Custom CSS for Enhanced Readability & Legibility
st.markdown("""
<style>
    /* Metric Card Styling */
    div[data-testid="stMetricValue"] {
        font-size: 26px !important;
        font-weight: 700 !important;
        color: #0f2b48 !important;
    }
    div[data-testid="stMetricLabel"] {
        font-size: 14px !important;
        font-weight: 600 !important;
        color: #4b5563 !important;
    }
    /* Dataframe Header and Row Typography */
    .dataframe th {
        font-size: 14px !important;
        font-weight: 700 !important;
        background-color: #f1f5f9 !important;
        color: #1e293b !important;
    }
    .dataframe td {
        font-size: 13px !important;
        font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, Helvetica, Arial, sans-serif !important;
    }
    .stDownloadButton button {
        background-color: #0284c7 !important;
        color: white !important;
        font-weight: 600 !important;
        border-radius: 6px !important;
    }
</style>
""", unsafe_allow_html=True)

# File Paths
OUTPUT_DIR = os.path.join(os.path.dirname(__file__), "output")
DISCOM_CSV = os.path.join(OUTPUT_DIR, "discom_summary_092026.csv")
DIV_CSV = os.path.join(OUTPUT_DIR, "division_summary_092026.csv")
GRAN_CSV = os.path.join(OUTPUT_DIR, "mri_hv_granular_092026.csv")
DOSSIERS_DIR = os.path.join(OUTPUT_DIR, "consumer_dossiers")

@st.cache_data
def load_data():
    if not os.path.exists(DISCOM_CSV) or not os.path.exists(DIV_CSV) or not os.path.exists(GRAN_CSV):
        return None, None, None
    discom_df = pd.read_csv(DISCOM_CSV)
    div_df = pd.read_csv(DIV_CSV)
    gran_df = pd.read_csv(GRAN_CSV)
    return discom_df, div_df, gran_df

st.title("⚡ UPPCL Master Billing Analysis — MRI & HV Cycles")
st.caption("Billing Month: **September 2026 (092026)** | Conditions: `OPR_FLG == 'Y'`, `LOAD >= 5 kW`, `BILL_CYC_CD in ('MRI', 'HV')`, Paid = `TOTAL_PAY_AMT`, CA: `INF_BILL == 'N'` & `0 <= CA <= LOAD * 10,000`")

discom_df, div_df, gran_df = load_data()

if discom_df is None or div_df is None or gran_df is None:
    st.warning("⚠️ Processed summary datasets not found. Please run `python mri_discom_analyzer.py` first to generate the datasets.")
    if st.button("Run Extraction Pipeline Now"):
        with st.spinner("Processing 615 master billing files across 14 CPU cores..."):
            os.system("python mri_discom_analyzer.py")
            st.rerun()
    st.stop()

# ----------------- 1. CLEAN DROPDOWN FILTERS (SIDEBAR) -----------------
st.sidebar.header("🔍 Dropdown Navigation Filters")

# 1.1 DISCOM Dropdown
discom_options = ["All DISCOMs"] + sorted(gran_df["discom"].dropna().unique().tolist())
sel_discom = st.sidebar.selectbox("DISCOM:", options=discom_options, index=0)

if sel_discom == "All DISCOMs":
    df_step1 = gran_df.copy()
else:
    df_step1 = gran_df[gran_df["discom"] == sel_discom].copy()

# 1.2 ZONE Dropdown (Cascading)
zone_options = ["All Zones"] + sorted(df_step1["zone"].dropna().unique().tolist())
sel_zone = st.sidebar.selectbox("ZONE:", options=zone_options, index=0)

if sel_zone == "All Zones":
    df_step2 = df_step1.copy()
else:
    df_step2 = df_step1[df_step1["zone"] == sel_zone].copy()

# 1.3 CIRCLE Dropdown (Cascading)
circle_options = ["All Circles"] + sorted(df_step2["circle"].dropna().unique().tolist())
sel_circle = st.sidebar.selectbox("CIRCLE:", options=circle_options, index=0)

if sel_circle == "All Circles":
    df_step3 = df_step2.copy()
else:
    df_step3 = df_step2[df_step2["circle"] == sel_circle].copy()

# 1.4 DIVISION Dropdown (Cascading)
div_options = ["All Divisions"] + sorted(df_step3["division_name"].dropna().unique().tolist())
sel_div = st.sidebar.selectbox("DIVISION:", options=div_options, index=0)

if sel_div == "All Divisions":
    df_step4 = df_step3.copy()
else:
    df_step4 = df_step3[df_step3["division_name"] == sel_div].copy()

# 1.5 LOAD CATEGORY Dropdown
load_cat_options = ["All Load Categories", "5 to 9 kW", "Above 9 to 50 kW", "Above 50 kW"]
sel_load_cat = st.sidebar.selectbox("LOAD CATEGORY:", options=load_cat_options, index=0)

if sel_load_cat == "All Load Categories":
    df_step5 = df_step4.copy()
else:
    df_step5 = df_step4[df_step4["load_category"] == sel_load_cat].copy()

# 1.6 SUPPLY TYPE Dropdown
supply_type_options = ["All Supply Types"] + sorted(df_step5["supply_type"].dropna().unique().tolist())
sel_supply_type = st.sidebar.selectbox("SUPPLY TYPE:", options=supply_type_options, index=0)

if sel_supply_type == "All Supply Types":
    df_step6 = df_step5.copy()
else:
    df_step6 = df_step5[df_step5["supply_type"] == sel_supply_type].copy()

# 1.7 CONNECTION STATUS (CON_STATUS) Dropdown
status_options = ["All Statuses"] + sorted(df_step6["con_status"].dropna().unique().tolist())
sel_status = st.sidebar.selectbox("CONNECTION STATUS (CON_STATUS):", options=status_options, index=0)

if sel_status == "All Statuses":
    df_filtered = df_step6.copy()
else:
    df_filtered = df_step6[df_step6["con_status"] == sel_status].copy()

# ----------------- 2. DYNAMIC READABLE KPI CARDS -----------------
total_consumers = int(df_filtered["matching_consumers"].sum())
paying_consumers = int(df_filtered["paying_consumers"].sum())
total_paid = float(df_filtered["total_paid_amt"].sum())
ca_consumers = int(df_filtered["ca_consumers"].sum())
total_ca = float(df_filtered["current_assessment"].sum())
total_outst = float(df_filtered["total_outstanding"].sum())

paid_cr = total_paid / 1e7
ca_cr = total_ca / 1e7
outst_cr = total_outst / 1e7
compliance_pct = (paying_consumers / total_consumers * 100) if total_consumers > 0 else 0.0

col1, col2, col3, col4, col5 = st.columns(5)
with col1:
    st.metric("Matching Consumers (MRI & HV)", f"{total_consumers:,}", f"Scope: {sel_discom}")
with col2:
    st.metric("Paying Consumers", f"{paying_consumers:,}", f"{compliance_pct:.1f}% Payment Ratio")
with col3:
    st.metric("Total Paid Amount", f"₹ {paid_cr:,.2f} Cr", f"₹ {total_paid:,.2f}")
with col4:
    st.metric("Current Assessment", f"₹ {ca_cr:,.2f} Cr", f"{ca_consumers:,} Normal Bills")
with col5:
    st.metric("Total Outstanding", f"₹ {outst_cr:,.2f} Cr", "Net Arrears Due")

st.markdown("---")

tab1, tab2, tab3, tab4 = st.tabs([
    "📊 DISCOM & Zone Summary", 
    "🏢 Division Master Breakdown & Dossiers", 
    "⚡ Category & Supply Type Breakdown",
    "📋 Extraction Criteria & Rules"
])

# ----------------- TAB 1: DISCOM & ZONE SUMMARY WITH GRAND TOTAL -----------------
with tab1:
    st.subheader("DISCOM-Wise Aggregate Summary (with Grand Total)")
    
    discom_agg = df_filtered.groupby("discom", as_index=False).agg({
        "matching_consumers": "sum",
        "paying_consumers": "sum",
        "total_paid_amt": "sum",
        "ca_consumers": "sum",
        "current_assessment": "sum",
        "total_outstanding": "sum"
    })
    
    discom_agg["Paid (Cr)"] = (discom_agg["total_paid_amt"] / 1e7).round(2)
    discom_agg["Current Assmt (Cr)"] = (discom_agg["current_assessment"] / 1e7).round(2)
    discom_agg["Total Outst (Cr)"] = (discom_agg["total_outstanding"] / 1e7).round(2)
    discom_agg["Payment Compliance %"] = ((discom_agg["paying_consumers"] / discom_agg["matching_consumers"]) * 100).round(1)

    # Append Grand Total Row
    gt_discom = pd.DataFrame([{
        "discom": "GRAND TOTAL",
        "matching_consumers": total_consumers,
        "paying_consumers": paying_consumers,
        "total_paid_amt": total_paid,
        "ca_consumers": ca_consumers,
        "current_assessment": total_ca,
        "total_outstanding": total_outst,
        "Paid (Cr)": round(paid_cr, 2),
        "Current Assmt (Cr)": round(ca_cr, 2),
        "Total Outst (Cr)": round(outst_cr, 2),
        "Payment Compliance %": round(compliance_pct, 1)
    }])
    
    full_discom_table = pd.concat([discom_agg, gt_discom], ignore_index=True)

    # Format for high readability
    disp_discom = full_discom_table.copy()
    disp_discom["matching_consumers"] = disp_discom["matching_consumers"].map("{:,}".format)
    disp_discom["paying_consumers"] = disp_discom["paying_consumers"].map("{:,}".format)
    disp_discom["total_paid_amt"] = disp_discom["total_paid_amt"].map("₹ {:,.2f}".format)
    disp_discom["Paid (Cr)"] = disp_discom["Paid (Cr)"].map("₹ {:,.2f} Cr".format)
    disp_discom["Current Assmt (Cr)"] = disp_discom["Current Assmt (Cr)"].map("₹ {:,.2f} Cr".format)
    disp_discom["Total Outst (Cr)"] = disp_discom["Total Outst (Cr)"].map("₹ {:,.2f} Cr".format)
    disp_discom["Payment Compliance %"] = disp_discom["Payment Compliance %"].map("{:.1f}%".format)

    st.dataframe(
        disp_discom[[
            "discom", "matching_consumers", "paying_consumers", "Payment Compliance %",
            "Paid (Cr)", "Current Assmt (Cr)", "Total Outst (Cr)", "total_paid_amt"
        ]],
        use_container_width=True,
        hide_index=True
    )

    c1, c2 = st.columns(2)
    with c1:
        if len(discom_agg) > 0:
            fig_c = px.bar(
                discom_agg,
                x="discom",
                y=["matching_consumers", "paying_consumers"],
                barmode="group",
                title="Matching vs Paying Consumers by DISCOM",
                labels={"value": "Consumer Count", "variable": "Metric"},
                color_discrete_sequence=["#1f77b4", "#2ca02c"]
            )
            st.plotly_chart(fig_c, use_container_width=True)

    with c2:
        if len(discom_agg) > 0:
            fig_f = px.bar(
                discom_agg,
                x="discom",
                y=["Paid (Cr)", "Current Assmt (Cr)", "Total Outst (Cr)"],
                barmode="group",
                title="Revenue Metrics by DISCOM (₹ in Crores)",
                labels={"value": "Amount (₹ Crores)", "variable": "Financial Dimension"},
                color_discrete_sequence=["#2ca02c", "#ff7f0e", "#d62728"]
            )
            st.plotly_chart(fig_f, use_container_width=True)

# ----------------- TAB 2: DIVISION BREAKDOWN & SUPERSET DOSSIER DOWNLOADS -----------------
with tab2:
    st.subheader("Division Hierarchy Breakdown & Superset Dossier Downloads")
    st.caption(r"Each division below represents verified `MRI` & `HV` consumers with sanctioned load $\ge 5$ kW. Download the complete 154+ column consumer list using the download tool below.")
    
    div_agg = df_filtered.groupby(
        ["discom", "zone", "circle", "division_code", "division_name", "district"], 
        as_index=False
    ).agg({
        "matching_consumers": "sum",
        "paying_consumers": "sum",
        "total_paid_amt": "sum",
        "current_assessment": "sum",
        "total_outstanding": "sum"
    })
    
    div_agg["Paid (Cr)"] = (div_agg["total_paid_amt"] / 1e7).round(2)
    div_agg["CA (Cr)"] = (div_agg["current_assessment"] / 1e7).round(2)
    div_agg["Outst (Cr)"] = (div_agg["total_outstanding"] / 1e7).round(2)
    div_agg["Compliance %"] = ((div_agg["paying_consumers"] / div_agg["matching_consumers"]) * 100).round(1)

    # Append Grand Total Row
    gt_div = pd.DataFrame([{
        "discom": "ALL",
        "zone": "STATEWIDE",
        "circle": "STATEWIDE",
        "division_code": "GRAND TOTAL",
        "division_name": "GRAND TOTAL",
        "district": "STATEWIDE",
        "matching_consumers": total_consumers,
        "paying_consumers": paying_consumers,
        "total_paid_amt": total_paid,
        "current_assessment": total_ca,
        "total_outstanding": total_outst,
        "Paid (Cr)": round(paid_cr, 2),
        "CA (Cr)": round(ca_cr, 2),
        "Outst (Cr)": round(outst_cr, 2),
        "Compliance %": round(compliance_pct, 1)
    }])
    
    full_div_table = pd.concat([div_agg, gt_div], ignore_index=True)

    # Format for display
    div_disp = full_div_table.copy()
    div_disp["matching_consumers"] = div_disp["matching_consumers"].map("{:,}".format)
    div_disp["paying_consumers"] = div_disp["paying_consumers"].map("{:,}".format)
    div_disp["total_paid_amt"] = div_disp["total_paid_amt"].map("₹ {:,.2f}".format)
    div_disp["current_assessment"] = div_disp["current_assessment"].map("₹ {:,.2f}".format)
    div_disp["total_outstanding"] = div_disp["total_outstanding"].map("₹ {:,.2f}".format)
    div_disp["Paid (Cr)"] = div_disp["Paid (Cr)"].map("₹ {:,.2f} Cr".format)
    div_disp["CA (Cr)"] = div_disp["CA (Cr)"].map("₹ {:,.2f} Cr".format)
    div_disp["Outst (Cr)"] = div_disp["Outst (Cr)"].map("₹ {:,.2f} Cr".format)
    div_disp["Compliance %"] = div_disp["Compliance %"].map("{:.1f}%".format)

    st.dataframe(div_disp, use_container_width=True, hide_index=True)

    st.markdown("---")
    st.subheader("📥 Download Superset Consumer Dossier (All 154+ Columns)")
    
    down_col1, down_col2 = st.columns(2)
    with down_col1:
        st.write("##### Download Division Consumer Dossier:")
        # List of divisions currently in filtered view
        valid_div_codes = sorted([c for c in div_agg["division_code"].unique() if c != "GRAND TOTAL"])
        div_mapping_dict = dict(zip(div_agg["division_code"], div_agg["division_name"]))
        
        if valid_div_codes:
            selected_download_div = st.selectbox(
                "Select Division to Download:", 
                options=valid_div_codes,
                format_func=lambda x: f"{x} — {div_mapping_dict.get(x, x)}"
            )
            
            dossier_file = os.path.join(DOSSIERS_DIR, f"{selected_download_div}_consumers.csv.gz")
            if os.path.exists(dossier_file):
                with open(dossier_file, "rb") as f:
                    # Decompress for clean direct CSV download
                    decompressed_csv = gzip.decompress(f.read())
                    st.download_button(
                        f"⬇️ Download {selected_download_div} Consumer Dossier (CSV)",
                        data=decompressed_csv,
                        file_name=f"{selected_download_div}_MRI_HV_Consumers_Superset.csv",
                        mime="text/csv"
                    )
            else:
                st.info(f"Dossier file for {selected_download_div} is being prepared by extraction pipeline.")
        else:
            st.write("No divisions match the current filter selection.")

    with down_col2:
        st.write("##### Download Filtered Hierarchy Table:")
        csv_exp = full_div_table.to_csv(index=False).encode('utf-8')
        st.download_button(
            "⬇️ Download Current Filtered Summary Table (CSV)",
            data=csv_exp,
            file_name="filtered_division_hierarchy_with_grand_total.csv",
            mime="text/csv"
        )

# ----------------- TAB 3: CATEGORY & SUPPLY TYPE WITH GRAND TOTAL -----------------
with tab3:
    st.subheader("Breakdowns with Grand Total")
    
    col_a, col_b = st.columns(2)
    with col_a:
        st.write("##### Load Category Breakdown:")
        load_agg = df_filtered.groupby("load_category", as_index=False).agg({
            "matching_consumers": "sum",
            "paying_consumers": "sum",
            "total_paid_amt": "sum",
            "current_assessment": "sum",
            "total_outstanding": "sum"
        })
        load_agg["Paid (Cr)"] = (load_agg["total_paid_amt"] / 1e7).round(2)
        load_agg["CA (Cr)"] = (load_agg["current_assessment"] / 1e7).round(2)
        load_agg["Outst (Cr)"] = (load_agg["total_outstanding"] / 1e7).round(2)
        
        gt_load = pd.DataFrame([{
            "load_category": "GRAND TOTAL",
            "matching_consumers": total_consumers,
            "paying_consumers": paying_consumers,
            "total_paid_amt": total_paid,
            "current_assessment": total_ca,
            "total_outstanding": total_outst,
            "Paid (Cr)": round(paid_cr, 2),
            "CA (Cr)": round(ca_cr, 2),
            "Outst (Cr)": round(outst_cr, 2)
        }])
        full_load = pd.concat([load_agg, gt_load], ignore_index=True)
        disp_load = full_load.copy()
        disp_load["matching_consumers"] = disp_load["matching_consumers"].map("{:,}".format)
        disp_load["paying_consumers"] = disp_load["paying_consumers"].map("{:,}".format)
        disp_load["Paid (Cr)"] = disp_load["Paid (Cr)"].map("₹ {:,.2f} Cr".format)
        disp_load["CA (Cr)"] = disp_load["CA (Cr)"].map("₹ {:,.2f} Cr".format)
        disp_load["Outst (Cr)"] = disp_load["Outst (Cr)"].map("₹ {:,.2f} Cr".format)
        
        st.dataframe(disp_load[["load_category", "matching_consumers", "paying_consumers", "Paid (Cr)", "CA (Cr)", "Outst (Cr)"]], use_container_width=True, hide_index=True)

    with col_b:
        st.write("##### Connection Status (CON_STATUS) Breakdown:")
        cs_agg = df_filtered.groupby("con_status", as_index=False).agg({
            "matching_consumers": "sum",
            "paying_consumers": "sum",
            "total_paid_amt": "sum",
            "total_outstanding": "sum"
        })
        cs_agg["Paid (Cr)"] = (cs_agg["total_paid_amt"] / 1e7).round(2)
        cs_agg["Outst (Cr)"] = (cs_agg["total_outstanding"] / 1e7).round(2)
        
        gt_cs = pd.DataFrame([{
            "con_status": "GRAND TOTAL",
            "matching_consumers": total_consumers,
            "paying_consumers": paying_consumers,
            "total_paid_amt": total_paid,
            "total_outstanding": total_outst,
            "Paid (Cr)": round(paid_cr, 2),
            "Outst (Cr)": round(outst_cr, 2)
        }])
        full_cs = pd.concat([cs_agg, gt_cs], ignore_index=True)
        disp_cs = full_cs.copy()
        disp_cs["matching_consumers"] = disp_cs["matching_consumers"].map("{:,}".format)
        disp_cs["paying_consumers"] = disp_cs["paying_consumers"].map("{:,}".format)
        disp_cs["Paid (Cr)"] = disp_cs["Paid (Cr)"].map("₹ {:,.2f} Cr".format)
        disp_cs["Outst (Cr)"] = disp_cs["Outst (Cr)"].map("₹ {:,.2f} Cr".format)
        
        st.dataframe(disp_cs[["con_status", "matching_consumers", "paying_consumers", "Paid (Cr)", "Outst (Cr)"]], use_container_width=True, hide_index=True)

    st.markdown("---")
    st.write("##### Top 20 Supply Types (with Grand Total):")
    st_agg = df_filtered.groupby("supply_type", as_index=False).agg({
        "matching_consumers": "sum",
        "paying_consumers": "sum",
        "total_paid_amt": "sum",
        "current_assessment": "sum",
        "total_outstanding": "sum"
    }).sort_values(by="matching_consumers", ascending=False).head(20)
    
    st_agg["Paid (Cr)"] = (st_agg["total_paid_amt"] / 1e7).round(2)
    st_agg["CA (Cr)"] = (st_agg["current_assessment"] / 1e7).round(2)
    st_agg["Outst (Cr)"] = (st_agg["total_outstanding"] / 1e7).round(2)
    
    gt_st = pd.DataFrame([{
        "supply_type": "GRAND TOTAL (ALL SUPPLY TYPES)",
        "matching_consumers": total_consumers,
        "paying_consumers": paying_consumers,
        "total_paid_amt": total_paid,
        "current_assessment": total_ca,
        "total_outstanding": total_outst,
        "Paid (Cr)": round(paid_cr, 2),
        "CA (Cr)": round(ca_cr, 2),
        "Outst (Cr)": round(outst_cr, 2)
    }])
    full_st = pd.concat([st_agg, gt_st], ignore_index=True)
    disp_st = full_st.copy()
    disp_st["matching_consumers"] = disp_st["matching_consumers"].map("{:,}".format)
    disp_st["paying_consumers"] = disp_st["paying_consumers"].map("{:,}".format)
    disp_st["Paid (Cr)"] = disp_st["Paid (Cr)"].map("₹ {:,.2f} Cr".format)
    disp_st["CA (Cr)"] = disp_st["CA (Cr)"].map("₹ {:,.2f} Cr".format)
    disp_st["Outst (Cr)"] = disp_st["Outst (Cr)"].map("₹ {:,.2f} Cr".format)
    
    st.dataframe(disp_st[["supply_type", "matching_consumers", "paying_consumers", "Paid (Cr)", "CA (Cr)", "Outst (Cr)"]], use_container_width=True, hide_index=True)

# ----------------- TAB 4: CRITERIA & RULES -----------------
with tab4:
    st.subheader("Operational & Regulatory Criteria")
    st.markdown("""
    This analysis strictly evaluates the monthly master billing registers under `D:\\Master Data\\092026`:
    
    1. **Operational Status (`OPR_FLG == 'Y'`):**
       - Captures energized, active power connections.
    
    2. **Contracted Load (`LOAD >= 5 kW`):**
       - Captures connections having sanctioned load of 5 kW, 5 kVA, or 5 BHP and above.
    
    3. **Billing Cycles (`BILL_CYC_CD in ('MRI', 'HV')`):**
       - Isolates strictly the **`MRI`** (Meter Reading Instrument) and **`HV`** (High Voltage) billing cycles.
       - Excludes manual Spot Billing (`SBM`), quarterly cycles (`QB01`), and smart meter AMR cycles (`MD01`, `MD03`).
    
    4. **Paid Realization (`TOTAL_PAY_AMT`):**
       - Represents authentic payment receipts realized in the September 2026 billing master.
    
    5. **Current Assessment (`CURRENT_ASSESSMENT`):**
       - **Normal Bills Only:** `INF_BILL == 'N'` (excludes infructuous/defective bills `INF_BILL != 'N'`).
       - **Dynamic Outlier Ceiling:** Excludes negative adjustments ($< 0$) and values exceeding $\\text{LOAD} \\times ₹10,000$ per month ($0 \\le \\text{CA} \\le \\text{LOAD} \\times 10,000$).
    
    6. **Total Outstanding (`TOTAL_OUTSTANDING`):**
       - Represents authentic cumulative arrears and outstanding dues.
    
    7. **Administrative Hierarchy Mapping:**
       - All division codes (`Div_Code`) mapped to `Zone Name`, `Circle Name`, `Division Name`, and `District` using `D:\\Division Name Mapping\\UPPCL Division Code Mapping.xlsx` (`Major Divisions`).
    
    8. **Superset Consumer Dossiers:**
       - Full 154-column raw master records + 7 hierarchy attributes exported per division for audit and verification.
    """)
