"""AI 供应商抽象 — 与具体 LLM 实现解耦。

仅承载 OpenAI 兼容 Chat Completions 协议的 HTTP 调用，不含业务逻辑。
"""

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any

import httpx


@dataclass
class ChatResult:
    """一次对话补全的统一结果，供需要判断截断的调用方使用。"""

    content: str
    finish_reason: str = ""
    usage: dict = field(default_factory=dict)


def message_has_output(message: dict) -> bool:
    """模型回复是否包含任何生成内容（最终答案或思维链）。

    混合思考模型（Qwen3/Qwen4、DeepSeek-R1 等）在 token 预算被推理链耗尽时
    ``content`` 为空但 ``reasoning_content`` 非空——模型明显存活且在生成，
    连通性探针不应据此误判为「未返回有效内容」。
    """
    return bool(
        (message.get("content") or "").strip()
        or (message.get("reasoning_content") or "").strip()
    )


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
        # base 端点（去掉 /chat/completions 后缀）：list_models 等同 base 端点复用
        self.base_url = self.api_url[: -len("/chat/completions")]
        self.api_key = api_key
        self.model = model
        self.timeout = timeout
        self.last_usage: dict = {}
        self.last_finish_reason: str = ""

    async def chat_completion_message(self, messages: list[dict], **opts: Any) -> dict:
        """发起对话补全，返回 ``choices[0].message`` 原始字典。

        相比 :meth:`chat_completion`，调用方可额外读到 ``reasoning_content`` /
        ``finish_reason`` 等字段，用于区分「空回答」与「思考中」（连通性探针）。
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
        if opts.get("tools") is not None:
            payload["tools"] = opts["tools"]
        if opts.get("tool_choice") is not None:
            payload["tool_choice"] = opts["tool_choice"]

        async with httpx.AsyncClient(timeout=self.timeout) as client:
            resp = await client.post(self.api_url, json=payload, headers=headers)
            if resp.status_code >= 400:
                # 异常信息带上服务端错误体（OpenAI 风格 {"error": {...}}）：
                # 裸 raise_for_status 只有状态码，用户看不到「模型未加载」等关键提示
                raise httpx.HTTPStatusError(
                    self._error_message(resp), request=resp.request, response=resp
                )
            data = resp.json()

        usage = data.get("usage") if isinstance(data, dict) else None
        self.last_usage = usage if isinstance(usage, dict) else {}
        choices = data.get("choices") if isinstance(data, dict) else None
        choice = choices[0] if isinstance(choices, list) and choices and isinstance(choices[0], dict) else {}
        finish_reason = choice.get("finish_reason")
        self.last_finish_reason = str(finish_reason or "")
        message = choice.get("message")
        return message if isinstance(message, dict) else {}

    async def list_models(self) -> list[str]:
        """拉取网关可用模型 id 列表（OpenAI 兼容 ``GET {base}/models``，不计费）。

        网关未实现该端点（404/405）或返回非 OpenAI 兼容结构时抛异常/返回空列表，
        由调用方降级为「手动输入模型名称」。
        """
        headers = {"Authorization": f"Bearer {self.api_key}"}
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            resp = await client.get(self.base_url + "/models", headers=headers)
            if resp.status_code >= 400:
                raise httpx.HTTPStatusError(
                    self._error_message(resp), request=resp.request, response=resp
                )
            data = resp.json()
        items = data.get("data", []) if isinstance(data, dict) else []
        ids = [m.get("id") for m in items if isinstance(m, dict) and m.get("id")]
        return sorted(set(ids))  # 去重排序，下拉直接渲染

    @staticmethod
    def _error_message(resp: httpx.Response) -> str:
        """从 HTTP 错误响应中提取最有信息量的描述（优先服务端 error 体）。"""
        detail = ""
        try:
            err = resp.json().get("error")
            if isinstance(err, dict):
                detail = err.get("message") or err.get("code") or ""
            elif err:
                detail = str(err)
            else:
                detail = resp.text[:200]
        except Exception:
            detail = ""
        base = f"HTTP {resp.status_code}"
        detail = str(detail).strip()
        return f"{base}: {detail[:300]}" if detail else base

    async def chat_completion_result(self, messages: list[dict], **opts: Any) -> ChatResult:
        """返回统一结果对象（content / finish_reason / usage）。"""
        message = await self.chat_completion_message(messages, **opts)
        return ChatResult(
            content=message.get("content") or "",
            finish_reason=self.last_finish_reason,
            usage=dict(self.last_usage or {}),
        )

    async def chat_completion(self, messages: list[dict], **opts: Any) -> str:
        """发起对话补全请求，返回 ``choices[0].message.content`` 纯文本。

        ``content`` 为 ``null``/缺失时返回空串（保证 ``-> str`` 契约）。
        失败（网络 / 非 2xx / 响应结构异常）时直接抛出异常，
        交由上层 AIAnalyzer 执行降级逻辑，自身不做兜底。
        """
        message = await self.chat_completion_message(messages, **opts)
        return message.get("content") or ""


async def chat_completion_with_meta(
    provider: Any, messages: list[dict], **opts: Any,
) -> tuple[str, str]:
    """兼容旧 Provider 的补全辅助：返回 ``(content, finish_reason)``。

    新 Provider 提供 ``chat_completion_result`` 时优先使用；测试或旧实现只实现
    ``chat_completion`` 时退回读取其 ``last_finish_reason``，保持兼容。
    """
    result_method = getattr(provider, "chat_completion_result", None)
    if callable(result_method):
        result = await result_method(messages, **opts)
        return (getattr(result, "content", "") or "", getattr(result, "finish_reason", "") or "")
    text = await provider.chat_completion(messages, **opts)
    return (text or "", getattr(provider, "last_finish_reason", "") or "")
