"""Alcohol Label Verification — Streamlit app.

UI priorities, taken straight from the interviews:
- "Something my mother could figure out." -> one obvious path, big targets,
  plain-language results, color + icon + text (never color alone).
- Results in ~5 seconds -> single vision call per image; latency shown.
- Batch of 200-300 -> concurrent processing with live progress and a CSV export.
"""

from __future__ import annotations

import concurrent.futures as cf
import csv
import io
import os

import streamlit as st

from extraction.base import get_extractor
from pipeline import LabelReport, run
from verification.checks import Status

st.set_page_config(page_title="Label Verification", page_icon="🥃", layout="centered")

# Streamlit Cloud stores config in st.secrets. Mirror it into the environment so
# the extractor factory (which reads env vars) works in every deployment target.
try:
    for _k, _v in st.secrets.items():
        os.environ.setdefault(_k, str(_v))
except Exception:
    pass

# --- light styling: large type, generous spacing, high contrast ----------
st.markdown("""
<style>
  html, body, [class*="css"] { font-size: 18px; }
  .stButton button { font-size: 1.15rem; padding: 0.6rem 1.4rem; }
  .verdict { padding: 0.9rem 1.1rem; border-radius: 10px; font-size: 1.25rem;
             font-weight: 700; margin: 0.4rem 0 0.8rem 0; }
  .pass   { background:#E6F4EA; color:#1E7E34; border:2px solid #1E7E34; }
  .fail   { background:#FCE8E6; color:#B71C1C; border:2px solid #B71C1C; }
  .review { background:#FEF7E0; color:#8A6D00; border:2px solid #B8860B; }
</style>
""", unsafe_allow_html=True)

BADGE = {Status.PASS: ("✅", "pass"), Status.FAIL: ("❌", "fail"),
         Status.REVIEW: ("⚠️", "review")}


def verdict_html(status: Status, text: str) -> str:
    icon, cls = BADGE[status]
    return f'<div class="verdict {cls}">{icon}  {text}</div>'


def pick_extractor():
    """Resolve which extractor to use, with a clear demo fallback."""
    demo = st.session_state.get("demo_mode", False)
    if demo:
        return get_extractor("mock"), None
    provider = os.getenv("LABEL_EXTRACTOR", "anthropic")
    try:
        return get_extractor(provider), None
    except Exception as exc:
        return None, str(exc)


def render_report(report: LabelReport, image_bytes: bytes | None = None):
    icon, cls = BADGE[report.overall]
    st.markdown(verdict_html(report.overall, f"Overall: {report.overall.value}"),
                unsafe_allow_html=True)
    st.caption(f"Checked in {report.seconds:.1f} seconds")

    if report.error:
        st.warning(f"⚠️ {report.error}  Please upload a clearer photo of the label.")

    cols = st.columns([1, 2]) if image_bytes else [st, None]
    if image_bytes:
        cols[0].image(image_bytes, caption="Submitted label", use_container_width=True)
    target = cols[1] if image_bytes else st

    for c in report.checks:
        with target.container(border=True):
            badge_icon, _ = BADGE[c.status]
            st.markdown(f"**{badge_icon} {c.field} — {c.status.value}**")
            st.write(c.message)
            if c.expected is not None or c.found is not None:
                with st.expander("Details"):
                    st.markdown(f"**Application says:** {c.expected or '—'}")
                    st.markdown(f"**Label shows:** {c.found or '—'}")
                    if c.score is not None:
                        st.caption(f"Match score: {c.score:.2f}")


# ============================ HEADER ====================================
st.title("🥃 Alcohol Label Verification")
st.write("Upload a label image and the application's details. "
         "The tool reads the label and checks each required field for you. "
         "You always make the final call.")

st.toggle("Demo mode (no API key needed)", key="demo_mode",
          help="Uses a built-in sample reading so you can try the flow offline.")

mode = st.radio("What would you like to do?",
                ["Check one label", "Check a batch of labels"],
                horizontal=True)

