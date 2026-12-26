import streamlit as st
import pandas as pd
from concurrent.futures import ThreadPoolExecutor, as_completed
from enricher import auto_detect_columns, enrich_single_row

st.set_page_config(
    page_title="CSV Deep Enrichment & Verification Portal",
    page_icon="🔍",
    layout="wide",
)

st.title("🔍 CSV Deep Verification & Social Enrichment Portal")
st.caption(
    "Upload any business CSV from any industry (A–Z). Automatically verifies websites, flags businesses with No Website, "
    "hunts down missing Facebook, Instagram & LinkedIn profiles, finds business owners + direct contacts, and logs verified source URLs."
)

# --- SIDEBAR SETTINGS ---
with st.sidebar:
    st.header("⚙️ Enrichment Engine Settings")
    workers = st.slider("Parallel Research Workers", min_value=2, max_value=12, value=6, help="Higher = faster, lower = fewer search rate limits.")
    row_limit = st.number_input("Max Rows to Process (0 = All Rows)", min_value=0, max_value=50000, value=0, step=50)
    st.divider()
    st.markdown("**What this portal verifies:**")
    st.markdown(
        "- ✅ Live Website check (or tags **No Website**)\n"
        "- ✅ Company Facebook, Instagram & LinkedIn\n"
        "- ✅ Business Owner / Founder personal profiles\n"
        "- ✅ Owner direct contact & verified company phone\n"
        "- ✅ Exact **Verified Source URLs** for audit"
    )

# --- FILE UPLOADER ---
uploaded_file = st.file_uploader("Upload Your Extracted Business CSV (Any Industry A–Z)", type=["csv"])

