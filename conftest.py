"""pytest 根配置：把项目根目录加入 sys.path。"""
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
os.environ.update(
    ENV_FILE=".env.test",
    APP_ENV="dev",
    AUTH_MODE="dev",
    JWT_SECRET="local-tests-only-never-use-this-key-in-production",
    ERP_SERVICE_TOKEN="",
    ERP_BASE_URL="http://127.0.0.1:1",
    MONGODB_URI="mongodb://127.0.0.1:1",
    MCP_AUTH_TOKEN="",
    REDIS_URL="",
)
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
