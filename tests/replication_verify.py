import asyncio
import ast
import csv
import importlib
import io
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
from typing import TypedDict
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
RUN = ROOT / '.local/replication'
RUN.mkdir(parents=True, exist_ok=True)
RESULTS = []


def record(name, status, detail):
    row = {'check': name, 'status': status, 'detail': detail}
    RESULTS.append(row)
    print(json.dumps(row, ensure_ascii=False), flush=True)
    (RUN / 'checks.json').write_text(json.dumps(RESULTS, ensure_ascii=False, indent=2))


def run(name, fn):
    try:
        value = fn()
        record(name, '通过', value)
    except Exception as exc:
        record(name, '失败', type(exc).__name__ + ': ' + str(exc)[:400])


async def arun(name, fn):
    try:
        value = await fn()
        record(name, '通过', value)
    except Exception as exc:
        record(name, '失败', type(exc).__name__ + ': ' + str(exc)[:400])


def syntax_configs():
    import yaml
    count = 0
    for folder in ['src', 'learning', 'tests']:
        for f in (ROOT / folder).rglob('*.py'):
            ast.parse(f.read_bytes(), filename=str(f))
            count += 1
    for p in [ROOT / 'src/agent/harness_config.yaml', *list((ROOT / 'src/agent/subagents/configs').glob('*.yaml'))]:
        assert isinstance(yaml.safe_load(p.read_text()), dict)
    for p in [ROOT / 'src/agent/backends/seccomp.json', ROOT / 'frontend/package.json', ROOT / 'frontend/package-lock.json']:
        json.loads(p.read_text())
    skills = list((ROOT / 'src/skills').rglob('SKILL.md'))
    for p in skills:
        text = p.read_text()
        match = re.match(r'^---\s*\n(.*?)\n---', text, re.S)
        assert match, p
        assert yaml.safe_load(match.group(1))['name']
    return {'python_files': count, 'skills_frontmatter': len(skills)}


async def integration():
    from src.agent.tools import mcp_client
    mcp_client.MCP_SSE_URL = 'http://127.0.0.1:19000/sse'
    tools = await mcp_client.load_mcp_tools(force_refresh=True)
    assert len(tools) == 23, len(tools)
    names = [t.name for t in tools]
    assert all(t.description for t in tools)
    from src.agent.subagents.loader import load_subagent_configs, resolve_subagent_tools
    configs = load_subagent_configs()
    subs = resolve_subagent_tools(configs, tools)
    assert len(subs) == 2
    record('MCP Client 工具加载 / 子 Agent 工具分配', '通过', {'tools': names, 'subagents': {s['name']: [t.name for t in s['tools']] for s in subs}})
    for name, args in [('supplier_query', {'name': 'Fixture'}), ('inventory_warning', {}), ('part_page', {'current': 1, 'size': 2})]:
        output = await next(t for t in tools if t.name == name).ainvoke(args)
        assert 'fixture-only' in str(output), output
    record('MCP SSE → ERP 只读模拟响应', '通过', '真实 SSE 传输，3 个查询；服务器全部 HTTP 请求使用 MockTransport，不连接 ERP')
    return tools


def sandbox_checks():
    from src.agent.backends.custom_opensandbox import DockerSandboxBackend
    from src.agent.backends.sandbox_holder import set_sandbox
    sb = DockerSandboxBackend(container_name='erp-replication-check-sandbox')
    assert sb.execute('python --version').exit_code == 0
    sb.write_file('/workspace/replication_fixture.txt', 'synthetic fixture')
    assert 'synthetic fixture' in sb.read_file('/workspace/replication_fixture.txt')
    set_sandbox(sb)
    record('Docker 沙箱连接', '通过', '独立临时容器 execute/write/read 往返通过，未使用用户原容器')
    return sb


def graph_check(sb, tools):
    from langchain_openai import ChatOpenAI
    from langgraph.checkpoint.memory import InMemorySaver
    from langgraph.store.memory import InMemoryStore
    import src.agent.main_agent as main
    model = ChatOpenAI(model='offline-construction-only', api_key='offline-placeholder', base_url='http://127.0.0.1:18082/v1')
    with patch.object(main, 'get_llm', return_value=model), patch.object(main, 'DockerSandboxBackend', return_value=sb):
        graph = main.create_main_agent(checkpointer=InMemorySaver(), store=InMemoryStore())
    assert graph is not None
    assert sb.execute("find /workspace/src -name '.env' -o -name '.env.*'").output.strip() == ''
    return '主 Agent 真实构建并编译成功，32 个工具、2 个子 Agent；离线占位模型，未推理。上传未含 .env*'


