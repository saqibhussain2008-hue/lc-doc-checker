import streamlit as st
from google import genai
from google.genai import types
import pypdf
import os

st.set_page_config(page_title="LC & Trade Document Checker", layout="wide")
st.title("📄 LC & Trade Document Checker (UCP 600 & ISBP 745)")

api_key = st.secrets["GEMINI_API_KEY"]
client = genai.Client(api_key=api_key)

def extract_text(uploaded_file):
    reader = pypdf.PdfReader(uploaded_file)
    return "\n".join([page.extract_text() or "" for page in reader.pages])

@st.cache_data
def load_rules():
    rules = ""
    for fname in ["UCP_600.pdf", "ISBP_745.pdf"]:
        if os.path.exists(fname):
            reader = pypdf.PdfReader(fname)
            rules += f"\n\n--- {fname} ---\n" + "\n".join([p.extract_text() or "" for p in reader.pages])
    return rules

st.markdown("Apni **LC** aur **Shipping Documents** (Commercial Invoice, Packing List, Certificate of Origin, B/L / AWB / Consignment Note) PDF format mein upload karein:")

col1, col2 = st.columns(2)
with col1:
    lc_file = st.file_uploader("1. Letter of Credit (LC) PDF upload karein", type=["pdf"])
with col2:
    doc_files = st.file_uploader("2. Shipping Documents upload karein (multiple allowed)", type=["pdf"], accept_multiple_files=True)

if st.button("🔍 Run UCP 600 & ISBP 745 Check"):
    if not lc_file or not doc_files:
        st.warning("Pehle LC aur kam az kam aik shipping document upload karein.")
    else:
        with st.spinner("Documents check ho rahe hain..."):
            rules_text = load_rules()
            lc_text = extract_text(lc_file)
            docs_text = ""
            for f in doc_files:
                docs_text += f"\n\n=== Document: {f.name} ===\n{extract_text(f)}"

            prompt = f"""
You are a Senior Trade Finance Documentary Credit Examiner.
Check the uploaded shipping documents strictly against the Letter of Credit (LC) terms, UCP 600, and ISBP 745.

RULES (UCP 600 & ISBP 745):
{rules_text}

LETTER OF CREDIT (LC):
{lc_text}

SHIPPING DOCUMENTS:
{docs_text}

Provide your output in this format:
1. **Overall Status:** Compliant / Discrepant
2. **Table of Discrepancies:** | Document Name | Issue / Mismatch Found | LC Clause / UCP 600 / ISBP 745 Ref | Suggested Action |
3. **Summary Observations**
"""
            response = client.models.generate_content(
                model="gemini-2.5-flash",
                contents=prompt,
                config=types.GenerateContentConfig(temperature=0.1)
            )
            st.markdown(response.text)
