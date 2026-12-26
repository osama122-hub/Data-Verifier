import streamlit as st
import pandas as pd
from concurrent.futures import ThreadPoolExecutor, as_completed
from enricher import auto_detect_columns, deduplicate_dataframe, enrich_single_row

st.set_page_config(
    page_title="CSV Deep Verification & Enrichment Portal",
    page_icon="🔍",
    layout="wide",
)

st.title("🔍 CSV Deep Verification & Social Enrichment Portal")
st.caption(
    "Universal A–Z Industry Verifier: Deduplicates raw CSVs, verifies live websites (or tags No Website), "
    "scores social match confidence, checks email MX records, finds business owners + direct contacts, and supports crash-proof checkpoint resumes."
)

# --- SIDEBAR CONTROLS ---
with st.sidebar:
    st.header("⚙️ Verification Settings")
    workers = st.slider("Parallel Research Workers", min_value=2, max_value=12, value=6)
    row_limit = st.number_input("Max Rows to Process (0 = All)", min_value=0, max_value=50000, value=0, step=50)
    enable_dedup = st.checkbox(
        "Auto-Deduplicate Before Research",
        value=True,
        help="Removes duplicate businesses by domain, phone, and name so you never research the same company twice.",
    )
    resume_mode = st.checkbox(
        "Resume Mode (Skip Already Verified Rows)",
        value=True,
        help="If uploading a partially enriched CSV, skips rows that already have Verified_Sources.",
    )

    st.divider()
    st.markdown("**Included Upgrades:**")
    st.markdown(
        "- 🛡️ **Confidence Scoring** (High / Med / Low)\n"
        "- 📧 **MX Email Verification** (Live mail server check)\n"
        "- 🔥 **Tier 1–4 Lead Priority** tagging\n"
        "- 💾 **Live Checkpoint Downloads** every 25 rows\n"
        "- ♻️ **Auto-Deduplication** & **Resume Mode**"
    )

# --- CSV UPLOADER ---
uploaded_file = st.file_uploader("Upload Your Extracted Business CSV (Any Industry A–Z)", type=["csv"])

if uploaded_file is not None:
    try:
        raw_df = pd.read_csv(uploaded_file)
    except Exception:
        uploaded_file.seek(0)
        raw_df = pd.read_csv(uploaded_file, encoding="latin1")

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
        st.error("Please select the **Business Name** column above to begin.")
        st.stop()

    # Apply pre-scan deduplication
    work_df = raw_df.copy()
    removed_dups = 0
    if enable_dedup:
        work_df, removed_dups = deduplicate_dataframe(work_df, biz_col, web_col, phone_col)

    if row_limit > 0:
        work_df = work_df.head(row_limit).copy()

    info_msg = f"Ready: **{len(work_df):,} unique businesses** loaded."
    if removed_dups > 0:
        info_msg += f" *(Removed **{removed_dups:,}** duplicate rows automatically)*"
    st.info(info_msg)

    if st.button("🚀 Start Deep Verification & Enrichment", type="primary", use_container_width=True):
        progress_bar = st.progress(0)
        status_text = st.empty()
        checkpoint_box = st.empty()
        table_placeholder = st.empty()

        # Check for Resume Mode (rows that already have Verified_Sources)
        already_done_indices = set()
        if resume_mode and "Verified_Sources" in work_df.columns:
            done_mask = work_df["Verified_Sources"].notna() & (work_df["Verified_Sources"].astype(str).str.len() > 3)
            already_done_indices = set(work_df[done_mask].index)

        tasks = []
        for idx, row in work_df.iterrows():
            if idx in already_done_indices:
                continue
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

        total_tasks = len(tasks)
        if total_tasks == 0:
            st.success("All rows in this CSV are already verified! Uncheck **Resume Mode** in the sidebar to re-verify.")
            st.session_state["enriched_csv_df"] = work_df
        else:
            if already_done_indices:
                st.caption(
                    f"♻️ Resume Mode active: Skipped **{len(already_done_indices):,}** already-verified rows. "
                    f"Processing remaining **{total_tasks:,}** rows..."
                )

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
                    if completed % 5 == 0 or completed == total_tasks:
                        progress_bar.progress(completed / total_tasks)
                        status_text.markdown(f"**Deep Research Progress:** `{completed:,} / {total_tasks:,}` businesses verified...")

                    # Save live checkpoint every 25 rows
                    if completed % 25 == 0 or completed == total_tasks:
                        partial_enrich = pd.DataFrame.from_dict(enriched_results, orient="index")
                        base_clean = work_df.drop(columns=[c for c in partial_enrich.columns if c in work_df.columns], errors="ignore")
                        merged_live = base_clean.join(partial_enrich)
                        st.session_state["enriched_csv_df"] = merged_live

                        table_placeholder.dataframe(merged_live.loc[partial_enrich.index].tail(20), use_container_width=True)
                        checkpoint_box.download_button(
                            label=f"💾 Download Checkpoint ({completed:,} / {total_tasks:,} Verified)",
                            data=merged_live.to_csv(index=False).encode("utf-8"),
                            file_name="checkpoint_verified_businesses.csv",
                            mime="text/csv",
                            key=f"ckpt_{completed}",
                        )

            status_text.success(f"✅ Completed Deep Verification for **{total_tasks:,}** rows!")

    # --- FINAL RESULTS DASHBOARD & EXPORT ---
    if "enriched_csv_df" in st.session_state:
        res_df = st.session_state["enriched_csv_df"]

        st.divider()
        m1, m2, m3, m4, m5, m6 = st.columns(6)
        m1.metric("Unique Processed", f"{len(res_df):,}")
        m2.metric("🔥 Tier 1 (No Web + Social)", f"{res_df['Lead_Priority'].astype(str).str.contains('Tier 1').sum():,}")
        m3.metric("⭐ Tier 2 (Owner Verified)", f"{res_df['Lead_Priority'].astype(str).str.contains('Tier 2').sum():,}")
        m4.metric("Valid MX Emails", f"{res_df['Email_MX_Status'].astype(str).str.contains('Valid MX').sum():,}")
        m5.metric("High Confidence Matches", f"{(res_df['Match_Confidence'] == 'High').sum():,}")
        m6.metric("No Website Flagged", f"{(res_df['Website_Status'] == 'No Website Found').sum():,}")

        tab_all, tab_t1, tab_t2, tab_mx = st.tabs([
            "📊 All Enriched Data",
            "🔥 Tier 1: No Website + Active Socials",
            "⭐ Tier 2: Owners & Direct Contacts",
            "📧 Validated MX Emails Only",
        ])

        with tab_all:
            st.dataframe(res_df, use_container_width=True)

        with tab_t1:
            st.dataframe(res_df[res_df["Lead_Priority"].astype(str).str.contains("Tier 1")], use_container_width=True)

