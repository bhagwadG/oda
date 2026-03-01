from __future__ import annotations

import logging
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, List, Literal, Optional

from oda.checkpointing import CheckpointStore
from oda.config import OdaConfig
from oda.llm import LlmClient, LlmUsage
from oda.schemas.candidate import Candidate
from oda.schemas.evidence import EvidencePack
from oda.schemas.deep_synthesis import DeepSynthesisResult
from oda.schemas.meta import (
    BudgetStats,
    CacheFetchStats,
    DeepSynthesisStats,
    EvidenceDigestStats,
    KilledCandidate,
    MetaJson,
    PdfEmailStats,
    PipelineResults,
    QualityGateResults,
)
from oda.schemas.scoring import IcScoreResult
from oda.schemas.signal import SignalCard
from oda.stages.s1_collect import collect_signals
from oda.stages.s2_filter import filter_signals
from oda.stages.s3_synthesize import synthesize_candidates
from oda.stages.s4_feasibility import check_feasibility
from oda.stages.s5_evidence import build_evidence_digest
from oda.stages.s5b_deep_synthesis import deep_synthesize
from oda.stages.s6_narrate import NarrativeArtifacts, narrate_outputs
from oda.stages.s7_ic_score import ic_score
from oda.stages.s8_dedupe import DedupeResult, dedupe_and_commit
from oda.slug import slugify, unique_output_dir

log = logging.getLogger(__name__)


@dataclass
class RunContext:
    run_type: Literal["digital", "physical"]
    run_date: str  # YYYY-MM-DD
    config: OdaConfig
    output_dir: Path
    slug: str = "pending"  # base slug (no collision suffix); overwritten after Stage 4
    # Initialised by run_pipeline() before Stage 1.  Keep Optional to avoid import cycles.
    llm_client: Optional[LlmClient] = None
    llm_usage: List[LlmUsage] = field(default_factory=list)  # appended by stage functions
    local_mode: bool = False
    focus_areas_override: Optional[List[str]] = None
    checkpoint_store: Optional[CheckpointStore] = None
    resume_from_checkpoint: bool = False

    @property
    def run_id(self) -> str:
        # Always matches the output directory basename (includes any -2/-3 suffix)
        return self.output_dir.name


@dataclass
class PipelineResult:
    ctx: RunContext
    signals: list[SignalCard] = field(default_factory=list)
    filtered_signals: list[SignalCard] = field(default_factory=list)
    candidates: list[Candidate] = field(default_factory=list)
    feasible_candidates: list[Candidate] = field(default_factory=list)
    killed_candidates: list[KilledCandidate] = field(default_factory=list)
    evidence_pack: EvidencePack | None = None
    deep_synthesis_result: Optional[DeepSynthesisResult] = None
    deep_synthesis_error: Optional[str] = None
    narrative: NarrativeArtifacts | None = None
    score_result: IcScoreResult | None = None
    dedupe_result: DedupeResult | None = None
    meta: MetaJson | None = None
    errors: List[str] = field(default_factory=list)


