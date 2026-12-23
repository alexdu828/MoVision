"""阶段三 Artifact 最小闭环的数据契约。

这些 dataclass 只描述跨层共享的数据结构，不依赖数据库或 HTTP：
- ``AnalysisResult``：初步分析/追问的单一内容源，所有格式从它派生；
- ``ArtifactSpec``：渲染请求（格式、标题、来源引用、展示文件名）；
- ``ArtifactRef``：返回给前端的文件元数据（不含真实存储路径）。
"""

from dataclasses import dataclass, field
from datetime import datetime
from typing import Any


class ArtifactError(Exception):
    """Artifact 基础异常。"""


class ArtifactNotFoundError(ArtifactError):
    """Artifact 不存在或不属于当前用户。"""


class ArtifactExpiredError(ArtifactError):
    """Artifact 已过期。"""


class ArtifactPathError(ArtifactError):
    """Artifact 存储路径越界或非法。"""


class ArtifactLimitError(ArtifactError):
    """Artifact 数量或大小超过限制。"""


class ArtifactSizeError(ArtifactLimitError):
    """单个 Artifact 文件大小超过限制。"""


@dataclass
class AnalysisResult:
    """单次分析的统一结果，Markdown/HTML 等格式均由此渲染。"""

    analysis_id: str
    markdown_report: str
    structured_data: dict[str, Any] = field(default_factory=dict)
    truncated: bool = False
    finish_reason: str = ""
    warnings: list[str] = field(default_factory=list)
    summary: str = ""
    scope: str = ""
    title: str = "深度根因分析报告"
    created_at: datetime = field(default_factory=datetime.now)


@dataclass(frozen=True)
class ArtifactSpec:
    """渲染一个 Artifact 的规格。

    阶段四支持 ``document``（md/html/pdf/docx）与 ``spreadsheet``（xlsx）；
    ``source_ref`` 指定内容来源，``dataset_ref`` 指定结构化数据来源
    （如 ``selected_problems``）。
    """

    kind: str = "document"
    format: str = "md"
    title: str = ""
    source_ref: str = "summary_report"
    filename: str = ""
    warnings: tuple[str, ...] = ()
    dataset_ref: str = ""


@dataclass
class ArtifactRef:
    """前端可见的 Artifact 元数据；真实存储路径永不返回。"""

    id: str
    kind: str
    format: str
    filename: str
    mime: str
    size_bytes: int
    status: str
    preview: dict[str, Any]
    download_url: str
    created_at: str
    expires_at: str
    warnings: list[str] = field(default_factory=list)
    analysis_id: str = ""
    conversation_id: str = ""
    title: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "kind": self.kind,
            "format": self.format,
            "filename": self.filename,
            "mime": self.mime,
            "size_bytes": self.size_bytes,
            "status": self.status,
            "preview": self.preview,
            "download_url": self.download_url,
            "created_at": self.created_at,
            "expires_at": self.expires_at,
            "warnings": list(self.warnings),
            "analysis_id": self.analysis_id,
            "conversation_id": self.conversation_id,
            "title": self.title,
        }
