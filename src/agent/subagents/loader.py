import yaml  
from pathlib import Path  
from deepagents import SubAgent  
from langchain_core.tools import BaseTool  
from ..log_utils import agent_logger  


CONFIGS_DIR = Path(__file__).parent / "configs"


REQUIRED_FIELDS = ["name", "description", "system_prompt", "tools"]


def _validate_subagent_config(config: dict) -> bool:


    return all(field in config and config[field] for field in REQUIRED_FIELDS)


def _get_output_format(config: dict) -> dict | None:

    output_format = config.get("output_format")
    if isinstance(output_format, dict):
        return output_format
    protocol = config.get("context_protocol")
    if isinstance(protocol, dict):
        nested = protocol.get("output_format")
        if isinstance(nested, dict):
            return nested
    return None


def _validate_output_format(config: dict) -> bool:

    output_format = _get_output_format(config)
    if output_format is None:
        return True  
    sections = output_format.get("sections")
    if sections is not None and (
        not isinstance(sections, list)
        or not all(isinstance(s, str) for s in sections)
    ):
        agent_logger.error(
            f"Invalid output_format.sections in {config.get('name')}: must be a list of strings"
        )
        return False
    return True


def build_output_contract_prompt(config: dict) -> str:

    output_format = _get_output_format(config)
    if output_format is None:
        return ""

    fmt_type = output_format.get("type", "structured_report")
    sections = output_format.get("sections", [])
    fmt = output_format.get("format", "markdown")

    if not sections:
        return ""

    lines = [
        "\n\n## 输出契约（必须严格遵守）",
        f"你的最终返回结果必须符合以下结构化契约（类型：{fmt_type}，格式：{fmt}）：",
    ]
    for i, section in enumerate(sections, 1):
        lines.append(f"{i}. **{section}**")

    lines.append(
        "主Agent 将依据此契约对你的输出进行校验；缺失任一 section 将被视为不合格并触发返工。"
    )
    return "\n".join(lines)


def _parse_interrupt_on(config: dict) -> dict | None:


    raw = config.get("interrupt_on")


    if not raw:
        return None


    parsed = {}


    for tool_name, tool_config in raw.items():

        if isinstance(tool_config, dict):

            parsed[tool_name] = {

                "allowed_decisions": tool_config.get("allowed_decisions", ["approve", "reject"]),
            }

            if "description" in tool_config:
                parsed[tool_name]["description"] = tool_config["description"]

    return parsed


def load_subagent_configs() -> list[dict]:

    configs = []  


    for yaml_file in sorted(CONFIGS_DIR.glob("*.yaml")):
        try:

            with open(yaml_file, 'r', encoding='utf-8') as f:
                config = yaml.safe_load(f)  
        except Exception as e:

            agent_logger.error(f"Failed to load {yaml_file}: {e}")
            continue


        if config and _validate_subagent_config(config):

            configs.append(config)
            agent_logger.info(f"Loaded subagent config: {config['name']}")
        else:

            agent_logger.warning(f"Invalid config in {yaml_file}: missing required fields")


    return configs


def resolve_subagent_tools(configs: list[dict], all_tools: list[BaseTool]) -> list:

    subagents = []  


    for config in configs:

        tool_patterns = config.get("tools", [])


        matched_tools = []


        for pattern in tool_patterns:

            for tool in all_tools:


                if pattern in tool.name and tool not in matched_tools:
                    matched_tools.append(tool)


        interrupt_on = _parse_interrupt_on(config)


        output_contract = ""
        if _validate_output_format(config):
            output_contract = build_output_contract_prompt(config)


        subagent_spec = {
            "name": config["name"],
            "description": config["description"],
            "system_prompt": config["system_prompt"] + output_contract,
            "tools": matched_tools,
        }


        if interrupt_on:
            subagent_spec["interrupt_on"] = interrupt_on


        subagents.append(subagent_spec)

    return subagents


def get_delegation_context_prompt(configs: list[dict]) -> str:

    sections = []  


    for config in configs:

        protocol = config.get("context_protocol")


        if not protocol:
            continue


        input_ctx = protocol.get("input_context", [])


        lines = [f"\n### 委派给 {config['name']} 时的上下文传递要求"]


        for field_def in input_ctx:
            field = field_def.get("field", "")  
            desc = field_def.get("description", "")  
            required = field_def.get("required", False)  


            marker = "**[必填]**" if required else "[可选]"


            lines.append(f"- {marker} `{field}`: {desc}")


        sections.append("\n".join(lines))


    if sections:
        return "\n## 子Agent委派上下文协议\n" + "\n".join(sections)
    else:

        return ""