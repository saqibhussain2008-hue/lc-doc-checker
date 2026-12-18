import hmac
import io
import os
import re
import time
import zipfile
from datetime import datetime, timezone

from google import genai
from google.genai import errors as genai_errors
from google.genai import types
from pypdf import PdfReader
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.platypus import (
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)
import streamlit as st

st.set_page_config(
    page_title="Documentary Credit & Trade Compliance Checker",
    page_icon="📄",
    layout="wide",
)


def require_login() -> None:
    expected_user = str(st.secrets.get("APP_USER", "")).strip()
    expected_pass = str(st.secrets.get("APP_PASS", "")).strip()
    if not expected_user or not expected_pass:
        return

    if st.session_state.get("auth_ok"):
        with st.sidebar:
            if st.button("Logout"):
                st.session_state["auth_ok"] = False
                st.rerun()
        return

    st.markdown("### Sign In — Compliance Demo")
    st.caption("Enter the credentials shared for this preview session.")
    with st.form("login_form"):
        user_in = st.text_input("Username")
        pass_in = st.text_input("Password", type="password")
        submitted = st.form_submit_button("Unlock App", type="primary")

    if submitted:
        ok_user = hmac.compare_digest(user_in.strip(), expected_user)
        ok_pass = hmac.compare_digest(pass_in, expected_pass)
        if ok_user and ok_pass:
            st.session_state["auth_ok"] = True
            st.rerun()
        else:
            st.error("Invalid username or password.")
    st.stop()


require_login()

# Private-bank executive light theme
st.markdown(
    """
    <style>
        .stApp {
            background:
                radial-gradient(circle at top right, rgba(180, 138, 60, 0.08), transparent 34%),
                linear-gradient(180deg, #F7F9FC 0%, #EEF2F7 100%);
        }
        [data-testid="stSidebar"] {
            background: #FFFFFF;
            border-right: 1px solid #DCE3EC;
        }
        .block-container {
            padding-top: 1.6rem;
            padding-bottom: 3rem;
            max-width: 1200px;
        }
        .hero-card {
            background: linear-gradient(135deg, #0B2C4D 0%, #16426B 100%);
            border: 1px solid #0B2C4D;
            border-bottom: 4px solid #C59B27;
            border-radius: 14px;
            padding: 1.5rem 1.75rem;
            box-shadow: 0 10px 25px rgba(11, 44, 77, 0.12);
            margin-bottom: 1.25rem;
        }
        .hero-kicker {
            font-size: 0.75rem;
            font-weight: 700;
            letter-spacing: 0.1em;
            text-transform: uppercase;
            color: #E6C767;
            margin-bottom: 0.35rem;
        }
        .hero-title {
            font-size: 1.7rem;
            font-weight: 700;
            color: #FFFFFF;
            margin: 0 0 0.3rem 0;
        }
        .hero-sub {
            color: #DCE6F0;
            font-size: 0.96rem;
            margin: 0;
        }
        .metric-card {
            background: #FFFFFF;
            border: 1px solid #DCE3EC;
            border-top: 3px solid #0B2C4D;
            border-radius: 12px;
            padding: 1rem 1.15rem;
            box-shadow: 0 4px 12px rgba(15, 23, 42, 0.04);
        }
        .metric-label {
            font-size: 0.74rem;
            text-transform: uppercase;
            letter-spacing: 0.06em;
            color: #526071;
            font-weight: 700;
        }
        .metric-value {
            font-size: 1.55rem;
            font-weight: 700;
            color: #0B2C4D;
            margin-top: 0.25rem;
        }
        [data-testid="stFileUploaderDropzone"] {
            background: #FFFFFF !important;
            border: 1.5px dashed #9FB3C8 !important;
            border-radius: 12px !important;
        }
        [data-testid="stFileUploaderDropzone"]:hover {
            border-color: #0B2C4D !important;
            background: #F8FAFC !important;
        }
        .stButton > button[kind="primary"] {
            background: linear-gradient(135deg, #0B2C4D 0%, #16426B 100%);
            border: none;
            border-radius: 10px;
            padding: 0.65rem 1.35rem;
            font-weight: 600;
            box-shadow: 0 6px 16px rgba(11, 44, 77, 0.18);
        }
        .stButton > button[kind="primary"]:hover {
            background: linear-gradient(135deg, #082038 0%, #0F3354 100%);
        }
    </style>
    """,
    unsafe_allow_html=True,
)