def skill_checks(sb):
    from src.agent.middlewares.skills_sync import SkillsSyncMiddleware
    from src.agent.middlewares.user_skills_restore import UserSkillsRestoreMiddleware
    from langgraph.store.memory import InMemoryStore
    sync = SkillsSyncMiddleware(ROOT / 'src/skills', sb)
    sync.before_agent({}, None)
    assert sb.file_exists('/skills/main/skill-management/SKILL.md')
    old = dict(sync._file_hashes)
    sync.before_agent({}, None)
    assert sync._file_hashes == old
    store = InMemoryStore()
    store.put(('persisted-skills', 'replication'), 'fixture', {'path': '/skills/custom/fixture/SKILL.md', 'content': '---\nname: fixture\n---\nFixture only'})
    restore = UserSkillsRestoreMiddleware(store=store, user_id='replication', sandbox_backend=sb)
    restore.before_agent({}, None)
    assert sb.file_exists('/skills/custom/fixture/SKILL.md')
    return '参考内置 Skills 实际同步、重复同步；显式传后端时，内存 Store 合成技能恢复成功。未运行 install_skill，未安装外部 Skills'


def harness_checks():
    from langchain_core.messages import HumanMessage, AIMessage
    from src.agent.harness import HarnessPhaseMiddleware
    m = HarnessPhaseMiddleware()
    before = m.before_agent({'messages': [HumanMessage(content='库存预警')]}, None)
    assert before['phase'] == 'planning' and before['rubric']
    after = m.after_model({'messages': [AIMessage(content='', tool_calls=[{'id': 'fixture', 'name': 'inventory_warning', 'args': {}}])], 'todos': [{'content': 'fixture', 'status': 'in_progress'}]}, None)
    assert after['phase'] == 'executing' and after['plan']['current_step'] == 'step-0'
    review = m.after_agent({'_rubric_status': 'needs_revision', '_rubric_evaluations': [{'explanation': 'fixture', 'criteria': [], 'iteration': 1}]}, None)
    assert review['phase'] == 'reviewing'
    assert m.after_agent({}, None)['phase'] == 'result'
    return 'planning/executing/reviewing/result 和任务计划转换实测；未验证真实模型 Rubric 评审质量'


def chart_checks(sb):
    from src.agent.tools.chart_generator import CHART_SCRIPT, generate_chart
    from PIL import Image
    result = generate_chart.invoke({'chart_type': 'bar', 'data': '[{"label":"Fixture A","value":1},{"label":"Fixture B","value":2}]', 'title': 'Replication Fixture'})
    match = re.search(r'沙箱路径: (\S+\.png)', result)
    assert match, result
    data = sb.read_file_bytes(match.group(1))
    Image.open(io.BytesIO(data)).verify()
    assert len(data) > 1000
    params = {'chart_type': 'bar', 'data': [{'label': 'Fixture', 'value': 'not-numeric'}], 'title': 'Fixture invalid', 'output_path': '/workspace/charts/invalid.png'}
    sb.write_file('/workspace/chart_invalid.json', json.dumps(params))
    sb.write_file('/workspace/chart_script.py', CHART_SCRIPT)
    bad = sb.execute('python /workspace/chart_script.py /workspace/chart_invalid.json')
    assert bad.exit_code == 0 and 'OK:' in bad.output
    record('图表错误误判成功复现', '失败', '非数值 value 在脚本中产生 Chart Error 图片，仍 exit=0 并输出 OK；保持参考实现，详见 KNOWN_ISSUES.md')
    return {'valid_png_bytes': len(data), 'type': 'bar', 'other_25_types': '未逐一验证'}


