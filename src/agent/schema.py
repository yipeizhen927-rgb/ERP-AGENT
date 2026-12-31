"""此项目用于统一整个项目的数据结构和数据格式"""
from typing import Optional, List, Literal
from pydantic import BaseModel, Field
from datetime import datetime
from enum import Enum


class UserPreferences(BaseModel):
    """用户偏好模型：
    主要规定用户偏好包含哪些字段，例如输出模式、图表类型、货币单位、语言以及最近查询记录等"""
    
    preferred_output: str = Field(default="markdown", description="首选输出格式: markdown/table/json")
    preferred_chart_type: str = Field(default="bar", description="首选图表类型: bar/line/pie/scatter等")
    preferred_currency: str = Field(default="CNY", description="首选货币单位")
    preferred_language: str = Field(default="zh", description="首选语言: zh/en")
    recent_suppliers: List[str] = Field(default_factory=list, description="最近查询的供应商")
    recent_queries: List[str] = Field(default_factory=list, description="最近的查询记录")


class ProcurementContext(BaseModel):
    """用于封装用户身份和偏好，提供给Agent使用"""
    user_id: str = Field(default="default_user", description="用户ID")
    username: str = Field(default="用户", description="用户名")
    preferences: dict = Field(default_factory=dict, description="用户偏好字典")
    session_start: str = Field(default_factory=lambda: datetime.now().isoformat())


class ChatRequest(BaseModel):
    """聊天请求模型，用于规定聊天接口接收的数据格式
    统一前后端的数据交互格式"""
    message: str = Field(..., description="用户消息内容")
    thread_id: str = Field(default=None, description="会话线程ID，为空则创建新会话")
    user_id: str = Field(default="default_user", description="用户ID")
    username: str = Field(default="用户", description="用户名")


class ResumeRequest(BaseModel):
    """中断恢复请求模型，
    主要用于Agent暂停之后恢复执行，例如之前学过的HITL机制"""
    resume: dict = Field(..., description="恢复数据，格式取决于中断类型")


class SSEEvent(BaseModel):
    """SSE 事件模型：
    SSE是一种服务器向前端持续推送数据的技术，
    例如chatgpt的回答不是全部生成才显示，而是不断输出文字，就可以通过类似的流式传输机制实现"""
    event: str = Field(..., description="事件类型: token/tool_start/tool_args/tool_result/tool_end/interrupt/done")
    data: dict = Field(default_factory=dict, description="事件数据")


class ConversationRecord(BaseModel):
    """会话记录
    类似于chatgpt左侧的历史会话列表，记录每个会话的基本信息，包括会话ID、用户ID、标题以及创建和更新时间"""
    thread_id: str
    user_id: str
    title: str = "新对话"
    created_at: str = Field(default_factory=lambda: datetime.now().isoformat())
    updated_at: str = Field(default_factory=lambda: datetime.now().isoformat())


class DisplayMessage(BaseModel):
    """前端展示消息：用于规定前端展示的消息格式"""
    role: str = Field(..., description="角色: user/assistant/tool")
    content: str = Field(default="", description="消息内容")
    tool_calls: Optional[List[dict]] = Field(default=None, description="工具调用信息")
    source: Optional[str] = Field(default=None, description="来源: main/analyst/order")
    timestamp: str = Field(default_factory=lambda: datetime.now().isoformat())






"""剩下的四个类都是服务于之前学过的Harness架构"""

class Phase(str, Enum):
    """规定Agent当前阶段"""
    thinking = "thinking"      # 思考中（初始态）
    planning = "planning"      # Planning：生成任务规划
    executing = "executing"    # Executing：调用工具/子Agent执行
    reviewing = "reviewing"    # Review：评审器校验结果
    result = "result"          # Result：结构化输出最终结果


class PlanStep(BaseModel):
    """规定每个任务步骤包含什么数据"""
    id: str = Field(..., description="步骤唯一标识")
    content: str = Field(..., description="步骤描述")
    status: Literal["pending", "in_progress", "completed"] = Field(
        default="pending", description="步骤状态"
    )
    result: Optional[str] = Field(default=None, description="步骤执行结果摘要")


class Plan(BaseModel):
    """完整任务计划，负责将多个planstep组合起来，并记录当前执行到哪一步"""
    steps: List[PlanStep] = Field(default_factory=list, description="规划步骤列表")
    created_at: str = Field(default_factory=lambda: datetime.now().isoformat())
    current_step: Optional[str] = Field(default=None, description="当前执行中的步骤 id")


class ReviewResult(BaseModel):
    """评审结果模型，用于记录评审器对执行结果的判定"""
    verdict: Literal[
        "satisfied", "needs_revision", "failed",
        "max_iterations_reached", "grader_error",
    ] = Field(..., description="评审判定")
    explanation: str = Field(default="", description="评审结论说明")
    criteria: List[dict] = Field(default_factory=list, description="逐条评审标准判定")
    iteration: int = Field(default=0, description="评审迭代次数")