RULE_FILES = ["UCP_600.pdf", "ISBP_745.pdf"]


def get_api_key() -> str | None:
    try:
        key = st.secrets.get("GEMINI_API_KEY", "")
    except Exception:
        key = ""
    return key.strip() or os.getenv("GEMINI_API_KEY", "").strip() or None


def read_pdf_bytes(data: bytes) -> tuple[str, int]:
    reader = PdfReader(io.BytesIO(data))
    pages_text = []
    for idx, page in enumerate(reader.pages, start=1):
        txt = page.extract_text() or ""
        if txt.strip():
            pages_text.append(f"[Page {idx}]\n{txt}")
    return "\n\n".join(pages_text), len(reader.pages)


@st.cache_data(show_spinner=False)
def load_reference_rules() -> tuple[str, dict[str, int]]:
    combined = []
    page_counts = {}
    for fname in RULE_FILES:
        if os.path.exists(fname):
            with open(fname, "rb") as f:
                text, pages = read_pdf_bytes(f.read())
            page_counts[fname] = pages
            combined.append(
                f"=== REFERENCE RULEBOOK: {fname} ({pages} pages) ===\n{text}"
            )
        else:
            page_counts[fname] = 0
    return "\n\n".join(combined), page_counts


def extract_uploaded_bundle(lc_file, doc_files, zip_file):
    extracted = []
    lc_pages = 0

    if lc_file is not None:
        lc_text, lc_pages = read_pdf_bytes(lc_file.getvalue())
        extracted.append(
            {
                "name": lc_file.name,
                "category": "Letter of Credit (LC)",
                "pages": lc_pages,
                "chars": len(lc_text),
                "text": lc_text,
            }
        )

    for f in doc_files or []:
        text, pages = read_pdf_bytes(f.getvalue())
        extracted.append(
            {
                "name": f.name,
                "category": "Supporting Document",
                "pages": pages,
                "chars": len(text),
                "text": text,
            }
        )

    if zip_file is not None:
        with zipfile.ZipFile(io.BytesIO(zip_file.getvalue())) as zf:
            for member in zf.infolist():
                if member.is_dir():
                    continue
                if member.filename.lower().endswith(".pdf"):
                    text, pages = read_pdf_bytes(zf.read(member.filename))
                    extracted.append(
                        {
                            "name": os.path.basename(member.filename),
                            "category": "ZIP Attachment (PDF)",
                            "pages": pages,
                            "chars": len(text),
                            "text": text,
                        }
                    )

    return extracted, lc_pages


def normalize_markdown_report(text: str) -> str:
    cleaned = text.replace("\r\n", "\n").strip()
    cleaned = re.sub(r"(?m)^\s*\*\*\s*$", "", cleaned)
    lines = cleaned.split("\n")
    out = []
    for line in lines:
        stripped = line.strip()
        is_table_row = stripped.startswith("|") and stripped.endswith("|")
        prev_is_table = bool(out) and out[-1].strip().startswith("|")
        if is_table_row and not prev_is_table and out and out[-1].strip() != "":
            out.append("")
        out.append(line)
    return "\n".join(out)


def _escape_pdf_text(text: str) -> str:
    safe = (
        text.replace("&", "&amp;")
        .replace("<", "&lt;")
        .replace(">", "&gt;")
    )
    return re.sub(r"\*\*(.+?)\*\*", r"<b>\1</b>", safe)


