"""AI 能力抽象包：供应商协议 + RAG 检索骨架。

将具体 LLM 调用与检索实现从业务类（AIAnalyzer）解耦，
后续接入新供应商 / 向量库时仅新增实现，不改调用方。
"""

from app.services.ai.provider import AIProvider, OpenAICompatibleProvider
from app.services.ai.rag import RetrievalService, NoOpRetrieval

__all__ = [
    "AIProvider",
    "OpenAICompatibleProvider",
    "RetrievalService",
    "NoOpRetrieval",
]
