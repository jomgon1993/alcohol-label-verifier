"""Pipeline: glue the extraction and verification layers together.

Kept separate so the two layers stay independent (neither imports the other).
This is the only place that knows about both. It also captures latency, which
the UI surfaces to make the ~5-second performance promise visible.
"""

from __future__ import annotations

import time
from dataclasses import dataclass, field

from extraction.base import Extraction, Extractor
from verification.checks import (
    CheckResult,
    Status,
    check_alcohol_content,
    check_brand_name,
    check_government_warning,
    overall_status,
)


@dataclass
class LabelReport:
    label_id: str
    extraction: Extraction
    checks: list[CheckResult] = field(default_factory=list)
    overall: Status = Status.REVIEW
    seconds: float = 0.0
    error: str | None = None


def verify_extraction(extraction: Extraction, expected: dict) -> list[CheckResult]:
    """Run all applicable checks. Pure: no I/O. `expected` holds the values from
    the application form (brand_name, alcohol_content). Checks are skipped only
    when there is nothing to compare against."""
    results: list[CheckResult] = []
    if expected.get("brand_name"):
        results.append(check_brand_name(expected["brand_name"], extraction.brand_name))
    if expected.get("alcohol_content"):
        results.append(check_alcohol_content(
            expected["alcohol_content"], extraction.alcohol_content))
    # The Government Warning is mandatory on every label, so always check it.
    results.append(check_government_warning(
        extraction.government_warning_text,
        extraction.government_warning_prefix_is_bold))
    return results


def run(extractor: Extractor, label_id: str, image_bytes: bytes,
        mime_type: str, expected: dict) -> LabelReport:
    """Extract one label and verify it, capturing latency and any failure."""
    started = time.perf_counter()
    try:
        extraction = extractor.extract(image_bytes, mime_type)
    except Exception as exc:  # surfaced to the agent as a clear message, never a trace
        return LabelReport(label_id, Extraction(readable=False), [],
                           Status.REVIEW, time.perf_counter() - started,
                           error=f"Could not read this label: {exc}")

    if not extraction.readable:
        report = LabelReport(label_id, extraction, [], Status.REVIEW,
                             time.perf_counter() - started,
                             error=extraction.unreadable_reason
                             or "Label image was not clear enough to verify.")
        return report

    checks = verify_extraction(extraction, expected)
    return LabelReport(label_id, extraction, checks, overall_status(checks),
                       time.perf_counter() - started)
