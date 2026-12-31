import os
from pathlib import Path
from dotenv import load_dotenv


env_file = Path(__file__).parent.parent.parent / ".env"
load_dotenv(env_file)

ERP_BASE_URL = os.getenv("ERP_BASE_URL","http://127.0.0.1:18081")
HTTP_TIMEOUT = int(os.getenv("HTTP_TIMEOUT","30"))
HTTP_MAX_CONNECTIONS = int(os.getenv("HTTP_MAX_CONNECTIONS","20"))


MCP_HOST = os.getenv("MCP_HOST", "127.0.0.1")
MCP_PORT = int(os.getenv("MCP_PORT", "9000"))

