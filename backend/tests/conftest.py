"""pytest 配置：将 backend/ 加入 sys.path 使 `import app` 可用。"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# config 对 JWT_SECRET fail-fast：测试进程不依赖未跟踪的 .env，先注入测试密钥
os.environ.setdefault("PATROL_JWT_SECRET", "test-only-secret-not-for-production")
