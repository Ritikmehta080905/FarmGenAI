"""
backend/core/metrics.py

Custom Prometheus telemetry counters for FarmGenAI multi-agent workflows,
contracts, worker reliability, and LLM provider calls.
"""

import logging

logger = logging.getLogger("backend.core.metrics")


class _NoOpMetric:
    def labels(self, *args, **kwargs):
        return self

    def inc(self, amount: float = 1.0):
        return None


try:
    from prometheus_client import Counter

    NEGOTIATIONS_STARTED = Counter(
        "farmgenai_negotiations_started_total",
        "Total negotiations initiated",
        ["workflow_mode"],
    )
    DEALS_FINALIZED = Counter(
        "farmgenai_deals_finalized_total",
        "Total deals finalized via API or orchestrator",
        ["status"],
    )
    CONTRACTS_SIGNED = Counter(
        "farmgenai_contracts_signed_total",
        "Total supply-chain contracts signed via HITL approval",
        ["is_dry_run"],
    )
    WORKER_JOBS = Counter(
        "farmgenai_worker_jobs_total",
        "Total agent worker jobs by outcome",
        ["outcome"],
    )
    LLM_REQUESTS = Counter(
        "farmgenai_llm_requests_total",
        "Total LLM generation attempts by provider and outcome",
        ["provider", "outcome"],
    )
except Exception as exc:
    logger.warning(f"prometheus_client metrics unavailable, using no-op counters: {exc}")
    NEGOTIATIONS_STARTED = _NoOpMetric()
    DEALS_FINALIZED = _NoOpMetric()
    CONTRACTS_SIGNED = _NoOpMetric()
    WORKER_JOBS = _NoOpMetric()
    LLM_REQUESTS = _NoOpMetric()
