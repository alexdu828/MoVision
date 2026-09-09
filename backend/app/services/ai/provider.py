"""AI 供应商抽象 — 与具体 LLM 实现解耦。

仅承载 OpenAI 兼容 Chat Completions 协议的 HTTP 调用，不含业务逻辑。
"""

from abc import ABC, abstractmethod
from typing import Any

import httpx


class AIProvider(ABC):
    """AI 供应商抽象基类。

    契约：``chat_completion(messages, **opts) -> str``
    - ``messages``：OpenAI chat 格式 ``[{"role": "system"|"user"|"assistant", "content": str}]``
    - ``**opts``：可选 ``temperature`` / ``max_tokens`` / ``response_format`` 等透传到请求体
    - 返回：模型回复的纯文本 ``str``（剥离了 choices[0].message.content 外层结构）
    - 异常：HTTP / 解析失败时应向上抛出，由调用方（AIAnalyzer）统一降级
    """

    @abstractmethod
    async def chat_completion(self, messages: list[dict], **opts: Any) -> str:
        """发起一次对话补全，返回模型纯文本回复。"""
        raise NotImplementedError


class OpenAICompatibleProvider(AIProvider):
    """OpenAI 兼容 API 供应商（OpenAI / DeepSeek / Qwen / 本地模型等）。

    持有 ``api_url`` / ``api_key`` / ``model`` / ``timeout``，内联 httpx 完成
    ``/chat/completions`` POST，返回 ``choices[0].message.content`` 纯文本。
    """

    def __init__(
        self,
        api_url: str,
        api_key: str,
        model: str,
        timeout: int = 60,
    ) -> None:
        # 统一补齐端点路径：裸 base url 或已带 /chat/completions 均可
        # （此前无条件追加会得到 .../chat/completions/chat/completions → 404 全链路降级）
        base = api_url.rstrip("/")
        self.api_url = base if base.endswith("/chat/completions") else base + "/chat/completions"
        self.api_key = api_key
        self.model = model
        self.timeout = timeout

    async def chat_completion(self, messages: list[dict], **opts: Any) -> str:
        """发起对话补全请求，返回 ``choices[0].message.content`` 纯文本。

        失败（网络 / 非 2xx / 响应结构异常）时直接抛出异常，
        交由上层 AIAnalyzer 执行降级逻辑，自身不做兜底。
        """
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {self.api_key}",
        }
        payload: dict = {
            "model": self.model,
            "messages": messages,
        }
        if opts.get("temperature") is not None:
            payload["temperature"] = opts["temperature"]
        if opts.get("max_tokens") is not None:
            payload["max_tokens"] = opts["max_tokens"]
        if opts.get("response_format") is not None:
            payload["response_format"] = opts["response_format"]

        async with httpx.AsyncClient(timeout=self.timeout) as client:
            resp = await client.post(self.api_url, json=payload, headers=headers)
            resp.raise_for_status()
            data = resp.json()

        return data["choices"][0]["message"]["content"]
