#%%writefile /kaggle/working/app.py

import streamlit as st
import pandas as pd
import hashlib
import re
import unicodedata
import subprocess
import tempfile
import os
import shutil
from io import BytesIO
from pypdf import PdfReader, PdfWriter
import gdown

st.set_page_config(
    st.set_option("client.toolbarMode", "minimal")
    page_title="Intelligent PDF Merger",
    page_icon="📚",
    layout="wide"
)

st.title("📚 Intelligent PDF Merger")
st.caption("Upload or import PDFs, detect duplicates, merge and optionally compress.")

# -------------------- PDF utilities --------------------

def filename_key(name):
    name = unicodedata.normalize("NFKC", name).lower()
    name = re.sub(r"\.pdf$", "", name)
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9]+", " ", name)).strip()


def inspect_pdf(name, data):
    item = {
        "name": name,
        "data": data,
        "file_hash": hashlib.sha256(data).hexdigest(),
        "content_hash": None,
        "pages": 0,
        "status": "Valid",
        "duplicate": False,
        "reason": "Unique"
    }

    try:
        reader = PdfReader(BytesIO(data))

        if reader.is_encrypted:
            if not reader.decrypt(""):
                item["status"] = "Encrypted PDF"
                return item

        item["pages"] = len(reader.pages)
        text = " ".join(page.extract_text() or "" for page in reader.pages)
        text = re.sub(r"\s+", " ", text).strip().lower()

        if text:
            item["content_hash"] = hashlib.sha256(
                text.encode("utf-8")
            ).hexdigest()
        else:
            item["status"] = "Valid - scanned/no extractable text"

    except Exception as e:
        item["status"] = f"Invalid PDF: {str(e)[:100]}"

    return item


def detect_duplicates(records):
    seen_files = {}
    seen_content = {}
    unique = []

    for item in records:
        if not item["status"].startswith("Valid"):
            continue

        duplicate = None

        if item["file_hash"] in seen_files:
            duplicate = ("Identical file", seen_files[item["file_hash"]])

        elif item["content_hash"] and item["content_hash"] in seen_content:
            duplicate = (
                "Identical extracted content",
                seen_content[item["content_hash"]]
            )

        if duplicate:
            item["duplicate"] = True
            item["reason"] = f"{duplicate[0]}: {duplicate[1]}"
        else:
            unique.append(item)
            seen_files[item["file_hash"]] = item["name"]

            if item["content_hash"]:
                seen_content[item["content_hash"]] = item["name"]

    return unique


def compress_pdf(pdf_data, target_mb):
    gs = shutil.which("gs")

    if not gs:
        raise RuntimeError("Ghostscript is not installed.")

    with tempfile.TemporaryDirectory() as temp_dir:
        source = os.path.join(temp_dir, "input.pdf")
        destination = os.path.join(temp_dir, "compressed.pdf")

        with open(source, "wb") as f:
            f.write(pdf_data)

        command = [
            gs,
            "-sDEVICE=pdfwrite",
            "-dCompatibilityLevel=1.5",
            "-dNOPAUSE",
            "-dBATCH",
            "-dQUIET",
            "-dSAFER",
            "-dDetectDuplicateImages=true",
            "-dCompressFonts=true",
            "-dSubsetFonts=true",
            "-dDownsampleColorImages=true",
            "-dColorImageResolution=120",
            "-dDownsampleGrayImages=true",
            "-dGrayImageResolution=120",
            "-dDownsampleMonoImages=true",
            "-dMonoImageResolution=200",
            f"-sOutputFile={destination}",
            source
        ]

        result = subprocess.run(
            command,
            capture_output=True,
            text=True,
            timeout=300
        )

        if result.returncode != 0 or not os.path.exists(destination):
            raise RuntimeError(result.stderr[-1500:])

        with open(destination, "rb") as f:
            compressed = f.read()

    return compressed


# -------------------- Source selection --------------------

st.header("1. Choose PDF source")

source = st.radio(
    "How would you like to provide your PDFs?",
    ["Upload PDFs from my device", "Import from Google Drive"],
    horizontal=True
)

uploaded_data = []

if source == "Upload PDFs from my device":
    files = st.file_uploader(
        "Select multiple PDF files",
        type=["pdf"],
        accept_multiple_files=True
    )

    if files:
        uploaded_data = [(f.name, f.getvalue()) for f in files]

else:
    drive_link = st.text_input(
        "Paste Google Drive file or folder link",
        placeholder="https://drive.google.com/..."
    )

    st.caption(
        "For Google Drive, set access to "
        "'Anyone with the link – Viewer'. "
        "Folder links must permit listing and downloading their files."
    )

    if st.button("Import from Google Drive"):
        if not drive_link.strip():
            st.error("Please enter a Google Drive link.")
        else:
            with st.spinner("Downloading PDFs from Google Drive..."):
                try:
                    with tempfile.TemporaryDirectory() as folder:
                        result = gdown.download_folder(
                            drive_link,
                            output=folder,
                            quiet=True,
                            use_cookies=False
                        )

                        if not result:
                            raise ValueError(
                                "No files downloaded. Check sharing permissions "
                                "and whether this is a supported Drive folder link."
                            )

                        drive_files = []

                        for root, dirs, filenames in os.walk(folder):
                            for filename in filenames:
                                if filename.lower().endswith(".pdf"):
                                    path = os.path.join(root, filename)
                                    with open(path, "rb") as f:
                                        drive_files.append(
                                            (filename, f.read())
                                        )

                    if not drive_files:
                        raise ValueError("No PDF files found in the Drive folder.")

                    st.session_state["drive_files"] = drive_files
                    st.success(f"Imported {len(drive_files)} PDF files.")

                except Exception as e:
                    st.error(f"Google Drive import failed: {e}")

    uploaded_data = st.session_state.get("drive_files", [])

