"""系统设置路由包：按核心配置/MCP/连接诊断拆分，对外保持单一 router。"""

from . import diagnostics, mcp
from .core import router

router.include_router(mcp.router)
router.include_router(diagnostics.router)
