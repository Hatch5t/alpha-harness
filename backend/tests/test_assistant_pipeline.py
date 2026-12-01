import hashlib
import json
import tempfile
import unittest
from datetime import UTC, date, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, patch

import numpy as np
from fastapi import FastAPI
from httpx2 import ASGITransport, AsyncClient
from sqlalchemy import select

from alpha_harness.api import alphas, research
from alpha_harness.api.deps import install_exception_handlers
from alpha_harness.brain.schemas import SimulationRequest
from alpha_harness.db.models import SimStatus, SimulationRecord
from alpha_harness.db.sqlite import Database
from alpha_harness.engine.packer import match_children
from alpha_harness.engine.slots import BatchEngine
from alpha_harness.labs.dispatch_validation import preflight
from alpha_harness.research import registry
from alpha_harness.research.assessments import native_assessment
from alpha_harness.research.library import import_library
from alpha_harness.research.mean_reversion import evaluate
from alpha_harness.research.selection import compare
from alpha_harness.research.service import ResearchService


class PipelineTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.db = Database(Path(directory.name) / "state.db")
        self.addAsyncCleanup(self.db.dispose)
        await self.db.create_all()
        self.forbidden = AsyncMock(side_effect=AssertionError("External dispatch"))
        self.state = SimpleNamespace(
            db=self.db,
            engine=None,
            optimizer=None,
            alphas=SimpleNamespace(submitted_members=AsyncMock(return_value=[])),
            llm=SimpleNamespace(generate=self.forbidden),
        )
        self.service = self.state.research = ResearchService(self.state)

    async def test_assistant_cycle_restart_and_export(self) -> None:
        app = FastAPI()
        app.state.harness = self.state
        app.include_router(research.router)
        install_exception_handlers(app)
        async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
            spec = {
                "assistantInput": True,
                "validationStart": "2025-01-01",
                "validationEnd": "2025-12-31",
                "hypothesis": "Test delayed updating in synthetic analyst scores.",
                "limits": {"quick": 1, "full": 1, "requests": 0, "tokens": 0},
                "baselineIds": ["synthetic-baseline"],
            }
            created = await client.post("/api/research", json=spec)
            self.assertEqual(created.status_code, 201, created.text)
            ident = created.json()["id"]
            url = f"/api/research/{ident}"
            await client.post(url + "/control", json={"action": "start"})
            await self.service.advance(ident)
            await self.service.advance(ident)
            self.assertEqual((await self.service.get(ident)).message, "Assistant input needed.")
            field = "synthetic_analyst_matrix"
            body = {
                "cycle": 0,
                "inspectedPeriods": [
                    {"start": "2025-03-01", "end": "2025-03-31", "source": "Earlier fixture review"}
                ],
                "batches": [
                    {
                        "datasetId": "synthetic_analyst",
                        "hypotheses": [
                            {
                                "family": "revision",
                                "mechanism": spec["hypothesis"],
                                "direction": "positive",
                                "horizon": "one week",
                                "assumptions": ["timely observations"],
                                "fieldsRequired": [field],
                                "riskFactors": ["turnover"],
                                "failureRegimes": ["oscillation"],
                                "falsificationTests": ["cost stress"],
                                "independence": "unknown",
                            }
                        ],
                        "alphas": [
                            {
                                "expression": f"rank({field})",
                                "hypothesis": 0,
                                "name": "Synthetic rank",
                                "description": "Rank the synthetic score across instruments.",
                                "fieldReasons": {field: "fixture"},
                            }
                        ],
                    }
                ],
            }
            for _ in range(2):
                response = await client.put(url + "/assistant-input", json=body)
                self.assertEqual(response.status_code, 200, response.text)
            self.state.research = self.service = ResearchService(self.state)
            with patch.object(self.service._ios["offline"], "generate", self.forbidden):
                for _ in range(24):
                    await self.service.advance(ident)
                    if (await self.service.get(ident)).status == "COMPLETE":
                        break
            report = (await client.get(url + "/download")).json()
            self.assertEqual(report["status"], "COMPLETE", report["message"])
            self.assertEqual(len(report["candidates"]), 1)
            candidate = report["candidates"][0]
            self.assertEqual(candidate["full"]["state"], "COMPLETE")
            self.assertEqual(set(report["budgets"]), {"quick", "full"})
            self.assertTrue(candidate["evidence"]["reusedWindow"])
            self.assertFalse(candidate["evidence"]["submissionReady"])
            self.assertEqual(report, (await client.get(url + "/download")).json())
            self.forbidden.assert_not_awaited()

    async def test_cross_route_hash_history_and_outcomes(self) -> None:
        engine = BatchEngine(
            self.db, None, SimpleNamespace(notify=AsyncMock()), on_unauthorized=self.forbidden
        )

        def request(expr: str, **settings: Any) -> SimulationRequest:
            base = {"region": "USA", "delay": 1, "universe": "TOP1000"}
            return SimulationRequest(settings=base | settings, regular=expr)

        first = (await engine.enqueue([request("rank(close)")], task="template"))["outcomes"][0]
        again = (await engine.enqueue([request(" rank( close );")], task="research-live-1"))[
            "outcomes"
        ][0]
        self.assertEqual(again["recordId"], first["recordId"])
        variants = [
            request("rank(close)", **v)
            for v in (
                {"delay": 0},
                {"universe": "TOP3000"},
                {"neutralization": "MARKET"},
                {"maxTrade": "ON"},
                {"simulationMode": "QUICK"},
                {"truncation": 0.04},
            )
        ]
        self.assertEqual(
            len((await engine.enqueue(variants, task="power-pool"))["queued"]), len(variants)
        )
        async with self.db.session() as session:
            rows = list(
                await session.scalars(select(SimulationRecord).order_by(SimulationRecord.id))
            )
            for r, status in zip(
                rows,
                [
                    SimStatus.COMPLETE,
                    SimStatus.WARNING,
                    SimStatus.CANCELLED,
                    SimStatus.ERROR,
                    SimStatus.ORPHANED,
                    SimStatus.SKIPPED,
                    SimStatus.QUEUED,
                ],
                strict=True,
            ):
                r.status = status
                if status in {SimStatus.COMPLETE, SimStatus.WARNING, SimStatus.SKIPPED}:
                    r.alpha_id = "same"
        history = await registry.history(self.state, 0, 100)
        self.assertEqual(history["distinctReturnedAlphaIds"], 1)
        self.assertEqual(history["vaultSubmittedMembers"], 0)
        self.assertEqual(
            {r["outcome"] for r in history["records"]},
            {"returned", "cancelled", "failed", "uncertain", "reused", "queued"},
        )

    async def test_preflight_aliases_and_vector_on_both_routes(self) -> None:
        ops = [
            {"name": "rank", "definition": "rank(x)"},
            {"name": "vec_avg", "definition": "vec_avg(x)"},
        ]
        optimizer = SimpleNamespace(
            metadata=SimpleNamespace(
                cached_operators=AsyncMock(return_value=ops),
                cached_settings_schema=AsyncMock(return_value={"region": {}}),
            ),
            alphas=SimpleNamespace(
                catalog=SimpleNamespace(
                    query=AsyncMock(
                        return_value=[
                            {"field_id": "value", "field_type": "MATRIX"},
                            {"field_id": "raw", "field_type": "VECTOR"},
                        ]
                    )
                )
            ),
        )
        exprs = [
            "value = 0; value",
            "income = 1; income",
            "rank(raw)",
            "rank(value)",
            "rank(vec_avg(raw))",
            "x = y; y = 2; x",
            "rank(value,1)",
        ]
        reqs = [
            SimulationRequest(
                settings={"region": "USA", "delay": 1, "universe": "TOP1000"}, regular=e
            )
            for e in exprs
        ]
        for pool in (True, False):
            issues = await preflight(optimizer, reqs, power_pool=pool)
            self.assertEqual(list(map(bool, issues)), [True, True, True, False, False, True, True])

    async def test_legacy_library_atomic_and_idempotent(self) -> None:
        docs = []
        entries = []
        records = []
        for i in range(20):
            expr = f"ts_mean(close, {i + 1})"
            configs = [
                {"regular": expr, "settings": {"region": "USA", "neutralization": n}}
                for n in ["A", "B", "C", "D", "E"]
            ]
            indices = []
            for config in configs:
                indices.append(len(records))
                records.append(
                    {
                        "alpha_expression": expr,
                        "alpha_settings": config,
                        "economic_rationale": "claim",
                        "data_fields_used": ["typo"],
                        "operators_used": ["ts_mean"],
                    }
                )
            docs.append({"name": f"Example {i}", "text": expr, "variables": {}})
            entries.append(
                {
                    "expression": expr,
                    "sourceRecordIndices": indices,
                    "originalConfigurations": configs,
                    "originalRationaleUnverified": "claim",
                    "declaredFieldsUnverified": ["typo"],
                    "declaredOperatorsUnverified": ["ts_mean"],
                }
            )
        source = json.dumps(records).encode()
        manifest = {
            "source": "fixture.json",
            "sourceSha256": hashlib.sha256(source).hexdigest(),
            "candidates": entries,
        }
        notebook = json.dumps(
            {"nbformat": 4, "cells": [], "metadata": {"alpha_harness": {"template_lab": docs}}}
        ).encode()
        for inserted in (20, 0):
            self.assertEqual(
                await import_library(self.db, notebook, manifest, source),
                {"expressions": 20, "configurations": 100, "inserted": inserted},
            )
        library = await research.historical_library(self.state)
        self.assertEqual(library[0]["history"]["fieldDeclarationDifferences"], ["close", "typo"])
        self.assertEqual(len({k for t in library for k in t["history"]["configurationKeys"]}), 100)
        with self.assertRaises(ValueError):
            await import_library(self.db, notebook, manifest, source + b" ")

    async def test_partial_property_patch_preserves_and_verifies(self) -> None:
        before = {
            "id": "alpha",
            "name": "keep",
            "tags": ["user"],
            "color": "BLUE",
            "category": "VALUE",
            "regular": {"code": "rank(close)"},
        }
        after = before | {"regular": before["regular"] | {"description": "revised"}}
        endpoints = SimpleNamespace(
            alpha_body=AsyncMock(side_effect=[before, after]), update_alpha=AsyncMock()
        )
        self.state.endpoints = endpoints
        with patch.object(alphas, "_info", AsyncMock(return_value=after)):
            await alphas.update_properties(
                "alpha", alphas.AlphaProperties(description="revised"), self.state
            )
        endpoints.update_alpha.assert_awaited_once_with(
            "alpha", {"regular": {"description": "revised"}}
        )
        self.assertEqual(endpoints.alpha_body.await_count, 2)

    def test_regular_and_power_pool_assessments(self) -> None:
        now = datetime.now(UTC)
        empty = native_assessment([], "FULL", None, now, "fixture")
        self.assertIsNone(empty["nativeVerdict"])
        checks = [
            {"name": "LOW_SHARPE", "result": "PASS", "limit": 1, "value": 1.02},
            {"name": "POWER_POOL_CORRELATION", "result": "PASS"},
            {"name": "PROD_CORRELATION", "result": "WARNING", "value": 0.95, "limit": 0.7},
        ]
        r = native_assessment(checks, "FULL", now, now, "fixture")
        self.assertEqual(r["powerPool"], "submittable")
        self.assertNotEqual(r["regular"], "submittable")
        self.assertTrue(r["thresholdMargins"][0]["narrowPass"])
        regular = native_assessment(
            [checks[0], checks[-1] | {"result": "FAIL"}], "FULL", now, now, "fixture"
        )
        self.assertEqual(regular["regular"], "refused")

    def test_reversal_is_lagged_normalized_and_charged(self) -> None:
        prices = np.column_stack((np.arange(20) + 100, np.arange(20) * 2 + 100))
        r = evaluate(prices)
        self.assertTrue(np.allclose(np.abs(r["weights"][6:-1]).sum(axis=1), 1))
        self.assertEqual(r["gross"][6], 0)
        self.assertGreater(r["turnover"][6], 0)
        self.assertGreater(r["turnover"][-1], 0)
        self.assertTrue(np.allclose(r["net"], r["gross"] - r["turnover"] * 0.0005))
        changed = prices.copy()
        changed[10:] *= 3
        self.assertTrue(np.array_equal(evaluate(changed)["weights"][:11], r["weights"][:11]))

    def test_partial_batch_preserves_identifiable_success(self) -> None:
        requests = {i: {"regular": f"rank(f{i})", "settings": {}} for i in range(3)}
        matched = match_children(
            requests,
            [
                ("ok", requests[1] | {"alpha": "observed"}),
                ("a", {"status": "CANCELLED"}),
                ("b", {"status": "ERROR"}),
            ],
        )
        self.assertEqual(set(matched), {1})
        self.assertEqual(matched[1]["body"]["alpha"], "observed")

    def test_mutual_blockers_and_later_evaluation(self) -> None:
        days = [date(2019, 1, 1) + timedelta(days=i) for i in range(300)]
        rng = np.random.default_rng(13)
        noise = rng.normal(0, 25000, size=len(days))
        values = np.stack(
            (noise + 5000, noise + 5000, rng.normal(0, 20000, size=len(days))), axis=1
        )
        ids = ["a", "b", "base"]
        meta = {
            a: {
                "region": "USA",
                "simulation_mode": "FULL",
                "sharpe": 2,
                "checks": json.dumps([{"name": "POWER_POOL_CORRELATION", "result": "PASS"}]),
            }
            for a in ids
        }
        series = {
            a: {d: (float(v), 0.1) for d, v in zip(days, values[:, i], strict=True)}
            for i, a in enumerate(ids)
        }
        result = compare(
            (ids, days, values), meta, ids[:2], {"USA": ["base"]}, ["base"], series, ["a"]
        )
        self.assertEqual(result["mutuallyBlockingPairs"], [["a", "b"]])
        self.assertEqual(result["sequencesCompared"], 3)
        self.assertEqual(result["proposed"], ["a"])
        self.assertEqual(result["windows"]["evaluation"][0], days[205].isoformat())
        self.assertIsNone(result["productionCorrelation"]["a"])
