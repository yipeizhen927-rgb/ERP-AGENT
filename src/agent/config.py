
import os
from langchain_openai import ChatOpenAI
from .env_utils import get_env, get_env_int


# ============ LLM 配置 ============
"""使用拿个模型
模型API的请求地址
调用模型需要的密钥
控制生成结果的随机性
限制一次模型生成的最大TOKEN数量"""

LLM_MODEL = get_env("LLM_MODEL", "deepseek-flash")
LLM_BASE_URL = "https://api.deepseek.com"
LLM_API_KEY = get_env("DEEPSEEK_API_KEY", "")
LLM_TEMPERATURE = 0.1
LLM_MAX_TOKENS = 4096

#get_llm用于创建大模型客户端对象，它把之前定义的五个配置传给ChatOpenAI
def get_llm() -> ChatOpenAI:
    return ChatOpenAI(
        model=LLM_MODEL,
        base_url=LLM_BASE_URL,
        api_key=LLM_API_KEY,
        temperature=LLM_TEMPERATURE,
        max_tokens=LLM_MAX_TOKENS,
    )


# ============ MongoDB 配置 ============
#配置数据库连接地址与数据库名称
MONGODB_URI = get_env("MONGODB_URI", "mongodb://localhost:27017")
MONGODB_DB_NAME = get_env("MONGODB_DB_NAME", "erp_agent")


# ============ MCP Server 配置 ============
#配置MCP工具服务地址
MCP_SERVER_URL = get_env("MCP_SERVER_URL", "http://127.0.0.1:9000")
MCP_SSE_URL = f"{MCP_SERVER_URL}/sse"


# ============ Docker 沙箱配置 ============
#配置Docker镜像和容器内目录
SANDBOX_IMAGE = get_env("SANDBOX_IMAGE", "python:3.11-slim")
SANDBOX_WORK_DIR = "/workspace"
SANDBOX_SKILLS_DIR = "/skills"
SANDBOX_MEMORIES_DIR = "/memories"
"""/
├── workspace/.   存放需要执行的代码，数据和输出文件等
├── skills/       存放agent可以使用的技能文件
├── memories/     为Agent的记忆相关文件提供约定
├── tmp/
└── usr/"""



# ============ Store 命名空间 ============
#用于区分持久化技能和用户偏好等数据的存储位置
SKILLS_STORE_NAMESPACE = ("persisted-skills",)
PREFERENCES_STORE_NAMESPACE = ("user-preferences",)


# ============ Agent 运行限制 ============
"""配置模型调用次数上限，
配置工具调用次数上限，
配置对话摘要触发阈值"""
MAX_MODEL_CALLS = get_env_int("MAX_MODEL_CALLS", 50)
MAX_TOOL_CALLS = get_env_int("MAX_TOOL_CALLS", 30)
SUMMARIZATION_THRESHOLD = 0.85


# ============ HITL（Human in the loop） 人工审批配置 ============

INTERRUPT_ON_TOOLS = {
    "order_create": {"allowed_decisions": ["approve", "reject"]},
    "order_update": {"allowed_decisions": ["approve", "reject"]},
}