def run_pipeline(ctx: RunContext) -> PipelineResult:
    result = PipelineResult(ctx=ctx)
    store = ctx.checkpoint_store

    # Initialise shared LLM client once before Stage 1
    ctx.llm_client = LlmClient(ctx.config.llm)

    s1_ckpt = store.load_stage("s1_collect") if (store and ctx.resume_from_checkpoint) else None
    if s1_ckpt is not None:
        result.signals = [SignalCard.model_validate(x) for x in s1_ckpt.get("signals", [])]
        log.info("[s1] Resumed from checkpoint (%d signals)", len(result.signals))
    else:
        log.info("[s1] Collecting signals...")
        result.signals = collect_signals(ctx)
        log.info(f"[s1] {len(result.signals)} signals collected")
        if store:
            store.save_stage("s1_collect", {"signals": [s.model_dump() for s in result.signals]})

    s2_ckpt = store.load_stage("s2_filter") if (store and ctx.resume_from_checkpoint) else None
    if s2_ckpt is not None:
        result.filtered_signals = [SignalCard.model_validate(x) for x in s2_ckpt.get("signals", [])]
        log.info("[s2] Resumed from checkpoint (%d signals)", len(result.filtered_signals))
    else:
        log.info("[s2] Filtering signals...")
        result.filtered_signals = filter_signals(result.signals, ctx)
        log.info(f"[s2] {len(result.filtered_signals)} signals after filter")
        if store:
            store.save_stage("s2_filter", {"signals": [s.model_dump() for s in result.filtered_signals]})

    s3_ckpt = store.load_stage("s3_synthesize") if (store and ctx.resume_from_checkpoint) else None
    if s3_ckpt is not None:
        result.candidates = [Candidate.model_validate(x) for x in s3_ckpt.get("candidates", [])]
        log.info("[s3] Resumed from checkpoint (%d candidates)", len(result.candidates))
    else:
        log.info("[s3] Synthesizing candidates...")
        result.candidates = synthesize_candidates(result.filtered_signals, ctx)
        log.info(f"[s3] {len(result.candidates)} candidates synthesized")
        if store:
            store.save_stage("s3_synthesize", {"candidates": [c.model_dump() for c in result.candidates]})

    s4_ckpt = store.load_stage("s4_feasibility") if (store and ctx.resume_from_checkpoint) else None
    if s4_ckpt is not None:
        result.feasible_candidates = [
            Candidate.model_validate(x) for x in s4_ckpt.get("feasible_candidates", [])
        ]
        result.killed_candidates = [
            KilledCandidate.model_validate(x) for x in s4_ckpt.get("killed_candidates", [])
        ]
        ckpt_slug = s4_ckpt.get("slug")
        ckpt_output_dir = s4_ckpt.get("output_dir")
        if ckpt_slug:
            ctx.slug = ckpt_slug
        if ckpt_output_dir:
            ctx.output_dir = Path(ckpt_output_dir)
        log.info(
            "[s4] Resumed from checkpoint (%d feasible, %d killed)",
            len(result.feasible_candidates),
            len(result.killed_candidates),
        )
    else:
        log.info("[s4] Feasibility check...")
        result.feasible_candidates, result.killed_candidates = check_feasibility(
            result.candidates, ctx
        )
        log.info(
            f"[s4] {len(result.feasible_candidates)} feasible, "
            f"{len(result.killed_candidates)} killed"
        )

    # Derive slug immediately after Stage 4 so all downstream stages and output
    # paths use the real candidate slug rather than the "pending" placeholder.
    outputs_base = Path(ctx.config.app.outputs_dir)
    if not result.feasible_candidates and (s4_ckpt is None):
        ctx.slug = "halted"
        if ctx.local_mode:
            ctx.output_dir = outputs_base / f"{ctx.run_date}_{ctx.run_type}_halted"
        else:
            ctx.output_dir = unique_output_dir(outputs_base, ctx.run_date, ctx.run_type, "halted")
    elif result.feasible_candidates and (s4_ckpt is None):
        candidate = result.feasible_candidates[0]
        ctx.slug = slugify(candidate.slug or candidate.title)
        if ctx.local_mode:
            ctx.output_dir = outputs_base / f"{ctx.run_date}_{ctx.run_type}_{ctx.slug}"
        else:
            ctx.output_dir = unique_output_dir(outputs_base, ctx.run_date, ctx.run_type, ctx.slug)

    if store and s4_ckpt is None:
        store.save_stage(
            "s4_feasibility",
            {
                "feasible_candidates": [c.model_dump() for c in result.feasible_candidates],
                "killed_candidates": [k.model_dump() for k in result.killed_candidates],
                "slug": ctx.slug,
                "output_dir": str(ctx.output_dir),
            },
        )

    if not result.feasible_candidates:
        log.warning("[s4] No feasible candidates — pipeline halted.")
        result.meta = _build_meta(ctx, result, halted=True)
        return result

    candidate = result.feasible_candidates[0]
    log.info(f"[s4] slug={ctx.slug!r}  output_dir={ctx.output_dir}")

    s5_ckpt = store.load_stage("s5_evidence") if (store and ctx.resume_from_checkpoint) else None
    if s5_ckpt is not None:
        result.evidence_pack = EvidencePack.model_validate(s5_ckpt["evidence_pack"])
        log.info("[s5] Resumed from checkpoint (%d evidence links)", len(result.evidence_pack.links))
    else:
        log.info(f"[s5] Building evidence digest for: {candidate.title}")
        result.evidence_pack = build_evidence_digest(candidate, ctx)
        log.info(f"[s5] {len(result.evidence_pack.links)} evidence links")
        if store:
            store.save_stage("s5_evidence", {"evidence_pack": result.evidence_pack.model_dump()})

    s5b_ckpt = store.load_stage("s5b_deep_synthesis") if (store and ctx.resume_from_checkpoint) else None
    if s5b_ckpt is not None:
        ds_payload = s5b_ckpt.get("deep_synthesis_result")
        result.deep_synthesis_result = (
            DeepSynthesisResult.model_validate(ds_payload) if ds_payload else None
        )
        result.deep_synthesis_error = s5b_ckpt.get("deep_synthesis_error")
        log.info("[s5b] Resumed from checkpoint")
    else:
        # Stage 5b: Deep synthesis (config-gated, best-tier, graceful degradation)
        try:
            result.deep_synthesis_result = deep_synthesize(candidate, result.evidence_pack, ctx)
            result.deep_synthesis_error = None
        except Exception as exc:
            log.error("[s5b] deep_synthesize failed: %s", exc)
            result.deep_synthesis_result = None
            result.deep_synthesis_error = str(exc)
            result.errors.append(f"deep_synthesis_failed: {exc}")
        if store:
            store.save_stage(
                "s5b_deep_synthesis",
                {
                    "deep_synthesis_result": (
                        result.deep_synthesis_result.model_dump() if result.deep_synthesis_result else None
                    ),
                    "deep_synthesis_error": result.deep_synthesis_error,
                },
            )

    s6_ckpt = store.load_stage("s6_narrate") if (store and ctx.resume_from_checkpoint) else None
    if s6_ckpt is not None:
        result.narrative = NarrativeArtifacts.model_validate(s6_ckpt["narrative"])
        log.info("[s6] Resumed from checkpoint")
    else:
        log.info("[s6] Narrating outputs...")
        result.narrative = narrate_outputs(
            candidate, result.evidence_pack, result.deep_synthesis_result, ctx
        )
        if store:
            store.save_stage("s6_narrate", {"narrative": result.narrative.model_dump()})

    s7_ckpt = store.load_stage("s7_ic_score") if (store and ctx.resume_from_checkpoint) else None
    if s7_ckpt is not None:
        result.score_result = IcScoreResult.model_validate(s7_ckpt["score_result"])
        log.info("[s7] Resumed from checkpoint")
    else:
        log.info("[s7] IC scoring...")
        result.score_result = ic_score(
            result.narrative, result.evidence_pack, candidate, ctx
        )
        log.info(
            f"[s7] Score: {result.score_result.total_score} → {result.score_result.verdict}"
        )
        if store:
            store.save_stage("s7_ic_score", {"score_result": result.score_result.model_dump()})

    s8_ckpt = store.load_stage("s8_dedupe") if (store and ctx.resume_from_checkpoint) else None
    if s8_ckpt is not None:
        result.dedupe_result = DedupeResult(**s8_ckpt["dedupe_result"])
        log.info("[s8] Resumed from checkpoint")
    else:
        if ctx.local_mode:
            log.info("[s8] Local mode enabled — skipping dedupe history checks.")
            result.dedupe_result = DedupeResult(candidate_id=candidate.id, status="novel")
        else:
            log.info("[s8] Dedupe and commit...")
            result.dedupe_result = dedupe_and_commit(candidate, result.score_result, ctx)
            log.info(f"[s8] Dedupe status: {result.dedupe_result.status}")
        if store:
            store.save_stage("s8_dedupe", {"dedupe_result": result.dedupe_result.__dict__})

    result.meta = _build_meta(ctx, result, halted=False)
    return result


