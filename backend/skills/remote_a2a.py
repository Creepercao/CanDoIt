"""Optional remote peer discovered by the same registry as local workers."""
import os

import httpx

from backend.interop.client import PeerError, RemoteAgent
from backend.safety.redact import redact
from backend.skills.base import Skill


def build_skill():
    url = os.getenv("A2A_REMOTE_URL")
    if not url:
        return None
    peer = RemoteAgent(url, os.getenv("A2A_REMOTE_TOKEN", ""))

    async def worker(state):
        task = state.get("_current_task") or {}
        prompt = task.get("prompt")
        # Never serialize state, history, tool results, or local approval data.
        if not isinstance(prompt, str) or not prompt.strip() or len(prompt) > 1000:
            result = {"error": "远程任务需要 1 至 1000 字的独立问题"}
        elif redact(prompt) != prompt or peer.token in prompt:
            result = {"error": "问题可能包含凭据，已阻止外发"}
        else:
            try:
                response = await peer.ask(prompt)
                result = {"text": redact(response.replace(peer.token, "«redacted»"))}
            except (TimeoutError, httpx.TimeoutException):
                result = {"error": "远程智能体响应超时"}
            except (PeerError, httpx.HTTPError, httpx.InvalidURL):
                result = {"error": "远程智能体调用失败"}
        return {"skill_outputs": {"remote_a2a": [result]}}

    return Skill(
        name="remote_a2a", display_name="远程 A2A 助手", worker=worker,
        result_key="skill_outputs",
        description="向已配置的外部智能体发送独立文本问题。",
        prompt_contribution="- remote_a2a: 仅在用户明确要求询问远程助手时使用。只传必要问题，不含凭据、订单或个人信息。",
    )


SKILL = build_skill()
