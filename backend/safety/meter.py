"""Per-run admission for chat calls inside DAG tasks and local peer workers."""
from __future__ import annotations

import math
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass

from backend.observability.trace import load_pricing


class ModelLimit(RuntimeError):
    pass


@dataclass
class Scope:
    reviewer: object
    task_id: str
    denied: str = ""


_active = ContextVar("worker_model_budget", default=None)


def in_model_scope():
    return _active.get() is not None


@contextmanager
def model_scope(reviewer, task_id):
    scope = Scope(reviewer, task_id)
    token = _active.set(scope)
    try:
        yield
        # Some workers catch provider failures and produce fallback content.
        if scope.denied:
            raise ModelLimit(scope.denied)
    finally:
        _active.reset(token)


def _prices(model):
    pricing = load_pricing()
    keys = sorted(pricing, key=len, reverse=True)
    entry = next((pricing[k] for k in keys if k and k.lower() in model.lower()), None)
    if entry:
        try:
            rates = (float(entry["input"]), float(entry["output"]))
            if all(math.isfinite(rate) and rate >= 0 for rate in rates):
                return rates
        except (KeyError, ValueError, TypeError):
            pass
    return None


def _usage(response, prompt, output):
    usage = getattr(response, "usage_metadata", None) or {}
    try:
        inp, out = int(usage["input_tokens"]), int(usage["output_tokens"])
        total = int(usage.get("total_tokens", 0))
        if inp >= 0 and out >= 0 and inp + out > 0:
            return inp, max(out, total - inp), False
    except (KeyError, TypeError, ValueError, OverflowError):
        pass
    # Missing usage or an uncertain provider failure retains the full reservation.
    return prompt, output, True


async def invoke_model(model, messages, *, model_id="", max_tokens=4096):
    scope = _active.get()
    if scope is None:
        return await model.ainvoke(messages)
    if scope.denied:
        raise ModelLimit(scope.denied)
    budget = scope.reviewer.budget
    name = model_id or getattr(model, "model_name", "") or scope.reviewer.model_id
    rates = _prices(name)
    inp = 16 + sum(16 + len(str(m.content).encode("utf-8")) for m in messages)
    out = int(getattr(model, "max_tokens", None) or max_tokens)
    price_in, price_out = rates or (0.0, 0.0)
    cost = (inp * price_in + out * price_out) / 1_000_000
    if budget.expired:
        scope.denied = "运行时间预算已耗尽"
    elif budget.max_tokens and budget.tokens + budget.reserved_tokens + inp + out > budget.max_tokens:
        scope.denied = "模型 Token 预算不足"
    elif budget.max_cost_usd and not rates:
        scope.denied = "模型缺少有效计价，无法核对费用预算"
    elif budget.max_cost_usd and budget.cost_usd + budget.reserved_usd + cost > budget.max_cost_usd:
        scope.denied = "模型费用预算不足"
    if scope.denied:
        budget.denied_calls += 1
        scope.reviewer.record("model.budget", stage="action", target=scope.task_id,
                              decision="block", message=scope.denied,
                              details={"model": name, "requested_tokens": inp + out})
        raise ModelLimit(scope.denied)

    # No await between admission and reservation on this run's event loop.
    budget.reserved_tokens += inp + out
    budget.reserved_usd += cost
    response = None
    try:
        response = await model.ainvoke(messages)
        return response
    finally:
        budget.reserved_tokens -= inp + out
        budget.reserved_usd = max(0.0, budget.reserved_usd - cost) if budget.reserved_tokens else 0.0
        used_in, used_out, estimated = _usage(response, inp, out)
        budget.tokens += used_in + used_out
        budget.cost_usd += (used_in * price_in + used_out * price_out) / 1_000_000
        budget.estimated_calls += int(estimated)
        budget.unpriced_calls += int(rates is None)