# -------------------- Analyze --------------------

if uploaded_data:
    st.info(f"{len(uploaded_data)} PDF files ready.")

    if st.button("Analyze PDFs and Detect Duplicates"):
        with st.spinner("Analyzing documents..."):
            records = [
                inspect_pdf(name, data)
                for name, data in uploaded_data
            ]

            unique = detect_duplicates(records)

            st.session_state["records"] = records
            st.session_state["unique"] = unique
            st.session_state["selected"] = list(range(len(unique)))
            st.session_state.pop("merged_data", None)

        st.success("Analysis completed.")

# -------------------- Report and selection --------------------

if "records" in st.session_state:
    records = st.session_state["records"]
    unique = st.session_state["unique"]

    st.header("2. Analysis report")

    total = len(records)
    valid = sum(r["status"].startswith("Valid") for r in records)
    duplicates = sum(r["duplicate"] for r in records)

    c1, c2, c3 = st.columns(3)
    c1.metric("Total PDFs", total)
    c2.metric("Unique PDFs", len(unique))
    c3.metric("Duplicates", duplicates)

    report = pd.DataFrame([
        {
            "Filename": r["name"],
            "Pages": r["pages"],
            "Status": r["status"],
            "Duplicate": "Yes" if r["duplicate"] else "No",
            "Reason": r["reason"]
        }
        for r in records
    ])

    st.dataframe(report, use_container_width=True)

    st.download_button(
        "Download CSV report",
        report.to_csv(index=False).encode("utf-8"),
        "pdf_analysis_report.csv",
        "text/csv"
    )

    st.header("3. Select PDFs to merge")

    if unique:
        if st.button("Select all unique PDFs"):
            st.session_state["selected"] = list(range(len(unique)))

        selected = st.multiselect(
            "Select documents in merge order",
            options=list(range(len(unique))),
            default=st.session_state["selected"],
            format_func=lambda i: (
                f'{unique[i]["name"]} ({unique[i]["pages"]} pages)'
            ),
            key="pdf_selection"
        )

        output_name = st.text_input(
            "Merged PDF filename",
            "Intelligent_Merged_PDF.pdf"
        )

        st.header("4. Merge PDFs")

        if st.button("Merge selected PDFs", type="primary"):
            if not selected:
                st.error("Select at least one PDF.")
            else:
                try:
                    writer = PdfWriter()
                    expected_pages = 0

                    for i in selected:
                        item = unique[i]
                        reader = PdfReader(BytesIO(item["data"]))

                        if reader.is_encrypted:
                            reader.decrypt("")

                        expected_pages += len(reader.pages)
                        writer.append(
                            reader,
                            outline_item=item["name"]
                        )

                    output = BytesIO()
                    writer.write(output)
                    writer.close()

                    merged = output.getvalue()
                    actual_pages = len(PdfReader(BytesIO(merged)).pages)

                    if actual_pages != expected_pages:
                        raise ValueError("Page count verification failed.")

                    if not output_name.lower().endswith(".pdf"):
                        output_name += ".pdf"

                    st.session_state["merged_data"] = merged
                    st.session_state["merged_name"] = output_name
                    st.session_state["merged_pages"] = actual_pages

                    st.success("PDFs merged successfully!")

                except Exception as e:
                    st.error(f"Merge failed: {e}")

    else:
        st.warning("No valid PDFs are available.")

# -------------------- Optional compression --------------------

if "merged_data" in st.session_state:
    st.header("5. Do you want to compress the merged PDF?")

    compress_choice = st.radio(
        "Choose an option",
        ["No - Download merged PDF", "Yes - Compress PDF"],
        horizontal=True,
        key="compress_choice"
    )

    merged = st.session_state["merged_data"]
    merged_name = st.session_state["merged_name"]

    st.write(f"Original merged size: {len(merged) / (1024 * 1024):.2f} MB")

    if compress_choice == "Yes - Compress PDF":
        target_mb = st.number_input(
            "Enter your desired maximum PDF size (MB)",
            min_value=0.1,
            value=10.0,
            step=0.5
        )

        if st.button("Compress PDF"):
            with st.spinner("Compressing PDF..."):
                try:
                    compressed = compress_pdf(merged, target_mb)
                    actual_mb = len(compressed) / (1024 * 1024)

                    st.session_state["final_data"] = compressed
                    st.session_state["final_name"] = (
                        merged_name.replace(".pdf", "_compressed.pdf")
                    )

                    if actual_mb <= target_mb:
                        st.success(
                            f"Compression successful: {actual_mb:.2f} MB"
                        )
                    else:
                        st.warning(
                            f"Compression completed, but the result is "
                            f"{actual_mb:.2f} MB, above your target of "
                            f"{target_mb:.2f} MB. The PDF may not compress "
                            f"further without substantial quality loss."
                        )

                except Exception as e:
                    st.error(f"Compression failed: {e}")

        if "final_data" in st.session_state:
            st.download_button(
                "Download compressed PDF",
                st.session_state["final_data"],
                st.session_state["final_name"],
                "application/pdf",
                type="primary"
            )

    else:
        st.download_button(
            "Download merged PDF",
            merged,
            merged_name,
            "application/pdf",
            type="primary"
        )

st.divider()
st.caption("Intelligent PDF Merger | Streamlit + PyPDF + Ghostscript")
