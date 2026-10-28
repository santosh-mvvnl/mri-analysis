import os
import streamlit as st
import pandas as pd
import plotly.express as px

st.set_page_config(
    page_title="UPPCL Master Billing Non-MD Analysis",
    page_icon="⚡",
    layout="wide",
    initial_sidebar_state="expanded"
)

# File Paths
OUTPUT_DIR = os.path.join(os.path.dirname(__file__), "output")
DISCOM_CSV = os.path.join(OUTPUT_DIR, "discom_summary_092026.csv")
DIV_CSV = os.path.join(OUTPUT_DIR, "division_summary_092026.csv")

@st.cache_data
def load_data():
    if not os.path.exists(DISCOM_CSV) or not os.path.exists(DIV_CSV):
        return None, None
    discom_df = pd.read_csv(DISCOM_CSV)
    div_df = pd.read_csv(DIV_CSV)
    return discom_df, div_df

st.title("⚡ UPPCL Master Billing Analysis — Non-MD & MRI Billing Cycles")
st.caption("Month: **September 2026 (092026)** | Conditions: `OPR_FLG == 'Y'`, `LOAD >= 5 kW`, `BILL_CYC != MD*`, Paid = `TOTAL_PAY_AMT`")

discom_df, div_df = load_data()

if discom_df is None or div_df is None:
    st.warning("⚠️ Processed output files not found. Please run `python mri_discom_analyzer.py` first to generate the dataset summaries.")
    if st.button("Run Analyzer Now"):
        with st.spinner("Executing multi-core extraction across 615 master billing files..."):
            os.system("python mri_discom_analyzer.py")
            st.rerun()
    st.stop()

# Total Row extraction
total_row = discom_df[discom_df["DISCOM"] == "TOTAL"].iloc[0]
pure_discom_df = discom_df[discom_df["DISCOM"] != "TOTAL"].copy()

# Header Metric KPIs
col1, col2, col3, col4 = st.columns(4)
with col1:
    st.metric("Total Records Scanned", f"{total_row['Total_Records_Scanned']:,}", f"{total_row['Total_Files']} Files")
with col2:
    st.metric("Matching Consumers (Load ≥ 5, Non-MD)", f"{total_row['Matching_Consumers_Load_ge_5_Non_MD']:,}", "OPR = 'Y'")
with col3:
    pay_pct = (total_row['Consumers_With_Payment'] / total_row['Matching_Consumers_Load_ge_5_Non_MD'] * 100) if total_row['Matching_Consumers_Load_ge_5_Non_MD'] else 0
    st.metric("Paying Consumers", f"{total_row['Consumers_With_Payment']:,}", f"{pay_pct:.1f}% Payment Ratio")
with col4:
    st.metric("Total Collections (₹ Cr)", f"₹ {total_row['Total_Paid_Amount_Cr']:,.2f} Cr", f"₹ {total_row['Total_Paid_Amount_INR']:,.2f}")

st.markdown("---")

tab1, tab2, tab3 = st.tabs(["📊 DISCOM Summary & Insights", "🏢 Division-Level Drill-Down", "📋 Extraction Criteria & Rules"])

