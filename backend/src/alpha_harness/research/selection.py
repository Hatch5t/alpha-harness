"""Bounded comparison on a common dated panel, with a chronological evaluation tail."""

from functools import cache
from itertools import permutations
from typing import TYPE_CHECKING, Any

import numpy as np

from ..tools import power_pool
from ..vault import metrics, yields
from .evidence import usable

if TYPE_CHECKING:
    from datetime import date

    from ..vault.store import PnlGrid


def compare(
    grid: PnlGrid,
    meta: dict[str, dict[str, Any]],
    candidates: list[str],
    pools: dict[str, list[str]],
    baseline: list[str],
    series: dict[str, dict[date, tuple[float, float]]],
    greedy: list[str],
) -> dict[str, Any]:
    """Select by discovery only. Later-period scores never enter the search."""
    ids = sorted(set(candidates))
    baseline = sorted(set(baseline))
    result: dict[str, Any] = {
        "available": False,
        "proposed": None,
        "greedy": greedy,
        "baseline": sorted(baseline),
        "submissionReady": False,
        "assumptions": (
            "Local equal gross-book allocation across submitted members and "
            "picks. Common finite PnL and turnover dates only. Linear one-way "
            "turnover costs; no crossing or market impact. First two thirds for "
            "ranking, five observed sessions embargo, remaining dates for "
            "exploratory evaluation. Current native screens and historical "
            "shortlist introduce selection bias."
        ),
        "objective": (
            "Maximize the smaller discovery Sharpe gain at 2 and 5 bps, less 0.05 "
            "per repeated source family. Compare the unchanged portfolio and "
            "feasible ordered subsets of up to three. Lexical order breaks ties."
        ),
    }
    if not 1 <= len(ids) <= 8:
        return result | {"reason": "Compare one to eight shortlisted candidates."}
    initial = {}
    pair_rows = {}
    for a in ids:
        region = power_pool.scope_of(meta[a])
        initial[a] = power_pool.correlate(grid, meta, [a], pools.get(region or "", []))[0]
        pair_rows[a] = {
            b: power_pool.correlate(grid, meta, [a], [b])[0]
            for b in ids
            if b != a and meta[b].get("region") == region
        }
    result.update(
        submittedPowerPool=initial,
        candidatePairs=pair_rows,
        productionCorrelation={a: meta[a].get("prod_correlation") for a in ids},
    )
    eligible = []
    excluded = {}
    for a in ids:
        checks = yields.checks_of(meta[a].get("checks"))
        if (
            meta[a].get("simulation_mode") != "FULL"
            or a in baseline
            or not meta[a].get("region")
            or not yields.is_power_pool(checks)
            or yields.verdict(checks, meta[a].get("simulation_mode")) != "submittable"
        ):
            excluded[a] = "Native Power Pool checks are missing, pending or refused."
        elif initial[a]["verdict"] not in power_pool.PASSING:
            excluded[a] = initial[a]["verdict"]
        elif not series.get(a):
            excluded[a] = "Daily PnL and turnover unavailable."
        else:
            eligible.append(a)
    result["excluded"] = excluded
    if not eligible or not baseline:
        return result | {
            "reason": (
                "Submitted baseline and eligible candidates with complete series are required."
            )
        }
    universe = list(dict.fromkeys([*sorted(baseline), *eligible]))
    clean = {a: usable(series.get(a, {})) for a in universe}
    days = sorted(set.intersection(*(set(s) for s in clean.values())))
    split = len(days) * 2 // 3
    if len(days) - split - 5 < 60:
        return result | {
            "reason": "Fewer than 60 aligned evaluation days after the embargo.",
            "alignedDays": len(days),
        }
    result["windows"] = {
        "discovery": [days[0].isoformat(), days[split - 1].isoformat()],
        "evaluation": [days[split + 5].isoformat(), days[-1].isoformat()],
        "alignedDays": len(days),
    }
    panel = np.array([[clean[a][d] for d in days] for a in universe])
    base = panel[: len(baseline)].sum(axis=0)
    families = {
        a: meta[a].get("source_family")
        or ("provider model outputs" if "mdl" in str(meta[a].get("expression")) else "unknown")
        for a in eligible
    }
    result["sourceFamilies"] = families

    @cache
    def scores(group: tuple[str, ...], later: bool) -> dict[str, Any]:
        values = base.copy()
        for a in group:
            values += panel[universe.index(a)]
        values /= len(baseline) + len(group)
        pnl, turnover = (values[split + 5 :] if later else values[:split]).T
        stats = {}
        for cost in (0, 2, 5):
            s = metrics.stats(metrics.after_cost(pnl, turnover, cost), turnover, trim=False)
            stats[str(cost)] = (
                {"sharpe": s.sharpe, "drawdown": s.drawdown, "returns": s.returns} if s else {}
            )
        return stats

    @cache
    def feasible(a: str, preceding: tuple[str, ...]) -> bool:
        region = meta[a]["region"]
        members = [
            *pools.get(region or "", []),
            *(b for b in preceding if meta[b]["region"] == region),
        ]
        return power_pool.correlate(grid, meta, [a], members)[0]["verdict"] in power_pool.PASSING

    baseline_stats = scores((), False)
    if any(baseline_stats[c].get("sharpe") is None for c in ("2", "5")):
        return result | {"reason": "Baseline risk-adjusted performance is undefined."}
    best, best_score, compared = (), 0.0, 1
    for size in range(1, min(3, len(eligible)) + 1):
        for seq in permutations(eligible, size):
            if not all(feasible(a, tuple(sorted(seq[:i]))) for i, a in enumerate(seq)):
                continue
            stats = scores(tuple(sorted(seq)), False)
            if any(stats[c].get("sharpe") is None for c in ("2", "5")):
                continue
            compared += 1
            concentration = size - len({families[a] for a in seq})
            value = (
                min(stats[c]["sharpe"] - baseline_stats[c]["sharpe"] for c in ("2", "5"))
                - 0.05 * concentration
            )
            if value > best_score:
                best, best_score = seq, value
    greedy_prefix = tuple(a for a in greedy[:3])
    greedy_comparable = all(a in eligible for a in greedy_prefix)
    return result | {
        "available": True,
        "proposed": list(best),
        "objectiveValue": best_score,
        "sequencesCompared": compared,
        "singleAdditions": {
            a: {"discovery": scores((a,), False), "evaluation": scores((a,), True)}
            for a in eligible
        },
        "mutuallyBlockingPairs": [
            [a, b]
            for a in ids
            for b in pair_rows[a]
            if a < b and pair_rows[a][b]["verdict"] == pair_rows[b][a]["verdict"] == "blocked"
        ],
        "baselineEvaluation": scores((), True),
        "proposedDiscovery": scores(tuple(sorted(best)), False),
        "proposedEvaluation": scores(tuple(sorted(best)), True),
        "greedyPrefix": greedy_prefix,
        "greedyDiscovery": scores(tuple(sorted(greedy_prefix)), False)
        if greedy_comparable
        else None,
        "greedyEvaluation": scores(tuple(sorted(greedy_prefix)), True)
        if greedy_comparable
        else None,
    }
