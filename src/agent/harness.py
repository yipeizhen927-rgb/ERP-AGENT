"""harness.py是ERP-AGENT的流程管理器“,负责
管理Agent执行到哪一步,应该按照什么标准评审
，以及如何记录执行结果和评审结果。"""
from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import yaml
from typing_extensions import NotRequired, TypedDict

from langchain.agents.middleware import AgentMiddleware, Runtime
from langchain.agents.middleware.types import AgentState

from .schema import Phase, ReviewResult, Plan, PlanStep
from .log_utils import agent_logger

#在原来的AgentState基础上增加phase，plan，review_result
HARNESS_CONFIG_PATH = Path(__file__).parent/"harness_config.yaml"
class HarnessPhaseState(AgentState):
    phase:NotRequired[str]
    plan:NotRequired[dict]
    review_result:NotRequired[dict]

_DEFAULT_CONFIG:dict[str,Any]={
        "review":{"max_iterations":3,"model":None},
        "task_types":{},
        "rubrics":{"default":"1. 完整回答用户问题，未遗漏关键信息\n2. 数据来自真实工具调用\n3. 输出格式规范"},
    }


def load_harness_config(config_path:Path | None=None) -> dict[str,Any]:
    path = config_path or HARNESS_CONFIG_PATH
    if not path.exists():
        agent_logger.warning(f"Harness config not found at {path},using defaults")
        return _DEFAULT_CONFIG
    try:
        with open(path,"r",encoding="utf-8")as f:
            config = yaml.safe_load(f) or {}
            return config if isinstance(config,dict) else _DEFAULT_CONFIG
    except Exception as e:
        agent_logger.error(f"Failed to load harness config:{e},using defaults")
        return _DEFAULT_CONFIG

#程序进行分类之前，需要确保两个前提都成立：规则存在，用户输入存在
def detect_task_type(messages:list[Any],config:dict[str,Any]) -> str:
    task_types = config.get("task_types",{})
    if not task_types:
        return "default"
    user_text=""
    for msg in reversed(messages or []):                 
        if getattr(msg,"type","") == "human":
            user_text =str(getattr(msg,"content","") or "")
            break

    if not user_text:
        return "default"
    #这是一套简单的关键词匹配分类器，我认为很鸡肋，后续需要用llm兜底
    best_type,best_score="default",0
    for task_type,spec in task_types.items():
        keywords = spec.get("keywords",[]) if  isinstance(spec,dict) else []
        score = sum(1 for kw in keywords if kw in user_text)
        if score > best_score:
            best_type,best_score = task_type,score
    return best_type

  #根据任务选择评审标准
def build_rubric(task_type:str,config:dict[str,Any]) ->str:
    rubrics = config.get("rubrics",{})
    rubric = rubrics.get(task_type) or rubrics.get("default","")
    return rubric.strip()



#将todo
def _build_plan_from_todos(todos: list|None) -> dict | None:
    if not todos:
        return None

    steps:list[PlanStep] = []
    current_step: str | None = None


   #enumerate可以同时拿到列表元素和它的序号
    for i,t in enumerate(todos):
        if not isinstance(t,dict):
            continue

        content=t.get("content","")
        status = t.get("status","pending")
        step_id = f"step-{i}"

        #从普通任务清单，转换成Harness能够管理的结构化任务步骤
        steps.append(PlanStep(
            id = step_id,
            content=content,
            status=status
        ))

    #记录当前执行的唯一一个任务是什么，让users看到
        if status == "in_progress" and current_step is None:
            current_step = step_id
    return Plan(steps=steps,current_step=current_step).model_dump()



#给Agent安装了一个“任务管理模块‘，负责管理任务阶段、读取配置、并为后续的生命周期管理做准备
class HarnessPhaseMiddleware(AgentMiddleware):
    state_schema = HarnessPhaseState

    def __init__(self,config_path:Path | None=None):
        self._config = load_harness_config(config_path)
        self.tools = []


    @property
    def name(self) -> str:
        return "HarnessPhaseMiddleware"


   
   
   #Agent开始执行任务之前，设置任务阶段为planning，并确保Agent有一套评审标准（Rubric）
    def before_agent(self,state:Any,runtime:Runtime) ->dict[str,Any] | None:
        updates:dict[str,Any] = {"phase":Phase.planning.value}

        if state.get("rubric"):
            agent_logger.debug("Rubric already,skip auto-injection")
            return updates

        task_type = detect_task_type(state.get("messages",[]),self._config)
        rubric = build_rubric(task_type,self._config)
        if rubric:
            updates["rubric"] = rubric
            agent_logger.info(f"Harness rubric injected(task_type={task_type})")

        return updates

#Deepseek每次返回消息后，Harness就检查两件事：1.模型是不是准备调用工具2.当前有没有任务计划,然后把需要更新的信息交给LangChain。
    def after_model(self,state:Any,runtime:Runtime) -> dict[str,Any] | None:
        updates:dict[str,Any] = {}

        messages = state.get("messages",[])
        #尝试读取最后一条消息的tool_calls属性，如果没有，就返回None
        if messages and getattr(messages[-1],"tool_calls",None):
            updates["phase"] = Phase.executing.value
        todos=state.get("todos")
        if todos:
            plan = _build_plan_from_todos(todos)
            if plan:
                updates["plan"]=plan

        return updates or None




#读取Rubric的评审结果
#更新最终任务计划
#根据评审状态更新phase

    def after_agent(self, state: Any, runtime: Runtime) -> dict[str, Any] | None:
        updates: dict[str, Any] = {}

        status = state.get("_rubric_status")
        if status:
            evaluations = state.get("_rubric_evaluations") or []
            last = evaluations[-1] if evaluations else {}

            review_result = ReviewResult(
                verdict=status,
                explanation=last.get("explanation", ""),
                criteria=[dict(c) for c in last.get("criteria", [])],
                iteration=last.get("iteration", 0),
            )

            updates["review_result"] = review_result.model_dump()

        todos = state.get("todos")
        if todos:
            plan = _build_plan_from_todos(todos)
            if plan:
                updates["plan"] = plan

        if status == "needs_revision":
            updates["phase"] = Phase.reviewing.value
        else:
            updates["phase"] = Phase.result.value

        return updates

"""before_agent()	Agent 开始前	   准备 Rubric,设置 planning
   after_model()	每次模型返回后	    检查工具调用，同步 plan
   after_agent()	Agent 执行结束阶段	整理评审结果，同步 plan,更新 phase """

    
         





 
    
        
      


        


  


            

    


    
    


        





