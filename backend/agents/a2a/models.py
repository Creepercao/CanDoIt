"""In-process agent contracts. Only plain worker results enter graph state."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal
from uuid import uuid4


@dataclass(frozen=True)
class AgentCard:
    name: str
    display_name: str
    description: str
    result_key: str
    depends_on: tuple[str, ...] = ()


@dataclass(frozen=True)
class Task:
    prompt: str
    data: dict = field(default_factory=dict)
    id: str = field(default_factory=lambda: "a2a:" + uuid4().hex)


@dataclass(frozen=True)
class Artifact:
    name: str
    data: dict


@dataclass(frozen=True)
class Message:
    run_id: str
    sender: str
    receiver: str
    parent_task_id: str
    task: Task
    kind: Literal["send", "ask", "delegate", "revision", "reply"]
    message_id: str = field(default_factory=lambda: uuid4().hex)
    reply_to: str = ""
    artifact: Artifact | None = None
