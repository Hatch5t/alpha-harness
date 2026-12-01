"""Validate concrete research requests against one snapshot of each cached market."""

from collections import defaultdict
from typing import TYPE_CHECKING

from ..brain.platform import POWER_POOL_MAX_FIELDS, POWER_POOL_MAX_OPERATORS
from ..brain.settings_schema import validate_settings
from ..catalog.queries import CatalogQueries, Tuple4
from .fastexpr import (
    Node,
    ParseError,
    data_fields,
    operator_count,
    operator_table,
    parse,
    validate,
    vector_problems,
    walk,
)

if TYPE_CHECKING:
    from ..brain.schemas import SimulationRequest
    from .study import Optimizer


async def preflight(
    optimizer: Optimizer, requests: list[SimulationRequest], *, power_pool: bool
) -> list[list[str]]:
    problems: list[list[str]] = [[] for _ in requests]
    operators = operator_table(await optimizer.metadata.cached_operators() or [])
    schema = await optimizer.metadata.cached_settings_schema()
    if not operators or not schema:
        raise ValueError("Refresh cached market settings and account operators before dispatch.")
    markets: dict[tuple[str, str, int, str], list[tuple[int, Node]]] = defaultdict(list)
    for i, request in enumerate(requests):
        problems[i].extend(validate_settings(schema, request.to_wire()["settings"]))
        try:
            tree = parse(request.regular or "")
        except (ParseError, RecursionError) as exc:
            problems[i].append(f"Invalid expression: {exc}")
            continue
        s = request.settings
        markets[(s.instrument_type, s.region, s.delay, s.universe)].append((i, tree))
    queries = CatalogQueries(optimizer.alphas.catalog)
    for (instrument, region, delay, universe), trees in markets.items():
        names = sorted(
            {n.value for _, tree in trees for _, n in walk(tree) if n.kind in {"name", "assign"}}
        )
        scope = Tuple4(instrument_type=instrument, region=region, delay=delay, universe=universe)
        rows = await queries.fields_by_id(scope, names)
        types = {str(r["field_id"]): str(r["field_type"]) for r in rows}
        for i, tree in trees:
            problems[i].extend(validate(tree, operators, types.keys()))
            problems[i].extend(vector_problems(tree, types))
            if power_pool and (
                operator_count(tree) > POWER_POOL_MAX_OPERATORS
                or len(data_fields(tree)) > POWER_POOL_MAX_FIELDS
            ):
                problems[i].append("Expression exceeds Power Pool field or operator limits.")
    return problems
