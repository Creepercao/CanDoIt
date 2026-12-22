"""Run budget — bounded execution limits for one agent run.

Unbounded agent loops are a safety problem: a mis-planned task graph can spawn
waves forever, and goal-driven remediation can keep re-planning.  ``RunBudget``
is a per-run counter object that every loop iteration must consult.
"""

from __future__ import annotations

import os
import time
from dataclasses import dataclass, field


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if raw is None:
        return default
    try:
        return max(0, int(float(raw)))
    except (TypeError, ValueError):
        return default


def _env_float(name: str, default: float) -> float:
    raw = os.environ.get(name)
    if raw is None:
        return default
    try:
        return max(0.0, float(raw))
    except (TypeError, ValueError):
        return default


@dataclass
class RunBudget:
    """Durable counters plus hard limits for a single run."""

    max_steps: int = 32
    max_waves: int = 12
    max_replans: int = 1
    max_wall_seconds: float = 1800.0
    max_llm_reviews: int = 6
    max_retries: int = 12
    max_concurrency: int = 8
    max_model_concurrency: int = 4
    max_tokens: int = 0
    max_cost_usd: float = 0.0
    tokens: int = 0
    cost_usd: float = 0.0
    reserved_tokens: int = 0
    reserved_usd: float = 0.0
    estimated_calls: int = 0
    unpriced_calls: int = 0
    denied_calls: int = 0
    model_limits: dict[str, int] = field(default_factory=dict)
    peak_concurrency: int = 0
    peak_by_model: dict[str, int] = field(default_factory=dict)
    throttles: int = 0
    queue_seconds: float = 0.0

    steps: int = 0
    waves: int = 0
    replans: int = 0
    llm_reviews: int = 0
    retries: int = 0
    started_at: float = field(default_factory=time.monotonic)

    # ── construction ───────────────────────────────────────────────────

    @classmethod
    def from_env(cls, **overrides) -> "RunBudget":
        params = {
            "max_steps": _env_int("AGENT_MAX_STEPS", 32),
            "max_waves": _env_int("AGENT_MAX_WAVES", 12),
            "max_replans": _env_int("AGENT_MAX_REPLANS", 1),
            "max_wall_seconds": _env_float("AGENT_MAX_WALL_SECONDS", 1800.0),
            "max_llm_reviews": _env_int("SAFETY_MAX_LLM_REVIEWS", 6),
            "max_retries": _env_int("AGENT_MAX_RETRIES", 12),
            "max_tokens": _env_int("AGENT_MAX_TOKENS", 0),
            "max_cost_usd": _env_float("AGENT_MAX_COST_USD", 0),
            "max_concurrency": max(1, _env_int("AGENT_MAX_CONCURRENCY", 8)),
            "max_model_concurrency": max(1, _env_int("AGENT_MAX_MODEL_CONCURRENCY", 4)),
        }
        params.update({k: v for k, v in overrides.items() if v is not None})
        return cls(**params)

    # ── time ───────────────────────────────────────────────────────────

    @property
    def elapsed(self) -> float:
        return time.monotonic() - self.started_at

    @property
    def expired(self) -> bool:
        return self.max_wall_seconds > 0 and self.elapsed >= self.max_wall_seconds

    # ── consumption ────────────────────────────────────────────────────

    def allow_steps(self, count: int = 1) -> bool:
        if self.expired:
            return False
        return self.steps + count <= self.max_steps

    def consume_steps(self, count: int = 1) -> None:
        self.steps += count

    def model_limit(self, model: str) -> int:
        return self.model_limits.get(model, self.max_model_concurrency)

    def throttle(self, model: str) -> None:
        self.throttles += 1
        self.model_limits[model] = max(1, self.model_limit(model) // 2)

    def recover_capacity(self, model: str) -> None:
        if model in self.model_limits:
            self.model_limits[model] = min(self.max_model_concurrency, self.model_limit(model) + 1)

    def allow_wave(self) -> bool:
        if self.expired:
            return False
        return self.waves + 1 <= self.max_waves

    def consume_wave(self) -> None:
        self.waves += 1

    def allow_replan(self) -> bool:
        if self.expired:
            return False
        return self.replans < self.max_replans

    def consume_replan(self) -> None:
        self.replans += 1

    def allow_llm_review(self) -> bool:
        return self.llm_reviews < self.max_llm_reviews

    def consume_llm_review(self) -> None:
        self.llm_reviews += 1

    def allow_retry(self) -> bool:
        """Retries are capped per run so a pathological loop cannot spin."""
        if self.expired:
            return False
        return self.retries < self.max_retries

    def consume_retry(self) -> None:
        self.retries += 1

    # ── reporting ──────────────────────────────────────────────────────

    def exceeded(self) -> list[str]:
        """Return human-readable reasons the budget is exhausted."""
        reasons: list[str] = []
        if self.steps >= self.max_steps:
            reasons.append(f"步骤数达到上限 {self.max_steps}")
        if self.max_tokens and self.tokens >= self.max_tokens:
            reasons.append("模型 Token 预算已耗尽")
        if self.max_cost_usd and self.cost_usd >= self.max_cost_usd:
            reasons.append("模型费用预算已耗尽")
        if self.waves >= self.max_waves:
            reasons.append(f"执行波次达到上限 {self.max_waves}")
        if self.replans >= self.max_replans:
            reasons.append(f"补救重规划达到上限 {self.max_replans}")
        if self.expired:
            reasons.append(f"运行时长达到上限 {self.max_wall_seconds:.0f}s")
        return reasons

    def snapshot(self) -> dict:
        return {
            "steps": self.steps,
            "max_tokens": self.max_tokens, "tokens": self.tokens,
            "max_cost_usd": self.max_cost_usd, "cost_usd": self.cost_usd,
            "estimated_calls": self.estimated_calls, "unpriced_calls": self.unpriced_calls,
            "denied_calls": self.denied_calls,
            "max_concurrency": self.max_concurrency,
            "max_model_concurrency": self.max_model_concurrency,
            "model_limits": dict(self.model_limits),
            "peak_concurrency": self.peak_concurrency,
            "peak_by_model": dict(self.peak_by_model),
            "throttles": self.throttles,
            "queue_seconds": round(self.queue_seconds, 4),
            "max_steps": self.max_steps,
            "waves": self.waves,
            "max_waves": self.max_waves,
            "replans": self.replans,
            "max_replans": self.max_replans,
            "llm_reviews": self.llm_reviews,
            "max_llm_reviews": self.max_llm_reviews,
            "retries": self.retries,
            "max_retries": self.max_retries,
            "elapsed_seconds": round(self.elapsed, 2),
            "max_wall_seconds": self.max_wall_seconds,
            "exhausted": self.exceeded(),
        }