with tab1:
    st.subheader("DISCOM-Wise Aggregate Summary")
    
    # Format for display
    display_df = discom_df.copy()
    display_df["Total_Records_Scanned"] = display_df["Total_Records_Scanned"].map("{:,}".format)
    display_df["Matching_Consumers_Load_ge_5_Non_MD"] = display_df["Matching_Consumers_Load_ge_5_Non_MD"].map("{:,}".format)
    display_df["Consumers_With_Payment"] = display_df["Consumers_With_Payment"].map("{:,}".format)
    display_df["Total_Paid_Amount_INR"] = display_df["Total_Paid_Amount_INR"].map("₹ {:,.2f}".format)
    display_df["Total_Paid_Amount_Cr"] = display_df["Total_Paid_Amount_Cr"].map("₹ {:,.2f} Cr".format)

    st.dataframe(display_df, use_container_width=True, hide_index=True)

    c1, c2 = st.columns(2)
    with c1:
        fig_consumers = px.bar(
            pure_discom_df,
            x="DISCOM",
            y=["Matching_Consumers_Load_ge_5_Non_MD", "Consumers_With_Payment"],
            barmode="group",
            title="Matching vs Paying Consumers by DISCOM",
            labels={"value": "Consumer Count", "variable": "Metric"},
            color_discrete_sequence=["#1f77b4", "#2ca02c"]
        )
        st.plotly_chart(fig_consumers, use_container_width=True)

    with c2:
        fig_revenue = px.bar(
            pure_discom_df,
            x="DISCOM",
            y="Total_Paid_Amount_Cr",
            title="Paid Amount Realization (₹ in Crores)",
            labels={"Total_Paid_Amount_Cr": "Amount (₹ Crores)"},
            color="DISCOM",
            color_discrete_sequence=px.colors.qualitative.Bold
        )
        st.plotly_chart(fig_revenue, use_container_width=True)

with tab2:
    st.subheader("Division-Level Master Drill-Down")
    
    discom_filter = st.multiselect(
        "Filter by DISCOM:",
        options=sorted(div_df["discom"].unique()),
        default=sorted(div_df["discom"].unique())
    )
    
    search_div = st.text_input("Search Division Code or File Name:", "")
    
    filtered_div = div_df[div_df["discom"].isin(discom_filter)].copy()
    if search_div:
        filtered_div = filtered_div[
            filtered_div["division_code"].str.contains(search_div, case=False, na=False) |
            filtered_div["file_name"].str.contains(search_div, case=False, na=False)
        ]
        
    filtered_div["Paid_Cr"] = (filtered_div["total_paid_amt"] / 1e7).round(2)
    
    st.write(f"Showing **{len(filtered_div)}** divisions out of **{len(div_df)}**.")
    
    # Formatted division dataframe
    div_display = filtered_div.copy()
    div_display["total_rows"] = div_display["total_rows"].map("{:,}".format)
    div_display["matching_consumers"] = div_display["matching_consumers"].map("{:,}".format)
    div_display["paying_consumers"] = div_display["paying_consumers"].map("{:,}".format)
    div_display["total_paid_amt"] = div_display["total_paid_amt"].map("₹ {:,.2f}".format)
    div_display["Paid_Cr"] = div_display["Paid_Cr"].map("₹ {:,.2f} Cr".format)

    st.dataframe(div_display, use_container_width=True, hide_index=True)
    
    csv_data = filtered_div.to_csv(index=False).encode('utf-8')
    st.download_button(
        "📥 Download Filtered Division Data (CSV)",
        data=csv_data,
        file_name="filtered_division_summary_092026.csv",
        mime="text/csv"
    )

with tab3:
    st.subheader("Operational & Regulatory Criteria")
    st.markdown("""
    This analysis strictly evaluates the monthly master billing registers under `D:\\Master Data\\092026`:
    
    1. **Operational Consumers (`OPR_FLG == 'Y'`):**
       - Isolates currently active, energized power connections.
       - Temporary disconnections or permanently closed consumer accounts are omitted.
    
    2. **Contracted Demand / Load (`LOAD >= 5`):**
       - Captures commercial, industrial, high-load domestic, and institutional connections having contracted load of 5 kW, 5 kVA, or 5 BHP and above.
       - Aligned with regulatory guidelines requiring specialized electronic meter downloads (MRI/AMR).
    
    3. **Non-MD Billing Cycles (`BILL_CYC_CD NOT LIKE 'MD%'`):**
       - Billing cycle codes beginning with `MD` (such as `MD01`, `MD02`, `MD03`, `MDNT`) designate standard automated AMR / Smart Meter download schedules.
       - Cycles not starting with `MD` (such as `MRI`, `SBM`, `HV`, `QB01`, etc.) are isolated for specialized scrutiny and audit.
    
    4. **Paid Realization (`TOTAL_PAY_AMT`):**
       - Represents authentic payment receipts credited in the billing master for September 2026.
    """)