def _build_deep_synthesis_stats(
    ctx: RunContext,
    result: PipelineResult,
    halted: bool,
    pack: Optional[EvidencePack],
) -> DeepSynthesisStats:
    """Compute deep synthesis stats for meta.json."""
    # Precedence order for skip_conditions and skip_reason:
    # 1. no_evidence_pack  2. disabled  3. execution_error  4. sqs_gate_failed
    conditions: list[str] = []
    if halted or pack is None:
        conditions.append("no_evidence_pack")
    if not ctx.config.deep_synthesis.enabled:
        conditions.append("disabled")
    if result.deep_synthesis_error is not None:
        conditions.append("execution_error")
    if pack is not None and not pack.sqs_gate_passed:
        conditions.append("sqs_gate_failed")

    ds = result.deep_synthesis_result
    if ds is not None:
        return DeepSynthesisStats(
            skipped=False,
            skip_reason="",
            skip_conditions=[],
            confidence_score=ds.confidence_score,
            claims_validated=len(ds.validated_claims),
            weaknesses_flagged=len(ds.flagged_weaknesses),
        )

    skip_reason = conditions[0] if conditions else ""
    return DeepSynthesisStats(
        skipped=True,
        skip_reason=skip_reason,
        skip_conditions=conditions,
    )


def _build_meta(ctx: RunContext, result: PipelineResult, halted: bool) -> MetaJson:
    candidate = result.feasible_candidates[0] if result.feasible_candidates else None
    pack = result.evidence_pack
    score = result.score_result
    dedupe = result.dedupe_result

    pipeline_results = PipelineResults(
        signals_collected=len(result.signals),
        signals_after_filter=len(result.filtered_signals),
        candidates_synthesized=len(result.candidates),
        candidates_after_feasibility=len(result.feasible_candidates),
        candidate_shipped_id=candidate.id if candidate else "",
        candidate_shipped_title=candidate.title if candidate else "",
    )

    evidence_stats = EvidenceDigestStats()
    if pack:
        sqs_values = [lnk.sqs for lnk in pack.links]
        tiers = {lnk.tier for lnk in pack.links}
        source_types = {lnk.source_type for lnk in pack.links}
        evidence_stats = EvidenceDigestStats(
            links_total=len(pack.links),
            links_sqs_gte_70=sum(1 for s in sqs_values if s >= 70),
            links_sqs_gte_85=sum(1 for s in sqs_values if s >= 85),
            links_sqs_lt_60=sum(1 for s in sqs_values if s < 60),
            distinct_tiers=len(tiers),
            distinct_source_types=len(source_types),
            sqs_gate_passed=pack.sqs_gate_passed,
            refs_followed_total=pack.refs_followed_total,
            refs_skipped_total=pack.refs_skipped_total,
            max_depth_reached=pack.max_depth_reached,
        )

    cache_stats = CacheFetchStats()
    if pack:
        cache_stats = CacheFetchStats(
            cache_hits=pack.cache_hits,
            cache_misses=pack.cache_misses,
            http_fetches_total=pack.cache_misses,
            fetch_count_by_domain=pack.fetch_count_by_domain,
            mcp_calls_total=pack.mcp_calls_total,
            mcp_cache_hits=pack.mcp_cache_hits,
            mcp_failures_by_connector=pack.mcp_failures_by_connector,
        )

    quality_gates = QualityGateResults()
    if score and dedupe:
        quality_gates = QualityGateResults(
            sqs_gate_passed=pack.sqs_gate_passed if pack else False,
            ic_score=score.total_score,
            ic_verdict=score.verdict,
            dedupe_result=dedupe.status,
            final_decision=score.verdict if dedupe.status == "novel" else "KILL",
        )

    # Aggregate per-stage LLM usage from ctx.llm_usage
    llm_calls_by_stage: dict[str, int] = {}
    tokens_by_stage: dict[str, int] = {}
    for entry in ctx.llm_usage:
        llm_calls_by_stage[entry.stage] = llm_calls_by_stage.get(entry.stage, 0) + 1
        tokens_by_stage[entry.stage] = tokens_by_stage.get(entry.stage, 0) + entry.total_tokens

    budget_stats = BudgetStats(
        tokens_used_by_stage=tokens_by_stage,
        llm_calls_by_stage=llm_calls_by_stage,
    )

    # Deep synthesis stats
    deep_synth_stats = _build_deep_synthesis_stats(ctx, result, halted, pack)

    # "Skeleton run" warning only applies when using the stub provider
    using_stub = ctx.config.llm.provider == "stub"
    warnings: list[str] = []
    if using_stub:
        warnings.append("Skeleton run: stub LLM provider — no real LLM calls performed.")

    return MetaJson(
        run_id=ctx.run_id,
        run_date=ctx.run_date,
        run_type=ctx.run_type,
        timezone=ctx.config.app.timezone,
        models={
            stage: getattr(ctx.config.models, stage, "unknown")
            for stage in ["scout", "filter", "synthesis", "evidence", "narration", "scoring", "dedupe",
                          "deep_synthesis"]
        },
        pipeline_results=pipeline_results,
        evidence_digest=evidence_stats,
        cache_and_fetch_stats=cache_stats,
        budget_and_cost=budget_stats,
        quality_gates=quality_gates,
        deep_synthesis=deep_synth_stats,
        pdf_and_email=PdfEmailStats(pdf_generated=False, email_sent=False),
        killed_candidates=result.killed_candidates,
        warnings=warnings,
        errors=result.errors,
    )