# ============================ SINGLE ====================================
if mode == "Check one label":
    image = st.file_uploader("1. Label image", type=["png", "jpg", "jpeg", "webp"])
    st.markdown("**2. Application details**")
    brand = st.text_input("Brand name (from the application)")
    abv = st.text_input("Alcohol content (from the application)",
                        placeholder="e.g. 45% Alc./Vol.")

    if st.button("Verify label", type="primary"):
        extractor, err = pick_extractor()
        if err:
            st.error(f"The reading service is not configured: {err}\n\n"
                     "Turn on **Demo mode** above to try the tool without a key.")
        elif image is None:
            st.error("Please upload a label image first.")
        else:
            data = image.getvalue()
            expected = {"brand_name": brand.strip(),
                        "alcohol_content": abv.strip()}
            with st.spinner("Reading the label…"):
                report = run(extractor, image.name, data, image.type, expected)
            render_report(report, data)

# ============================ BATCH =====================================
else:
    st.write("Upload many labels at once. Results stream in as each is checked.")
    images = st.file_uploader("Label images", type=["png", "jpg", "jpeg", "webp"],
                              accept_multiple_files=True)
    st.caption("Optional: a CSV with columns filename, brand_name, alcohol_content "
               "to check each label against its application. Without it, the tool "
               "checks that required fields are simply present and well-formed.")
    csv_file = st.file_uploader("Expected values (CSV, optional)", type=["csv"])

    if st.button("Verify batch", type="primary"):
        extractor, err = pick_extractor()
        if err:
            st.error(f"The reading service is not configured: {err}\n\n"
                     "Turn on **Demo mode** above to try the tool without a key.")
        elif not images:
            st.error("Please upload at least one label image.")
        else:
            expected_by_file: dict[str, dict] = {}
            if csv_file is not None:
                reader = csv.DictReader(io.StringIO(csv_file.getvalue().decode()))
                for row in reader:
                    expected_by_file[(row.get("filename") or "").strip()] = {
                        "brand_name": (row.get("brand_name") or "").strip(),
                        "alcohol_content": (row.get("alcohol_content") or "").strip(),
                    }

            jobs = [(img.name, img.getvalue(), img.type,
                     expected_by_file.get(img.name, {})) for img in images]

            progress = st.progress(0.0, text="Starting…")
            summary = st.empty()
            table_area = st.container()
            counts = {Status.PASS: 0, Status.FAIL: 0, Status.REVIEW: 0}
            rows = []
            done = 0

            # Concurrency keeps a 300-label job from looking frozen. A modest
            # pool respects provider rate limits while staying responsive.
            with cf.ThreadPoolExecutor(max_workers=8) as pool:
                futures = {pool.submit(run, extractor, name, b, m, exp): name
                           for (name, b, m, exp) in jobs}
                for fut in cf.as_completed(futures):
                    rep = fut.result()
                    counts[rep.overall] += 1
                    done += 1
                    rows.append({
                        "filename": rep.label_id,
                        "result": rep.overall.value,
                        "brand_name": rep.extraction.brand_name or "",
                        "alcohol_content": rep.extraction.alcohol_content or "",
                        "warning_ok": next(
                            (c.status.value for c in rep.checks
                             if c.field == "Government warning"), ""),
                        "seconds": f"{rep.seconds:.1f}",
                        "note": rep.error or "",
                    })
                    progress.progress(done / len(jobs),
                                      text=f"Checked {done} of {len(jobs)}")
                    summary.markdown(
                        f"✅ **{counts[Status.PASS]} passed**  ·  "
                        f"❌ **{counts[Status.FAIL]} failed**  ·  "
                        f"⚠️ **{counts[Status.REVIEW]} need review**")

            progress.empty()
            rows.sort(key=lambda r: {"FAIL": 0, "NEEDS REVIEW": 1, "PASS": 2}
                      .get(r["result"], 3))
            table_area.dataframe(rows, use_container_width=True, hide_index=True)

            out = io.StringIO()
            writer = csv.DictWriter(out, fieldnames=list(rows[0].keys()))
            writer.writeheader()
            writer.writerows(rows)
            st.download_button("Download results (CSV)", out.getvalue(),
                               "label_results.csv", "text/csv")