def build_report_pdf(
    report_markdown: str,
    model_used: str,
    lc_name: str,
    doc_count: int,
    timestamp_utc: str,
) -> bytes:
    buf = io.BytesIO()
    doc = SimpleDocTemplate(
        buf,
        pagesize=A4,
        leftMargin=36,
        rightMargin=36,
        topMargin=42,
        bottomMargin=38,
        title="LC Compliance Examination Report",
    )

    styles = getSampleStyleSheet()
    navy = colors.HexColor("#0B2C4D")
    gold = colors.HexColor("#C59B27")
    slate = colors.HexColor("#334155")
    border_gray = colors.HexColor("#CBD5E1")
    row_alt = colors.HexColor("#F8FAFC")

    title_style = ParagraphStyle(
        "TitleExec",
        parent=styles["Heading1"],
        fontName="Helvetica-Bold",
        fontSize=16,
        textColor=navy,
        spaceAfter=4,
    )
    meta_style = ParagraphStyle(
        "MetaExec",
        parent=styles["Normal"],
        fontName="Helvetica",
        fontSize=8.5,
        textColor=slate,
        spaceAfter=10,
    )
    h2_style = ParagraphStyle(
        "H2Exec",
        parent=styles["Heading2"],
        fontName="Helvetica-Bold",
        fontSize=11.5,
        textColor=navy,
        spaceBefore=10,
        spaceAfter=4,
    )
    body_style = ParagraphStyle(
        "BodyExec",
        parent=styles["Normal"],
        fontName="Helvetica",
        fontSize=9,
        leading=13,
        textColor=colors.HexColor("#0F172A"),
        spaceAfter=5,
    )
    cell_style = ParagraphStyle(
        "CellExec",
        parent=styles["Normal"],
        fontName="Helvetica",
        fontSize=8,
        leading=10.5,
        textColor=colors.HexColor("#0F172A"),
    )
    header_cell_style = ParagraphStyle(
        "HeaderCellExec",
        parent=styles["Normal"],
        fontName="Helvetica-Bold",
        fontSize=8,
        leading=10.5,
        textColor=colors.white,
    )

    story = [
        Paragraph("Trade Finance Document Compliance Report", title_style),
        Paragraph(
            f"LC: {_escape_pdf_text(lc_name)} &nbsp;|&nbsp; Documents: {doc_count} "
            f"&nbsp;|&nbsp; Model: {_escape_pdf_text(model_used)} &nbsp;|&nbsp; UTC: {timestamp_utc}",
            meta_style,
        ),
    ]

    lines = report_markdown.split("\n")
    i = 0
    while i < len(lines):
        line = lines[i].strip()
        if not line:
            i += 1
            continue

        if line.startswith("|") and line.endswith("|"):
            table_rows = []
            while i < len(lines) and lines[i].strip().startswith("|") and lines[i].strip().endswith("|"):
                raw_row = [c.strip() for c in lines[i].strip().strip("|").split("|")]
                if not all(re.fullmatch(r"[:\- ]+", c or "") for c in raw_row):
                    table_rows.append(raw_row)
                i += 1

            if table_rows:
                col_count = max(len(r) for r in table_rows)
                usable_width = A4[0] - 72
                col_width = usable_width / max(col_count, 1)
                formatted_rows = []
                for r_idx, r in enumerate(table_rows):
                    padded = r + [""] * (col_count - len(r))
                    style_to_use = header_cell_style if r_idx == 0 else cell_style
                    formatted_rows.append(
                        [Paragraph(_escape_pdf_text(c), style_to_use) for c in padded]
                    )

                tbl = Table(formatted_rows, colWidths=[col_width] * col_count, repeatRows=1)
                tbl.setStyle(
                    TableStyle(
                        [
                            ("BACKGROUND", (0, 0), (-1, 0), navy),
                            ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, row_alt]),
                            ("GRID", (0, 0), (-1, -1), 0.5, border_gray),
                            ("LINEBELOW", (0, 0), (-1, 0), 1.5, gold),
                            ("VALIGN", (0, 0), (-1, -1), "TOP"),
                            ("TOPPADDING", (0, 0), (-1, -1), 5),
                            ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
                            ("LEFTPADDING", (0, 0), (-1, -1), 5),
                            ("RIGHTPADDING", (0, 0), (-1, -1), 5),
                        ]
                    )
                )
                story.append(tbl)
                story.append(Spacer(1, 8))
            continue

        if line.startswith("#"):
            heading_txt = re.sub(r"^#+\s*", "", line)
            story.append(Paragraph(_escape_pdf_text(heading_txt), h2_style))
        else:
            story.append(Paragraph(_escape_pdf_text(line), body_style))
        i += 1

    doc.build(story)
    return buf.getvalue()


# Sidebar — Reference & Settings
with st.sidebar:
    st.markdown("### Reference Standards")
    rules_text, rule_pages = load_reference_rules()
    for fname, pages in rule_pages.items():
        if pages > 0:
            st.write(f"✅ **{fname}** — {pages} pages loaded")
        else:
            st.write(f"⚠️ **{fname}** — Missing in repo")

    st.divider()
    st.markdown("### Examination Settings")
    model_name = st.selectbox(
        "Gemini Model",
        options=["gemini-3.8-flash", "gemini-3.5-flash-lite"],
        index=0,
    )
    rule_context_chars = st.slider(
        "Rulebook context size (chars)",
        min_value=0,
        max_value=60000,
        value=15000,
        step=5000,
    )
    timeout_seconds = st.slider(
        "Request timeout (seconds)",
        min_value=15,
        max_value=120,
        value=75,
        step=15,
    )
    strict_mode = st.toggle("Strict ISBP 745 scrutiny", value=True)
    include_draft_query = st.checkbox(
        "Include draft bank query / discrepancy advice", value=True
    )

