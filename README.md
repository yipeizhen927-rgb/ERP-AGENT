# ERP 智能采购助手

采购员可以查询库存缺口、对比供应商、跟进在途订单，也可以通过对话创建采购单。涉及写入时，工作台展示结构化明细，采购员逐项核对并确认。审批记录分别显示人工决定和 ERP 执行结果，便于在断线或超时后核查。

由 [yipeizhen927-rgb](https://github.com/yipeizhen927-rgb) 维护。项目提供 Next.js 工作台、FastAPI 服务、Agent 编排、MCP 网关和隔离演示。企业 ERP、身份签发服务和模型服务需要独立接入。

## DeepSeek 接入

后端从根目录的 `.env` 读取 `DEEPSEEK_API_KEY`，默认模型为 `deepseek-flash`。部署时也可通过环境变量注入密钥。需要联网搜索时设置 `SEARCH_ENABLE=true`，搜索工具使用同一密钥。正式服务的启动步骤见[运行与验收](docs/运行与验收.md)。

## 本地体验

准备 Python 3.11、Node.js 22.6 以上的 22.x 版本和可在 PATH 中找到的 `mongod`。安装依赖需要访问软件包仓库。演示运行时不用填写 API Key，也不依赖 Docker、现有数据库或外部 ERP。

在根目录打开 PowerShell，已有虚拟环境时可跳过第一行。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-dev.txt
.\.venv\Scripts\python.exe -m scripts.local_demo
```

另开一个终端启动前端。

```powershell
Set-Location frontend
npm ci
npm run dev -- --hostname 127.0.0.1
```

打开 [采购工作台](http://127.0.0.1:3000)，确认页面标有「本地演示 · 模拟数据」，选择「进入工作台」。如果 API 的 8000 端口已占用，启动演示时追加 `--port 8010`，并在启动前端的终端设置 `$env:API_INTERNAL_ORIGIN="http://127.0.0.1:8010"`。

1. 点「库存预警」「供应商对比」或「在途订单」查看合成数据。
2. 点「新建采购单」，在补充卡里填写收货仓库。两条明细分别为 50 × 12.50 元和 20 × 48.80 元，合计 **1,601.00 元**。
3. 刷新页面，重新进入「待处理」会话。核对供应商、到货日期、数量和金额。拒绝后不会写入。另起一单批准后，打开「审批记录」查看 ERP 确认结果与请求编号。
4. 在项目根目录运行 `.\.venv\Scripts\python.exe -m scripts.verify_demo`，可自动验收上述场景以及重复提交拦截。结束时在两个终端分别按 Ctrl+C。

演示使用固定场景模型、内存 ERP、真实 Agent 图、MCP HTTP 调用和独立临时 MongoDB。它只覆盖预设场景，适合验证交互与业务规则。服务退出后临时数据库会被清理。生产接入要求 ERP 支持 HTTPS 和独立 Bearer 服务凭证。订单批准后的执行窗口为 5 分钟，逾期未确认项可使用只读命令筛查。正式对接方式见 [运行与验收](docs/运行与验收.md)。

## 请求如何变成一张订单

```mermaid
sequenceDiagram
    participant U as 采购员
    participant W as 工作台 / FastAPI
    participant A as 主 Agent 与订单子 Agent
    participant M as MongoDB
    participant G as MCP 网关
    participant E as ERP
    U->>W: 输入采购需求
    W->>M: 校验租户与会话所有权，取得会话租约
    W->>A: 交给订单子 Agent
    A->>M: 保存待补充或待审批的检查点
    W-->>U: SSE 返回明细、金额和中断编号
    U->>W: 提交批准或拒绝
    W->>M: 核对当前中断，写入决策与参数摘要
    alt 批准且有权限
        W->>A: 仅恢复本次批准的操作
        A->>G: 调用订单工具
        G->>M: 校验审批记录，抢占幂等键
        G->>E: 传递请求编号和幂等键
        E-->>G: 返回业务结果
        G->>M: 记录已确认、失败或待核对
    else 拒绝
        W->>A: 恢复并跳过被拒绝的操作
    end
    W-->>U: 返回本次结果，可查看审批记录
```

- **权限**　生产模板通过 OIDC 验证企业签发的访问令牌。采购员发起，同租户、同部门的其他账号复核。默认整批新单满 1 万元或涉及改单、状态变更时，另需财务复核。申请人最后提交。演示保留单人确认，详见[企业联调](docs/运行与验收.md)。
- **工具**　MCP 发布 15 个查询和 3 个订单写工具。主 Agent 分配任务，分析子 Agent 只读，订单子 Agent 才能发起写入。未接审批的入出库和主数据写入未注册。联网搜索默认关闭。
- **订单**　审批预览和实际写入共用 [订单契约](src/orders.py)。金额按 Decimal 校验，数量和单价必须为正。创建时固定为待审核。状态变更只允许按待审核、已审核、已发货、已收货、已完成的顺序推进一步。
- **故障处理**　同一会话只允许一个变更请求。创建订单以租户和单号防重，修改和推进状态以审批和订单 ID 防重。ERP 超时或响应不明确时保留记录，需人工核对。最终一致性仍依赖 ERP 的唯一约束、幂等接口与条件更新。
- **运行隔离**　在生产模式中，沙箱要求非共享、只读根文件系统和断网。创建失败会阻止继续执行。演示仅使用图状态文件系统，禁用命令执行与依赖沙箱的图表下载。

## 开发与测试

```powershell
.\.venv\Scripts\python.exe -m compileall -q src scripts
.\.venv\Scripts\python.exe -m pytest tests -q -ra
Set-Location frontend
npm test
npm run typecheck
npm run build
```

数据库测试会在本机随机端口启动独立的 `mongod` 和 `redis-server`。缺少可执行程序时相应测试会跳过，检查输出中的 `skipped`。CI 通过 `TEST_MONGO_PORT` 和 `TEST_REDIS_PORT` 指向隔离的临时服务。请勿设置为业务库端口。

| 入口 | 适合查阅的内容 |
| --- | --- |
| [Web API](src/api_view/api/chat.py) · [审批校验](src/api_view/approvals.py) | SSE、中断恢复、审批身份与决策校验 |
| [Agent 编排](src/agent/main_agent.py) · [子 Agent 配置](src/agent/subagents/configs) | 工具分配、业务技能与上下文 |
| [MCP 网关](src/mcp_server/server_main.py) · [写入防重](src/mcp_server/idempotency.py) | 内部认证、审批核对与异常状态 |
| [工作台](frontend/README.md) · [接口验收](scripts/verify_demo.py) | 浏览器交互和重复提交检查 |
| [运行与验收](docs/运行与验收.md) · [Kubernetes 清单说明](k8s/README.md) | 外部依赖、升级、对账和部署限制 |
| [项目复盘与面试准备](docs/项目面试准备.md) | 个人复现、可验证的设计取舍和演示路线 |