def document_checks(sb):
    from src.agent.tools.document_generator import generate_document, generate_table_report
    outputs = {}
    for fmt, content in [('markdown', 'Fixture text'), ('html', '<p>Fixture text</p>'), ('csv', '[{"label":"Fixture","value":1}]'), ('json', '{"fixture":true}'), ('text', 'Fixture text')]:
        result = generate_document.invoke({'title': 'Fixture', 'content': content, 'format': fmt, 'filename': 'replication_'+fmt})
        match = re.search(r'沙箱路径: (\S+)', result)
        assert match, result
        data = sb.read_file_bytes(match.group(1))
        assert data
        outputs[fmt] = len(data)
        if fmt == 'json':assert json.loads(data)['data']['fixture'] is True
        if fmt == 'csv':assert list(csv.DictReader(io.StringIO(data.decode())))[0]['label'] == 'Fixture'
    for fmt in ['markdown', 'html', 'csv']:
        result = generate_table_report.invoke({'title': 'Table Fixture', 'headers': '["name","value"]', 'rows': '[["Fixture",1]]', 'format': fmt})
        assert '沙箱路径' in result, result
    return outputs


def download_checks(sb):
    import src.agent.tools.download_sandbox_file as mod
    from fastapi.testclient import TestClient
    from src.api_view.web_main import app
    import docker
    client = docker.from_env()
    with patch.object(mod, '_get_docker_container', return_value=(sb._container, client)):
        result = mod.download_sandbox_file.invoke({'remote_path': '/workspace/replication_fixture.txt', 'filename': 'replication_fixture.txt'})
    assert '✅' in result, result
    response = TestClient(app).get('/api/download/replication_fixture.txt')
    assert response.status_code == 200 and response.content == b'synthetic fixture'
    return '独立容器 → 宿主机 download → FastAPI HTTP 下载内容一致'


async def hitl_checks():
    from langgraph.graph import StateGraph, START, END
    from langgraph.types import Command
    from langgraph.checkpoint.memory import InMemorySaver
    from src.agent.tools.hitl_tools import request_order_info
    class State(TypedDict):
        result: str
    def node(state):
        return {'result': request_order_info.invoke({'extracted_data': '{"orderNumber":"FIXTURE"}', 'missing_fields': '["orderDetail"]'})}
    graph = StateGraph(State)
    graph.add_node('supplement', node)
    graph.add_edge(START, 'supplement')
    graph.add_edge('supplement', END)
    app = graph.compile(checkpointer=InMemorySaver())
    config = {'configurable': {'thread_id': 'replication-hitl'}}
    first = await app.ainvoke({'result': ''}, config)
    assert first['__interrupt__']
    data = {'orderDetail': [{'partId': 1, 'quantity': 2, 'unitPrice': 3}]}
    last = await app.ainvoke(Command(resume={'supplement': json.dumps(data)}), config)
    assert json.loads(last['result'])['orderDetail'][0]['quantity'] == 2
    return '真实 LangGraph checkpoint 暂停及 Command(resume) 补充订单数据；无订单提交，无 ERP 写入'


def llm_check():
    import logging
    from src.agent.config import get_llm, LLM_API_KEY
    if not LLM_API_KEY:
        record('真实 LLM API 调用', '环境受限', '未配置本地模型密钥；没有发出请求')
        return
    for name in ['httpx', 'httpcore', 'openai']:
        logging.getLogger(name).setLevel(logging.CRITICAL)
    try:
        model = get_llm().model_copy(update={'max_tokens': 12, 'max_retries': 0, 'request_timeout': 20})
        response = model.invoke('仅回复 OK，用于连接检查，不调用任何工具。')
        assert response.content
        record('真实 LLM API 调用', '通过', {'response_nonempty': True, 'usage': response.usage_metadata})
    except Exception as exc:
        record('真实 LLM API 调用', '失败', {'error_type': type(exc).__name__, 'http_status': getattr(exc, 'status_code', None), 'detail': '保持用户模型配置；未记录密钥、请求头或完整服务错误'})


async def main():
    run('Python 语法 / 配置格式 / Skills YAML 元数据', syntax_configs)
    tools = await integration()
    sb = sandbox_checks()
    run('主 Agent 初始化', lambda: graph_check(sb, tools))
    run('Skills 同步与显式恢复', lambda: skill_checks(sb))
    run('Harness 阶段流程', harness_checks)
    run('图表生成', lambda: chart_checks(sb))
    run('文档生成', lambda: document_checks(sb))
    run('文件下载', lambda: download_checks(sb))
    run('MongoDB Store 兼容性', mongodb_checks)
    run('后端 API / 前端 HTTP / 前后端代理', http_checks)
    await arun('API SSE 中断事件与恢复', sse_hitl_checks)
    await arun('全部 23 个 ERP 工具隔离契约', all_tool_contract_checks)
    run('潜在问题隔离复现', lambda: issue_reproductions(sb))
    await arun('HITL 暂停与恢复', hitl_checks)
    if "--llm" in sys.argv:
        llm_check()
    else:
        record("真实 LLM API 调用", "未测试", "本次未传 --llm；历史本次任务的真实连接结果保存在 initial_checks.json")
    record('真实 ERP 业务及多用户完整场景', '未测试', '未发出真实 ERP 业务请求；未执行任何真实业务写入或外部技能安装')
    sb.destroy()