# Header
st.markdown(
    """
    <div class="hero-card">
        <div class="hero-kicker">Documentary Credit Desk &bull; UCP 600 &amp; ISBP 745</div>
        <div class="hero-title">Trade Finance Document Compliance Checker</div>
        <p class="hero-sub">Automated examination of commercial, transport, and LC presentations with audit-ready discrepancy reporting.</p>
    </div>
    """,
    unsafe_allow_html=True,
)

# Upload section
st.subheader("1. Upload Documents")
col_lc, col_docs, col_zip = st.columns([1.1, 1.3, 1.0])

with col_lc:
    lc_file = st.file_uploader("Letter of Credit (PDF)", type=["pdf"], key="lc_uploader")
with col_docs:
    doc_files = st.file_uploader(
        "Commercial & Transport Docs (PDF)",
        type=["pdf"],
        accept_multiple_files=True,
        key="docs_uploader",
    )
with col_zip:
    zip_file = st.file_uploader(
        "Optional Document Bundle (ZIP of PDFs)",
        type=["zip"],
        key="zip_uploader",
    )

docs_bundle, lc_pages = extract_uploaded_bundle(lc_file, doc_files, zip_file)
total_docs = len(docs_bundle)
supporting_count = sum(
    1 for d in docs_bundle if d["category"] != "Letter of Credit (LC)"
)
total_pages = sum(d["pages"] for d in docs_bundle)
empty_text_docs = [d["name"] for d in docs_bundle if d["chars"] == 0]

st.write("")

# Summary KPI row
m1, m2, m3, m4 = st.columns(4)
with m1:
    st.markdown(
        f'<div class="metric-card"><div class="metric-label">Total Documents</div><div class="metric-value">{total_docs}</div></div>',
        unsafe_allow_html=True,
    )
with m2:
    st.markdown(
        f'<div class="metric-card"><div class="metric-label">Supporting Docs</div><div class="metric-value">{supporting_count}</div></div>',
        unsafe_allow_html=True,
    )
with m3:
    st.markdown(
        f'<div class="metric-card"><div class="metric-label">Total Pages</div><div class="metric-value">{total_pages}</div></div>',
        unsafe_allow_html=True,
    )
with m4:
    lc_badge = "Loaded" if lc_file is not None else "Pending"
    st.markdown(
        f'<div class="metric-card"><div class="metric-label">LC Status</div><div class="metric-value">{lc_badge}</div></div>',
        unsafe_allow_html=True,
    )

st.write("")

# Document inventory table
if docs_bundle:
    st.markdown("### 2. Uploaded Document Inventory")
    inventory_rows = [
        {
            "Document Name": d["name"],
            "Role": d["category"],
            "Pages": d["pages"],
            "Extracted Characters": d["chars"],
            "Text Layer": "OK" if d["chars"] > 0 else "Empty / Scanned",
        }
        for d in docs_bundle
    ]
    st.dataframe(inventory_rows, width="stretch", hide_index=True)

if empty_text_docs:
    st.warning(
        "No selectable text was extracted from: "
        + ", ".join(empty_text_docs)
        + ". Scanned image PDFs may require OCR before full verification."
    )

run_check = st.button("Run Compliance Examination", type="primary")

