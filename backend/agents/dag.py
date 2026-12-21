"""Resolve step numbers once, before plan completion can move or drop steps."""
from __future__ import annotations

from graphlib import CycleError, TopologicalSorter


class PlanError(ValueError):
    """A plan error suitable for reporting before dispatch."""


def normalize(batch: list[dict], previous=()) -> list[dict]:
    """Numeric references are local to a plan (including a replan). Strings are IDs."""
    ids = {t["id"] for t in previous}
    counters = {}
    for t in previous:
        counters[t["agent"]] = counters.get(t["agent"], 0) + 1
    steps = {}
    tasks = []
    for i, source in enumerate(batch, 1):
        if not isinstance(source, dict) or not isinstance(source.get("agent"), str) or not source["agent"]:
            raise PlanError(f"步骤 {i} 缺少有效 agent")
        task = dict(source)
        agent = task["agent"]
        if not isinstance(task.get("prompt", ""), str):
            raise PlanError(f"步骤 {i} 的 prompt 必须为文本")
        counters[agent] = counters.get(agent, 0) + 1
        tid = task.get("id")
        if not tid:
            suffix = task.get("slide_index") or counters[agent]
            tid = f"{agent}:{suffix}"
            while tid in ids:
                counters[agent] += 1
                tid = f"{agent}:{counters[agent]}"
        if not isinstance(tid, str) or not tid.strip():
            raise PlanError(f"步骤 {i} 的任务 ID 无效")
        if tid in ids:
            raise PlanError(f"重复任务 ID {tid}")
        ids.add(tid)
        task["id"] = tid
        number = task.pop("step", i)
        if type(number) is not int or number < 1 or number in steps:
            raise PlanError(f"步骤编号无效或重复 {number}")
        steps[number] = tid
        tasks.append(task)

    for task in tasks:
        refs = task.get("depends_on", [])
        if not isinstance(refs, list):
            raise PlanError(f"{task['id']} 的 depends_on 必须为列表")
        deps = []
        for ref in refs:
            if type(ref) is int and ref in steps:
                ref = steps[ref]
            if not isinstance(ref, str) or not ref:
                raise PlanError(f"{task['id']} 引用了未知步骤 {ref}")
            if ref not in deps:
                deps.append(ref)
        task["depends_on"] = deps
    return tasks


def resolve(tasks, agent_deps, previous=()):
    """An explicit edge to an agent selects that branch. Otherwise fan in by type."""
    combined = [*previous, *tasks]
    by_id = {t["id"]: t for t in combined}
    for task in tasks:
        deps = list(task["depends_on"])
        selected = {by_id[d]["agent"] for d in deps if d in by_id}
        for agent in agent_deps(task["agent"]):
            if agent in selected:
                continue
            # Prefer replacements from the current repair batch over failed originals.
            candidates = [t for t in tasks if t["agent"] == agent]
            if not candidates:
                candidates = [t for t in previous if t["agent"] == agent]
            for candidate in candidates:
                if task.get("deck_id") and candidate.get("deck_id") not in (None, task["deck_id"]):
                    continue
                if candidate["id"] not in deps:
                    deps.append(candidate["id"])
        task["depends_on"] = deps
    validate(combined)
    return combined


def validate(tasks):
    edges = {t["id"]: t.get("depends_on", []) for t in tasks}
    for tid, deps in edges.items():
        for dep in deps:
            if dep == tid:
                raise PlanError(f"任务 {tid} 不能依赖自身")
            if dep not in edges:
                raise PlanError(f"{tid} 引用了未知任务 {dep}")
    try:
        return list(TopologicalSorter(edges).static_order())
    except CycleError as exc:
        raise PlanError("任务依赖成环 " + " → ".join(exc.args[1])) from exc


def display_steps(tasks):
    positions = {t["id"]: i for i, t in enumerate(tasks, 1)}
    return [
        {"step": positions[t["id"]], "id": t["id"], "agent": t["agent"],
         "prompt": t.get("prompt", ""), "reason": t.get("reason", ""),
         "depends_on": [positions[d] for d in t.get("depends_on", [])]}
        for t in tasks
    ]


def ancestors(task, tasks):
    """Return transitive input IDs in plan order, independent of completion order."""
    by_id = {t["id"]: t for t in tasks}
    todo = list(task.get("depends_on", []))
    seen = set()
    while todo:
        tid = todo.pop()
        if tid not in seen:
            seen.add(tid)
            todo.extend(by_id[tid].get("depends_on", []))
    return [tid for tid in by_id if tid in seen]


TERMINAL = {"succeeded", "empty", "failed", "blocked", "rejected", "cancelled"}


class ReadyQueue:
    """Release children only when every input has succeeded. Rebuild on append/resume."""

    def __init__(self, tasks, status, depths, base=0):
        self.status = status
        self.depths = depths
        self.base = base
        self.ready = {}
        self.children = {}
        self.remaining = {}
        self.by_id = {}
        self.extend(tasks)

    def extend(self, batch):
        for task in batch:
            tid = task["id"]
            self.by_id[tid] = task
            self.status.setdefault(tid, "waiting")
            self.children[tid] = []
        for task in batch:
            tid = task["id"]
            if self.status[tid] != "waiting":
                continue
            pending = [d for d in task["depends_on"] if self.status[d] not in TERMINAL]
            self.remaining[tid] = len(pending)
            for dep in pending:
                self.children[dep].append(tid)
            if not pending:
                self.release(tid)

    def release(self, tid):
        deps = self.by_id[tid]["depends_on"]
        self.depths[tid] = max([self.base, *(self.depths.get(d, 0) for d in deps)]) + 1
        self.ready[tid] = self.by_id[tid]

    def failed_inputs(self, task, can_supplement=False):
        def usable(dep):
            if self.status[dep] == "succeeded":
                return True
            pair = self.by_id[dep]["agent"], task["agent"]
            return (can_supplement and self.status[dep] == "empty"
                    and pair in {("research", "analyst"), ("analyst", "chart")})

        return [d for d in task["depends_on"] if not usable(d)]

    def finish(self, tid, status):
        self.status[tid] = status
        self.ready.pop(tid, None)
        for child in self.children[tid]:
            self.remaining[child] -= 1
            if self.remaining[child] == 0:
                self.release(child)