if uploaded_file is not None:
    try:
        raw_df = pd.read_csv(uploaded_file)
    except Exception:
        uploaded_file.seek(0)
        raw_df = pd.read_csv(uploaded_file, encoding="latin1")

    st.success(f"Loaded **{len(raw_df):,} rows** and **{len(raw_df.columns)} columns**.")

    # Auto-detect columns for any CSV format
    detected = auto_detect_columns(raw_df)
    col_options = ["(None)"] + list(raw_df.columns)

    with st.expander("🗂️ Auto-Mapped CSV Columns (Click to Verify or Adjust)", expanded=False):
        c1, c2, c3, c4, c5 = st.columns(5)
        biz_col = c1.selectbox("Business Name *", col_options, index=col_options.index(detected["business"]) if detected["business"] in col_options else 0)
        web_col = c2.selectbox("Website", col_options, index=col_options.index(detected["website"]) if detected["website"] in col_options else 0)
        loc_col = c3.selectbox("City / Location", col_options, index=col_options.index(detected["location"]) if detected["location"] in col_options else 0)
        ind_col = c4.selectbox("Industry / Category", col_options, index=col_options.index(detected["industry"]) if detected["industry"] in col_options else 0)
        phone_col = c5.selectbox("Phone", col_options, index=col_options.index(detected["phone"]) if detected["phone"] in col_options else 0)

        c6, c7, c8, c9, c10 = st.columns(5)
        email_col = c6.selectbox("Email", col_options, index=col_options.index(detected["email"]) if detected["email"] in col_options else 0)
        fb_col = c7.selectbox("Existing Facebook", col_options, index=col_options.index(detected["facebook"]) if detected["facebook"] in col_options else 0)
        ig_col = c8.selectbox("Existing Instagram", col_options, index=col_options.index(detected["instagram"]) if detected["instagram"] in col_options else 0)
        li_col = c9.selectbox("Existing LinkedIn", col_options, index=col_options.index(detected["linkedin"]) if detected["linkedin"] in col_options else 0)
        owner_col = c10.selectbox("Existing Owner", col_options, index=col_options.index(detected["owner"]) if detected["owner"] in col_options else 0)

    if biz_col == "(None)":
        st.error("Please select the **Business Name** column above to begin enrichment.")
        st.stop()

    target_df = raw_df.head(row_limit).copy() if row_limit > 0 else raw_df.copy()

    if st.button("🚀 Start Deep Verification & Social Enrichment", type="primary", use_container_width=True):
        total = len(target_df)
        progress_bar = st.progress(0)
        status_text = st.empty()
        table_placeholder = st.empty()

        # Build standardized task payloads
        tasks = []
        for idx, row in target_df.iterrows():
            tasks.append((
                idx,
                {
                    "business": row[biz_col] if biz_col != "(None)" else "",
                    "website": row[web_col] if web_col != "(None)" else "",
                    "location": row[loc_col] if loc_col != "(None)" else "",
                    "industry": row[ind_col] if ind_col != "(None)" else "",
                    "phone": row[phone_col] if phone_col != "(None)" else "",
                    "email": row[email_col] if email_col != "(None)" else "",
                    "facebook": row[fb_col] if fb_col != "(None)" else "",
                    "instagram": row[ig_col] if ig_col != "(None)" else "",
                    "linkedin": row[li_col] if li_col != "(None)" else "",
                    "owner": row[owner_col] if owner_col != "(None)" else "",
                },
            ))

        enriched_results = {}
        completed = 0

        with ThreadPoolExecutor(max_workers=workers) as executor:
            future_map = {executor.submit(enrich_single_row, payload): idx for idx, payload in tasks}

            for future in as_completed(future_map):
                idx = future_map[future]
                try:
                    enriched_results[idx] = future.result()
                except Exception as e:
                    enriched_results[idx] = {"Website_Status": f"Error: {e}", "Verified_Sources": ""}

                completed += 1
                if completed % 5 == 0 or completed == total:
                    progress_bar.progress(completed / total)
                    status_text.markdown(f"**Deep Research Progress:** `{completed} / {total}` businesses verified & enriched...")

                # Live preview every 25 rows
                if completed % 25 == 0 or completed == total:
                    preview_enrich_df = pd.DataFrame.from_dict(enriched_results, orient="index")
                    merged_preview = target_df.loc[preview_enrich_df.index].join(preview_enrich_df)
                    table_placeholder.dataframe(merged_preview.tail(25), use_container_width=True)

        # Merge enriched columns back onto the original CSV
        final_enrich_df = pd.DataFrame.from_dict(enriched_results, orient="index").sort_index()
        final_df = target_df.join(final_enrich_df)
        st.session_state["enriched_csv_df"] = final_df
        status_text.success(f"✅ Completed Deep Verification & Enrichment for **{total:,} rows**!")

    # --- DISPLAY RESULTS & DOWNLOAD ---
    if "enriched_csv_df" in st.session_state:
        res_df = st.session_state["enriched_csv_df"]

        st.divider()
        m1, m2, m3, m4, m5 = st.columns(5)
        m1.metric("Total Processed", f"{len(res_df):,}")
        m2.metric("Live Websites", f"{(res_df['Website_Status'] == 'Verified Live Website').sum():,}")
        m3.metric("No Website Flagged", f"{(res_df['Website_Status'] == 'No Website Found').sum():,}")
        has_any_social = (
            (res_df["Company_Facebook"].astype(str).str.len() > 5)
            | (res_df["Company_Instagram"].astype(str).str.len() > 5)
            | (res_df["Company_LinkedIn"].astype(str).str.len() > 5)
            | (res_df["Owner_LinkedIn"].astype(str).str.len() > 5)
        ).sum()
        m4.metric("With Socials (1+)", f"{has_any_social:,}")
        m5.metric("Owners Found", f"{(res_df['Owner_Name'].astype(str).str.len() > 1).sum():,}")

        # Filter tabs for quick inspection
        tab_all, tab_no_web, tab_owners = st.tabs([
            "📊 All Enriched Data",
            "🚫 No Website (Socials Enriched)",
            "👤 Business Owners & Direct Contacts",
        ])

        with tab_all:
            st.dataframe(res_df, use_container_width=True)

        with tab_no_web:
            no_web_df = res_df[res_df["Website_Status"] == "No Website Found"]
            st.dataframe(no_web_df, use_container_width=True)

        with tab_owners:
            owners_df = res_df[res_df["Owner_Name"].astype(str).str.len() > 1]
            st.dataframe(owners_df, use_container_width=True)

        csv_bytes = res_df.to_csv(index=False).encode("utf-8")
        st.download_button(
            label="⬇️ Download Full Enriched & Verified CSV",
            data=csv_bytes,
            file_name="verified_enriched_businesses.csv",
            mime="text/csv",
            type="primary",
            use_container_width=True,
        )
