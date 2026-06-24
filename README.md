# Alcohol Label Verification — Prototype

A proof-of-concept tool for TTB compliance agents. An agent uploads a label
image plus the application's expected values; the app reads the label with a
vision model and reports, in plain language, whether each required field
matches. **The agent always makes the final call** — the tool flags, it does
not decide.

> Standalone proof-of-concept. No COLA integration, no PII storage. See
> *Assumptions & trade-offs* below.

---

## What it checks

| Field | How it's checked | Why this way |
|---|---|---|
| **Brand name** | Fuzzy match (case/punctuation-insensitive) with a similarity score | `STONE'S THROW` vs `Stone's Throw` is obviously the same brand and must not be flagged as a mismatch |
| **Alcohol content** | Numeric ABV parsed from both sides and compared (proof understood as 2×ABV) | `45%` and `45% Alc./Vol. (90 Proof)` should match |
| **Government Warning** | Near-exact word-for-word match **plus** a separate, case-sensitive check that the `GOVERNMENT WARNING:` prefix is ALL CAPS | The warning is the highest-judgment check: title-casing the prefix, rewording, or shrinking the text are all common, deliberate dodges |

Each field returns **PASS / FAIL / NEEDS REVIEW** with a plain-language reason
and an expandable "application says X / label shows Y" detail.

---

## Quick start

```bash
git clone <your-repo-url>
cd alcohol-label-verifier
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
streamlit run app.py
```

The app opens at `http://localhost:8501`.

**No API key handy?** Flip the **"Demo mode (no API key needed)"** toggle in the
app to try the full flow against a built-in sample reading.

**With a key**, set one of:

```bash
export LABEL_EXTRACTOR=anthropic   # or: openai
export ANTHROPIC_API_KEY=sk-...    # or: OPENAI_API_KEY=sk-...
```

Sample labels and a sample batch CSV are in `sample_data/`.

### Run the tests

```bash
pytest -q
```

The suite encodes the exact edge cases the stakeholders raised (the
`STONE'S THROW` case, the title-case warning catch, ABV/proof parsing).

---

## Deploy (Streamlit Community Cloud — free)

1. Push this repo to GitHub.
2. At [share.streamlit.io](https://share.streamlit.io), create an app pointing
   at `app.py`.
3. In **App → Settings → Secrets**, add:
   ```toml
   LABEL_EXTRACTOR = "anthropic"
   ANTHROPIC_API_KEY = "sk-..."
   ```
4. Deploy. (Reviewers without the key can still use **Demo mode**.)

---

## Approach & tools

- **Streamlit (Python).** In a short build window it maximises the chance of a
  fully working, deployed app: one language, free one-click deploy, built-in
  secrets, trivial multi-file upload for batch. Its linear, no-chrome layout
  also suits the "a 73-year-old could use it" benchmark from the interviews.
- **One vision call per image, returning structured JSON.** Keeps each label
  inside the ~5-second response budget the Deputy Director set (the previous
  vendor died at 30–40s). Batch runs the same call concurrently and streams
  results so a 300-label job never looks frozen.
- **Layered, testable design.** `verification/` is pure functions (no I/O) and
  is fully unit-tested; `extraction/` is the model boundary; `pipeline.py` is
  the only place that knows about both; `app.py` is UI only.
- **Swappable extraction backend** (`extraction/base.py → get_extractor`). This
  is the deliberate answer to the firewall constraint IT raised — see below.

## Assumptions & trade-offs (read this part)

- **Cloud vision now, on-prem later.** IT noted the production network blocks
  outbound traffic to ML endpoints, which broke the last vendor. A cloud model
  is the right call for a *prototype* (quality, speed to build), so extraction
  sits behind a one-method interface. Production swaps in an in-tenant model
  (the agency is already on Azure → **Azure AI Document Intelligence / Azure
  OpenAI** inside the FedRAMP boundary) or a fully local engine, with no change
  to the UI or verification code. A `local_ocr` provider (e.g. Tesseract) would
  implement the same `Extractor` Protocol; it's the top item under *Next steps*.
- **The warning text is a single configurable constant** (`verification/warning.py`),
  not hardcoded throughout — both for clean code and because the mandated text
  is a live target (e.g. the 2025 Surgeon General advisory on cancer risk).
  Verify the exact current wording against ttb.gov / 27 CFR 16.21 before
  production use.
- **Bold is estimated, not asserted.** TTB requires the warning prefix to be
  bold, but bold can't be reliably read from transcribed text. The model returns
  a best-guess flag that can only downgrade a PASS to NEEDS REVIEW, and it's
  labelled as an estimate. A layout-aware model would do this properly.
- **Image quality** (glare, angle, blur) is handled gracefully but not
  corrected: an unreadable label returns a clear "please upload a clearer photo"
  message — mirroring the agents' current reject-and-request flow — rather than
  guessing. Auto-deskew/glare handling is future work.
- **No persistence / no PII storage**, per IT guidance for the exercise.
  Nothing is written to disk; images live only in the request.
- **Match thresholds** (`verification/checks.py`) are tuned by hand for the
  sample data and grouped in one place; real tuning needs a labelled set.

## Next steps (with more time)

1. A local/in-tenant `Extractor` (Tesseract or Azure Document Intelligence) to
   run entirely inside the firewall.
2. Layout-aware checks: real font-size, bold, and placement verification for the
   warning.
3. The remaining TTB fields (net contents, name/address, country of origin for
   imports) — the structure is already in place.
4. Image pre-processing (deskew, glare reduction) for the messy-photo case.
5. A labelled evaluation set to tune thresholds and measure accuracy.

## Project layout

```
app.py                       Streamlit UI (single + batch)
pipeline.py                  Orchestrates extraction + verification, times it
verification/
  warning.py                 Canonical TTB warning text (single source of truth)
  checks.py                  Pure per-field check functions
extraction/
  base.py                    Extractor Protocol, Extraction dataclass, factory
  anthropic_provider.py      Claude vision (cloud, default)
  openai_provider.py         GPT-4o vision (cloud, alternate)
  mock_provider.py           Offline demo / tests
tests/test_checks.py         Edge cases from the stakeholder interviews
sample_data/                 Two sample labels + a batch CSV
```