if run_check:
    api_key = get_api_key()
    if lc_file is None or supporting_count == 0:
        st.error(
            "Please upload both a Letter of Credit (PDF) and at least one supporting document."
        )
    elif not api_key:
        st.error(
            "Missing GEMINI_API_KEY in Streamlit Secrets. Add GEMINI_API_KEY in App Settings > Secrets and reboot."
        )
    else:
        lc_section = "\n\n".join(
            f"--- {d['name']} ---\n{d['text'][:15000]}"
            for d in docs_bundle
            if d["category"] == "Letter of Credit (LC)"
        )
        supporting_section = "\n\n".join(
            f"--- {d['name']} ({d['category']}, {d['pages']} pages) ---\n{d['text'][:15000]}"
            for d in docs_bundle
            if d["category"] != "Letter of Credit (LC)"
        )

        rules_excerpt = rules_text[:rule_context_chars] if rule_context_chars > 0 else ""
        draft_section = (
            "4. Draft Bank Refusal / Query Note (concise SWIFT MT734-style discrepancy advice)"
            if include_draft_query
            else ""
        )

        prompt = f"""
You are a Senior Trade Finance Documentary Credit Examiner.
Be concise, exact, and audit-ready. Review the supporting documents strictly against:
1. LC terms
2. UCP 600
3. ISBP 745 (strict scrutiny: {strict_mode})

{f"Reference Rulebooks Excerpt:\n{rules_excerpt}" if rules_excerpt else ""}

Letter of Credit:
{lc_section}

Supporting Documents ({supporting_count} files, {total_pages} total pages):
{supporting_section}

Output in English using valid GitHub-flavored Markdown tables with a separator row (| --- | --- | ...). Do not output stray '**' lines or truncate tables:
1. Overall Determination: COMPLIANT or DISCREPANT (2-3 lines summary)
2. Checklist Table:
| Document | Present? | Pages | Status | Key Notes |
| --- | --- | --- | --- | --- |
3. Discrepancy Schedule (include missing mandatory docs and data mismatches):
| Document | Issue | UCP/ISBP Ref | Severity | Remediation |
| --- | --- | --- | --- | --- |
{draft_section}
"""
        candidate_models = []
        for m in [model_name, "gemini-3.8-flash", "gemini-3.5-flash-lite"]:
            if m and m not in candidate_models:
                candidate_models.append(m)

        report_text = ""
        last_error = None
        timed_out_models = []
        used_model = model_name

        client = genai.Client(api_key=api_key)
        started_at = time.time()

        st.markdown("### 3. Examination Report")
        status_box = st.status("Running compliance examination...", expanded=True)
        report_placeholder = st.empty()

        for current_model in candidate_models:
            try:
                status_box.write(f"Calling `{current_model}`...")
                response = client.models.generate_content(
                    model=current_model,
                    contents=prompt,
                    config=types.GenerateContentConfig(
                        temperature=0.1,
                        max_output_tokens=4096,
                    ),
                )
                raw_text = response.text or "No response returned."
                report_text = normalize_markdown_report(raw_text)
                report_placeholder.markdown(report_text)
                used_model = current_model
                break
            except genai_errors.APIError as e:
                last_error = e
                status_box.write(
                    f"`{current_model}` returned API error {e.code}: {e.message}"
                )
                if e.code in (404, 429, 503):
                    continue
                break
            except Exception as e:
                last_error = e
                timed_out_models.append(current_model)
                status_box.write(f"`{current_model}` timed out/connection error: {e}")
                continue

        elapsed = time.time() - started_at

        if not report_text:
            status_box.update(label="Examination failed", state="error")
            if isinstance(last_error, genai_errors.APIError):
                st.error(f"Gemini API Error ({last_error.code}): {last_error.message}")
            else:
                models_str = ", ".join(timed_out_models) or model_name
                st.error(
                    f"Request timed out on [{models_str}]. Rulebook slider kam karein ya thori der baad try karein."
                )
            st.stop()

        status_box.update(
            label=f"Completed in {elapsed:.1f}s using {used_model}",
            state="complete",
            expanded=False,
        )

        now_utc = datetime.now(timezone.utc)
        timestamp = now_utc.strftime("%Y%m%d_%H%M%S")
        pdf_bytes = build_report_pdf(
            report_markdown=report_text,
            model_used=used_model,
            lc_name=lc_file.name,
            doc_count=total_docs,
            timestamp_utc=now_utc.strftime("%Y-%m-%d %H:%M UTC"),
        )

        dl_col1, dl_col2 = st.columns(2)
        with dl_col1:
            st.download_button(
                label="Download Report (.pdf)",
                data=pdf_bytes,
                file_name=f"lc_compliance_report_{timestamp}.pdf",
                mime="application/pdf",
            )
        with dl_col2:
            st.download_button(
                label="Download Report (.md)",
                data=report_text.encode("utf-8"),
                file_name=f"lc_compliance_report_{timestamp}.md",
                mime="text/markdown",
            )
