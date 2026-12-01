"""Read-through experiment history. SimulationRecord owns attempts, Vault owns submissions."""

from collections import defaultdict
from typing import Any

from sqlalchemy import func, or_, select

from ..db.models import (
    CampaignExperiment,
    CampaignReview,
    ResearchCampaign,
    ResearchCandidate,
    ResearchExposure,
    SimStatus,
    SimulationRecord,
    Study,
    Trial,
)


def outcome(record: SimulationRecord) -> str:
    message = (record.message or "").lower()
    if record.status == SimStatus.CANCELLED:
        return "cancelled"
    if record.status in {SimStatus.ORPHANED, SimStatus.PENDING} or any(
        word in message
        for word in (
            "uncertain send",
            "unattributed batch",
            "no child result",
            "did not report a result",
        )
    ):
        return "uncertain"
    if record.status == SimStatus.SKIPPED:
        return "reused" if record.alpha_id else "skipped"
    if record.status in {SimStatus.COMPLETE, SimStatus.WARNING} and record.alpha_id:
        return "returned"
    if record.status in {SimStatus.ERROR, SimStatus.FAILED, SimStatus.REJECTED, SimStatus.TIMEOUT}:
        return "failed"
    return str(record.status).lower()


async def history(state: Any, after: int, limit: int) -> dict[str, Any]:
    query = select(SimulationRecord).where(
        SimulationRecord.is_batch.is_(False), ~SimulationRecord.task.startswith("research-offline-")
    )
    async with state.db.session() as session:
        records = list(
            await session.scalars(
                query.where(SimulationRecord.id > after).order_by(SimulationRecord.id).limit(limit)
            )
        )
        returned = await session.scalar(
            select(func.count(func.distinct(SimulationRecord.alpha_id))).where(
                SimulationRecord.is_batch.is_(False),
                ~SimulationRecord.task.startswith("research-offline-"),
                SimulationRecord.status.in_(
                    [SimStatus.COMPLETE, SimStatus.WARNING, SimStatus.SKIPPED]
                ),
            )
        )
        links = defaultdict(list)
        for trial, study, candidate in await session.execute(
            select(Trial, Study, ResearchCandidate)
            .join(Study, Study.id == Trial.study_id)
            .outerjoin(
                ResearchCandidate,
                or_(
                    ResearchCandidate.quick_trial_id == Trial.id,
                    ResearchCandidate.full_trial_id == Trial.id,
                ),
            )
            .where(Trial.simulation_record_id.in_([r.id for r in records]))
            .order_by(Trial.id)
        ):
            links[trial.simulation_record_id].append(
                {
                    "studyId": study.id,
                    "route": study.sampler,
                    "trialId": trial.id,
                    "parameters": trial.params,
                    "lineage": {
                        "campaignId": candidate.campaign_id,
                        "candidateId": candidate.id,
                        "hypothesisId": candidate.hypothesis_id,
                        "hypothesisFamily": candidate.provenance.get("family"),
                        "sourceFamily": candidate.provenance.get("sourceFamily"),
                        "parentCandidateId": (candidate.provenance.get("assistant") or {}).get(
                            "parentCandidateId"
                        ),
                        "libraryTemplateId": (candidate.provenance.get("assistant") or {}).get(
                            "libraryTemplateId"
                        ),
                        "report": f"/api/research/{candidate.campaign_id}/download",
                    }
                    if candidate
                    else None,
                    "inspectedWindows": study.inspected_windows or None,
                    "state": trial.state,
                    "result": trial.result,
                }
            )
    submitted = {
        r["alpha_id"]: r.get("date_submitted") for r in await state.alphas.submitted_members()
    }
    return {
        "distinctReturnedAlphaIds": returned,
        "vaultSubmittedMembers": len(submitted),
        "nextAfter": records[-1].id if len(records) == limit else None,
        "records": [
            {
                "recordId": r.id,
                "configurationKey": r.configuration_key,
                "task": r.task,
                "request": r.payload,
                "status": r.status,
                "providerStatus": r.platform_status,
                "outcome": outcome(r),
                "platformId": r.platform_id,
                "parentRecordId": r.parent_record_id,
                "alphaId": r.alpha_id,
                "createdAt": r.created_at,
                "sentAt": r.sent_at,
                "finishedAt": r.finished_at,
                "errorOrNote": r.message,
                "trials": links[r.id],
                "submittedMember": r.alpha_id in submitted,
                "submittedAt": submitted.get(r.alpha_id),
                "validationExposure": "see linked research review" if links[r.id] else "unknown",
            }
            for r in records
        ],
    }


async def window_used(
    session: Any,
    region: str,
    start: str,
    end: str,
    *,
    mode: str,
    exclude_campaign: int | None = None,
    exclude_experiment: int | None = None,
) -> bool:
    query = (
        select(ResearchExposure.id)
        .join(ResearchCampaign)
        .where(
            ResearchCampaign.mode == mode,
            ResearchExposure.region == region,
            ResearchExposure.start <= end,
            ResearchExposure.end >= start,
        )
    )
    if exclude_campaign is not None:
        query = query.where(
            (ResearchExposure.campaign_id != exclude_campaign)
            | (ResearchExposure.purpose == "assistant_inspection")
        )
    if await session.scalar(query.limit(1)):
        return True
    if mode == "offline":
        return False
    for windows in await session.scalars(
        select(Study.inspected_windows).where(Study.inspected_windows.is_not(None))
    ):
        if any(
            w["region"] == region and w["start"] <= end and w["end"] >= start
            for w in (windows or {}).values()
        ):
            return True
    for experiment, reviewed in await session.execute(
        select(CampaignExperiment, CampaignReview.id).outerjoin(CampaignReview)
    ):
        if experiment.id == exclude_experiment:
            continue
        plan = experiment.plan
        if (
            plan.get("region") == region
            and reviewed
            and plan["validationStart"] <= end
            and plan["validationEnd"] >= start
        ):
            return True
        if plan.get("region") == region and experiment.source and start < plan["validationStart"]:
            return True  # A discovery-ranked lab shortlist inspected historical PnL.
    return False


async def observe_lab(db: Any, task_id: int, stored: dict[str, dict[str, Any]]) -> None:
    """Record known test windows shown on lab results. Legacy viewing remains unknown."""
    from sqlalchemy import text

    from ..db.models import utcnow

    windows = {
        (str(r["region"]), str(r["test_start"]), str(r["end_date"]))
        for r in stored.values()
        if r.get("region") and r.get("test_start") and r.get("end_date")
    }
    if not windows:
        return
    async with db.session() as session:
        await session.execute(text("BEGIN IMMEDIATE"))
        study = await session.get(Study, task_id)
        if study is None:
            return
        history = dict(study.inspected_windows or {})
        for region, start, end in sorted(windows):
            key = f"{region}/{start}/{end}"
            history.setdefault(
                key,
                {
                    "region": region,
                    "start": start,
                    "end": end,
                    "source": f"lab-task:{task_id}:top",
                    "observedAt": utcnow().isoformat(),
                },
            )
        if history != study.inspected_windows:
            study.inspected_windows = history
