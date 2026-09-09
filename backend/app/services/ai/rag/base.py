"""RAG 检索抽象 — 可插拔骨架，本次仅提供 NoOp 无副作用实现。

真实向量库接入留待后续迭代，本次仅定义契约，避免业务层与具体检索实现耦合。
"""

from abc import ABC, abstractmethod
from typing import List


class RetrievalService(ABC):
    """检索服务抽象基类。"""

    @abstractmethod
    def retrieve(self, query: str, **opts) -> List[str]:
        """根据查询召回相关上下文片段（纯文本列表）。"""
        raise NotImplementedError

    @abstractmethod
    def augment(self, prompt: str, contexts: List[str]) -> str:
        """将召回上下文拼装进原始 prompt，返回增强后的 prompt。"""
        raise NotImplementedError


class NoOpRetrieval(RetrievalService):
    """无检索实现：retrieve 返回空列表，augment 原样返回，保证零副作用。"""

    def retrieve(self, query: str, **opts) -> List[str]:
        """NoOp 实现：不召回任何上下文（契约语义见抽象基类）。"""
        return []

    def augment(self, prompt: str, contexts: List[str]) -> str:
        """NoOp 实现：原样返回 prompt（契约语义见抽象基类）。"""
        return prompt
