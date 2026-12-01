"""Build versioned candidate reports from saved research evidence and a dated Vault extract."""

import argparse
import gzip
import hashlib
import json
from datetime import date, datetime
from pathlib import Path
from typing import Any

import numpy as np

from ..labs.fastexpr import data_fields, parse
from ..tools import power_pool
from .assessments import native_assessment
from .selection import compare


def replay(folder: Path, inputs: Path) -> dict[str, Any]:
    sources = {}

    def read(name: str) -> Any:
        raw = (folder / name).read_bytes()
        sources[name] = hashlib.sha256(raw).hexdigest()
        return json.loads(raw)

    with gzip.open(inputs, "rt") as stream:
        snapshot = json.load(stream)
    meta = snapshot["meta"]
    for row in meta.values():
        for key in ("end_date", "test_start"):
            if row.get(key):
                row[key] = date.fromisoformat(row[key])
    grid_ids, grid_days, grid_values = snapshot["grid"]
    grid = grid_ids, list(map(date.fromisoformat, grid_days)), np.array(grid_values, dtype=float)
    series = {
        a: {date.fromisoformat(day): tuple(v) for day, v in values.items()}
        for a, values in snapshot["series"].items()
    }
    recs = read("recommendations.json")
    groups = snapshot["pools"]
    saved = {r["alphaId"]: r for r in recs["candidates"]}
    ids = list(saved)
    picks, blocked, unmeasured = power_pool.submission_order(grid, meta, ids, groups)
    comp = compare(
        grid, meta, ids, groups, snapshot["baseline"], series, [r["alphaId"] for r in picks]
    )
    results = {r["alphaId"]: r for r in read("results.json")}
    plans = {t["task"]["id"]: t["plan"] for t in read("tasks.json")}
    hypotheses = {h["plan"]: h for h in read("hypotheses.json")}
    costs = {n: read(f"cost-{n}bps.json")["figures"] for n in (1, 2, 5)}
    reports = []
    as_of = datetime.fromisoformat(snapshot["observedAt"])
    for a in ids:
        page = read(f"{a}-page.json")
        perf = read(f"{a}-performance.json")
        checks = read(f"{a}-check.json")["is"]["checks"]
        r = results[a]
        if parse(page["code"]) != parse(r["expression"]) or any(
            page["settings"].get(k) != v for k, v in r["settings"].items()
        ):
            raise ValueError(f"Saved expression or settings mismatch for {a}")
        fields = []
        for field in data_fields(parse(page["code"])):
            name = f"field-{field}.json"
            fields.append(
                read(name)
                if (folder / name).is_file()
                else {"field_id": field, "description": None}
            )
        timestamp = snapshot["checkTimes"].get(a)
        native = native_assessment(
            checks,
            "FULL",
            datetime.fromisoformat(timestamp) if timestamp else None,
            as_of,
            f"{a}-check.json",
        )
        reports.append(
            {
                "alphaId": a,
                "name": page["name"],
                "expression": page["code"],
                "settings": page["settings"],
                "requestedSettings": r["settings"],
                "description": page["description"],
                "fields": fields,
                "source": {
                    "taskId": r["taskId"],
                    "trialId": r["trialId"],
                    "plan": plans[r["taskId"]],
                    "sourceFamily": meta[a]["source_family"],
                },
                "originalHypothesis": hypotheses[plans[r["taskId"]]],
                "gross": page["periods"],
                "costScenarios": {str(n): figures.get(a) for n, figures in costs.items()},
                "nativeAssessment": native,
                "productionCorrelation": meta[a].get("prod_correlation"),
                "candidatePairs": comp["candidatePairs"][a],
                "submittedPowerPool": comp["submittedPowerPool"][a],
                "localPortfolioWithCandidate": comp.get("singleAdditions", {}).get(a),
                "localPortfolioWithoutCandidate": comp.get("baselineEvaluation"),
                "failureConditions": [
                    "The directional hypothesis fails if later net returns reverse after costs.",
                    "Recheck contribution if incremental performance disappears on later dates.",
                ],
                "savedNativePortfolioComparison": saved[a].get("portfolioBeforeAndAfter"),
                "nativeGrossPortfolio": {
                    "partition": perf["partitionName"],
                    "fetchedAt": perf["fetchedAt"],
                    "stats": perf["stats"],
                },
                "blockedByGreedyPick": blocked.get(a),
                "unmeasuredInGreedyOrder": a in unmeasured,
                "submittedAtSnapshot": page["status"],
                "validationExposure": "exploratory",
                "limitations": [
                    "The shortlist and reported test periods were inspected during selection.",
                    (
                        "The saved provider-model inputs may share information. "
                        "Publication timing requires separate verification."
                    ),
                ],
                "submissionReady": False,
            }
        )
    return {
        "formatVersion": 1,
        "asOf": snapshot["observedAt"],
        "runAudit": recs["audit"],
        "portfolioComparison": comp,
        "candidates": reports,
        "evidenceSha256": sources,
        "vaultExtractSha256": hashlib.sha256(inputs.read_bytes()).hexdigest(),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    for arg in ("evidence", "portfolio_input", "output"):
        parser.add_argument(arg, type=Path)
    args = parser.parse_args()
    report = replay(args.evidence, args.portfolio_input)
    args.output.write_text(json.dumps(report, indent=2, sort_keys=True, allow_nan=False) + "\n")


if __name__ == "__main__":
    main()