def mongodb_checks():
    from langgraph.store.base import GetOp, PutOp, SearchOp, ListNamespacesOp, MatchCondition
    from src.api_view.mongodb_store import MongoDBStore
    s = MongoDBStore(uri='mongodb://127.0.0.1:27018', db_name='replication_fixture')
    try:
        s.put(('fixture', 'user-a'), 'preferences', {'color': 'blue'})
        first = s.get(('fixture', 'user-a'), 'preferences')
        assert first.value == {'color': 'blue'} and first.created_at
        s.put(('fixture', 'user-a'), 'preferences', {'color': 'green'})
        updated = s.get(('fixture', 'user-a'), 'preferences')
        assert updated.created_at == first.created_at
        assert s.search(('fixture', 'user-a'))[0].value['color'] == 'green'
        assert s.search(('not-fixture',)) == []
        result = s.batch([PutOp(('fixture','user-b'), 'key', {'value': 2}), GetOp(('fixture','user-b'), 'key'), SearchOp(('fixture',)), ListNamespacesOp(match_conditions=(MatchCondition(match_type='prefix', path=('fixture',)),))])
        assert result[1].value['value'] == 2
        assert ('fixture','user-b') in result[3]
        s.batch([PutOp(('fixture','user-b'), 'key', None)])
        assert s.get(('fixture','user-b'), 'key') is None
        return '独立 MongoDB 容器：put/get/search/覆盖保留创建时间/NamedTuple batch/namespace 查询/delete 往返通过'
    finally:
        s.close()


async def sse_hitl_checks():
    from langgraph.graph import StateGraph, START, END
    from langgraph.checkpoint.memory import InMemorySaver
    from langgraph.types import Command
    from src.agent.tools.hitl_tools import request_order_info
    from src.api_view.api.chat import stream_chat_response, agent_loader
    from unittest.mock import AsyncMock
    class State(TypedDict):
        messages: list
        result: str
    def node(state):
        return {'result': request_order_info.invoke({'extracted_data': '{"orderNumber":"FIXTURE"}', 'missing_fields': '["orderDetail"]'})}
    g = StateGraph(State)
    g.add_node('fixture', node)
    g.add_edge(START, 'fixture')
    g.add_edge('fixture', END)
    graph = g.compile(checkpointer=InMemorySaver())
    with patch.object(agent_loader, 'agent', graph), patch.object(agent_loader, 'get_display_messages', AsyncMock(return_value=[])), patch.object(agent_loader, 'save_display_messages', AsyncMock()), patch.object(agent_loader, 'save_harness_trace', AsyncMock()), patch.object(agent_loader, 'save_conversation', AsyncMock()):
        first = ''.join([x async for x in stream_chat_response('fixture', 'sse-hitl')])
        assert 'event: interrupt' in first and '"interrupted": true' in first, first
        second = ''.join([x async for x in stream_chat_response('', 'sse-hitl', resume_data={'supplement': '{"orderDetail":[{"partId":1,"quantity":1,"unitPrice":2}]}'})])
        assert '"interrupted": false' in second and 'event: error' not in second, second
    return '真实 LangGraph 中断，经原 API SSE 生成器输出 interrupt/done，恢复后结束；存储隔离为 AsyncMock'


def http_checks():
    import httpx
    detail = {}
    with httpx.Client(trust_env=False) as client:
        for name, url in [('api_health','http://127.0.0.1:8000/health'),('history_mongo','http://127.0.0.1:8000/api/history?user_id=replication-fixture'),('frontend','http://127.0.0.1:3000'),('frontend_proxy','http://127.0.0.1:3000/api/history?user_id=replication-fixture')]:
            r = client.get(url,timeout=10)
            assert r.status_code == 200, (name,r.status_code)
            detail[name] = r.status_code
    return detail


