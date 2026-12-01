"""Explain the native evidence independently of research confidence and local portfolio metrics."""

import hashlib
import json
from datetime import datetime, timedelta
from typing import Any

from ..vault.yields import is_power_pool, verdict


def portfolio_fingerprint(submitted: list[dict[str, Any]]) -> str:
    members = sorted(
        (
            str(r["alpha_id"]),
            str(r.get("date_submitted")),
            str(r.get("classifications")),
            str(r.get("region")),
            str(r.get("sharpe")),
            str(r.get("turnover")),
        )
        for r in submitted
    )
    return hashlib.sha256(json.dumps(members).encode()).hexdigest()


def native_assessment(
    checks: list[dict[str, Any]],
    mode: str | None,
    observed: datetime | None,
    as_of: datetime,
    source: str,
) -> dict[str, Any]:
    native = verdict(checks, mode) if mode == "FULL" else None
    regular = (
        "requires separate Regular evidence" if is_power_pool(checks) else native or "unverified"
    )
    if mode == "FULL" and not is_power_pool(checks):
        production = {c.get("result") for c in checks if c.get("name") == "PROD_CORRELATION"}
        if "FAIL" in production:
            regular = "refused"
        elif "PENDING" in production and regular != "refused":
            regular = "pending"
    margins = []
    for check in checks:
        value, limit, name = check.get("value"), check.get("limit"), str(check.get("name"))
        if not isinstance(value, int | float) or not isinstance(limit, int | float):
            continue
        if name.startswith("LOW_"):
            margin = value - limit
        elif name.startswith("HIGH_") or name in {
            "PROD_CORRELATION",
            "SELF_CORRELATION",
            "POWER_POOL_CORRELATION",
        }:
            margin = limit - value
        else:
            continue
        margins.append(
            {
                "name": name,
                "headroom": round(margin, 8),
                "narrowPass": check.get("result") == "PASS" and 0 <= margin <= abs(limit) * 0.05,
            }
        )
    fresh = observed is not None and timedelta(0) <= as_of - observed <= timedelta(hours=24)
    return {
        "checks": checks,
        "source": source,
        "observedAt": observed.isoformat() if observed else None,
        "freshness": "unknown" if observed is None else "fresh" if fresh else "stale",
        "freshnessHours": 24,
        "nativeVerdict": native,
        "thresholdMargins": margins,
        "narrowPassDefinition": "Within 5% of the recorded numeric threshold on its passing side.",
        "powerPool": native if is_power_pool(checks) else "unverified",
        "regular": regular,
        "submissionReady": False,
    }