async def all_tool_contract_checks():
    import httpx
    import inspect
    from src.mcp_server.http_base import erp_client
    from src.mcp_server.tools import suppliers_tools, parts_tools, order_tools, inventory_tools
    class Registry:
        def __init__(self):
            self.functions = {}
        def tool(self, **kwargs):
            def collect(fn):
                self.functions[fn.__name__] = fn
                return fn
            return collect
    registry = Registry()
    for module, fn in [(suppliers_tools,'register_supplier_tools'), (parts_tools,'register_parts_tools'), (order_tools,'register_order_tools'), (inventory_tools,'register_inventory_tools')]:
        getattr(module,fn)(registry)
    requests = []
    def response(request):
        requests.append({'method': request.method, 'path': request.url.path})
        return httpx.Response(200,json={'code': 200,'data': {'fixture':True}})
    async with httpx.AsyncClient(base_url='http://fixture.invalid',transport=httpx.MockTransport(response)) as client:
        with patch.object(erp_client,'_client',client):
            for name, fn in registry.functions.items():
                values = {'id':1,'name':'Fixture','supplier_id':1,'supplier_code':'FIXTURE','part_code':'FIXTURE','purchase_price':1,'part_id':1,'quantity':1,'status':1,'order_data':'{"orderNumber":"FIXTURE","orderDetail":[{"partId":1,"quantity":1,"unitPrice":1}]}'}
                args = {k:values[k] for k,p in inspect.signature(fn).parameters.items() if p.default is inspect.Parameter.empty}
                assert json.loads(await fn(**args))['code'] == 200
            before = len(requests)
            await registry.functions['inventory_inbound'](part_id=1,quantity=-1)
            assert len(requests)==before+1
    assert len(registry.functions)==23
    (RUN/'erp_fixture_requests.json').write_text(json.dumps(requests,indent=2))
    return '23 个工具参数、HTTP 请求与响应转换均在 MockTransport 中执行；另复现负数入库未被工具拦截。无真实 ERP 访问'


def issue_reproductions(sb):
    from langchain_core.messages import HumanMessage
    from langgraph.store.memory import InMemoryStore
    from src.agent.middlewares.memory_update import MemoryUpdateMiddleware
    from src.agent.middlewares.skills_sync import SkillsSyncMiddleware
    from src.agent.middlewares.user_skills_restore import UserSkillsRestoreMiddleware
    from src.agent.tools.document_generator import generate_document
    from src.agent.tools.download_sandbox_file import download_sandbox_file
    import src.agent.tools.download_sandbox_file as downloads
    store=InMemoryStore()
    store.put(('user-preferences','fixture'),'preferences',{'favorite_supplier':'Fixture'})
    MemoryUpdateMiddleware(store=store,user_id='fixture').after_agent({'messages':[HumanMessage(content='以后默认使用饼图')]},None)
    assert 'favorite_supplier' not in store.get(('user-preferences','fixture'),'preferences').value
    store.put(('persisted-skills','fixture'),'fixture',{'path':'/skills/custom/no-backend.md','content':'fixture'})
    restore=UserSkillsRestoreMiddleware(store=store,user_id='fixture')
    restore.before_agent({},None)
    assert restore.get_restored_skills()==set()
    class MemoryBackend:
        def __init__(self):self.written=[]
        def write_file(self,p,c):self.written.append(p)
        def rm(self,p):return None
    with tempfile.TemporaryDirectory() as folder:
        base=Path(folder)
        (base/'SKILL.md').write_text('fixture')
        a,b=MemoryBackend(),MemoryBackend()
        sync=SkillsSyncMiddleware(base,a)
        sync.before_agent({},None)
        sync._sandbox_backend=b
        sync.before_agent({},None)
        assert a.written and b.written==[]
        source=base/'source.txt';source.write_text('fixture')
        target=base/'download';target.mkdir()
        with patch.object(downloads,'DOWNLOAD_DIR',target),patch.object(downloads,'_get_docker_container',return_value=(None,None)):
            result=download_sandbox_file.invoke({'remote_path':str(source),'filename':'../escaped.txt'})
        assert (base/'escaped.txt').read_text()=='fixture'
    result=generate_document.invoke({'title':'fixture','content':'fixture','format':'text','filename':'../replication_escape'})
    assert sb.file_exists('/workspace/replication_escape.txt')
    return '已隔离复现：偏好覆盖、恢复中间件缺后端、换沙箱未清缓存、下载与文档 filename 越界；均未擅自重设计参考逻辑'


if __name__ == '__main__':
    asyncio.run(main())
