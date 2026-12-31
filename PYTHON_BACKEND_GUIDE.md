# ERP 智能采购助手 · Python 后端指南

本文按一次采购请求的执行顺序介绍代码。首次运行见 [本地演示](README.md#本地体验)，部署依赖、数据升级和故障核对见 [运行与验收](docs/运行与验收.md)。

## 1. 入口与模块分工

| 模块 | 职责 |
| --- | --- |
| [FastAPI 入口](src/api_view/web_main.py) | 启动安全校验、持久化、健康探针、认证、下载和路由 |
| [对话 API](src/api_view/api/chat.py) | 流式输出、请求身份、中断与恢复 |
| [会话与历史](src/api_view/agent_loader.py) | Agent 缓存、会话所有权、MongoDB checkpoint 与审计 |
| [Agent 编排](src/agent/main_agent.py) | 主 Agent、子 Agent、中间件、状态或沙箱文件系统 |
| [FastMCP 入口](src/mcp_server/server_main.py) | 内部调用认证、上下文绑定、工具发布 |
| [ERP HTTP 适配](src/mcp_server/http_base.py) | ERP 连接、请求头、HTTP 响应归一 |
| [订单契约](src/orders.py) | 输入校验、金额计算、规范化与摘要 |

`src/agent/env_utils.py` 默认读取根目录 `.env`，也支持 `ENV_FILE`。进程环境优先。演示在导入业务模块前注入临时地址与凭证，不读现有业务配置。

## 2. 从请求到待审批卡

`POST /api/chat/stream` 首先经身份认证和限流。生产从 Bearer JWT 获取账号、租户与角色。会话以租户和会话号登记，并保留创建者。检查点使用含租户、账号和会话号的键。开始对话、恢复审批和删除会话争用同一 MongoDB 租约，长时间请求会周期续租。

主 Agent 选择查询工具，或通过 `task` 委派给分析与订单子 Agent。子 Agent 的工具由 [YAML 配置](src/agent/subagents/configs) 的精确名称限定。生产加载网关工具时校验已发布清单，网关离线或工具缺失会返回 503。MCP 当前发布 15 个查询工具和 3 个写工具。

新单需要订单号、供应商 ID、到货日期、收货仓库以及一条或多条明细。缺字段时触发 `request_order_info`，补充数据与已收集的行合并。随后调用 `order_create` 会在运行工具前中断。Web 把中断翻译成审批卡，包括规范化订单、可用动作和中断编号。审批预览在后端按 Decimal 汇总明细金额，校验数量、单价、总额与状态。

浏览器通过 SSE 收取文本、工具事件和审批卡。主 Agent 汇总文本，子 Agent 的调用过程可展开。刷新后用 `GET /api/chat/{thread_id}/state` 恢复当前待办。运行结束时 `done.interrupted` 指明是否仍有待处理的中断。流出错时返回 `error` 事件和请求编号。

## 3. 恢复、写入与审计

`POST /api/chat/{thread_id}/resume` 接受当前 `interrupt_id` 和 `resume`。为兼容早期前端，也支持内容等同的 `resume_data`。审批每项只接受批准或拒绝。补充表单使用 `supplement`。生产提交要求会话所有者具备 `procurement_buyer` 角色，且整批操作已经独立复核。参数修改须生成新审批。

每次订单中断仅允许写入一份审批决定。若写入审计后服务崩溃，再次提交将返回 409。请核对 ERP 结果和原单，再决定是否重新发起业务流程。

生产中，流结束或恢复待办时，[复核服务](src/api_view/reviews.py) 按中断编号幂等创建 `order_reviews`。复核人用 `GET /api/reviews` 取最早的 50 条可处理任务，用 `POST /api/reviews/{id}` 提交 `{"role":"procurement_approver","decision":"approve"}` 或拒绝。待办按租户、部门和当前角色过滤，排除本人和已投票账号。更新同时匹配当前阶段和未投票条件。复核人只能看到操作快照。

生产的批准以整批为单位，申请人刷新会话后提交或整批取消。后端按原顺序重算动作摘要，检查复核人、角色顺序及最新金额规则。若新规则要求额外复核，旧单须取消并重新发起。复核通过本身不触发 ERP 写入。

服务端先写入 `approval_audit`，再恢复图状态。本次批准的参数摘要由 Web 服务生成并传给 MCP。生产网关再按请求号、租户、账号、中断及摘要核对数据库批准记录。批准记录不可用时停止写入。生产环境下，MCP 在批准后 5 分钟内用一次 MongoDB 条件更新领取该项。领取时要求尚无执行状态，回写时只允许匹配相同写请求键的 submitted 项。即使幂等缓存过期，已消费的批准记录仍会拦截重放。授权时间字段不作为自动清理审计记录的 TTL。

`erp_write_requests` 先原子占用请求，再调用 ERP。新单按租户和业务单号防重。修改与推进状态按审批和目标订单防重。确定成功时缓存结果。结果不明或进程在写入阶段退出时保留占用，等待对账。策略详情见 [写请求实现](src/mcp_server/idempotency.py)。ERP HTTP 请求附带 `X-Request-Id`、租户和用户上下文及 `Idempotency-Key`。

生产订单写入通过 [commit_order](src/mcp_server/http_base.py) 先预检再提交。修改要求提供查询所得的 `expected_version`，预检版本冲突或状态跳级会阻止提交。[联调契约和验证步骤](docs/运行与验收.md) 列出了 ERP 端必须实现的事务约束。

生产环境下，MCP 以独立的 ERP_SERVICE_TOKEN 通过 HTTPS 调用 ERP。连接池禁用重定向与环境代理，发送前清除 Cookie，避免复用前一个账号的 ERP 会话。HTTP 202 只表示受理，写入仍需核对。授权运维可以使用 [只读核对脚本](scripts/reconcile_orders.py) 查找逾期缺少回执的批准项。

历史接口 `GET /api/history/{thread_id}/approvals` 返回当前会话最近 50 次订单决定及执行状态。删除会话会清除可恢复的对话状态、展示消息和运行轨迹，必要的审批审计保留。生产应按企业记录保留制度设置访问与留存。

## 4. 上下文与沙箱

- **偏好**　存储按租户与账号分区。中间件加载已保存的偏好，并提取用户明确提出的展示习惯。Redis 可承载异步合并队列和多实例限流，失连时相应能力可回退本机。Redis 队列用于可重新产生的偏好数据。
- **技能**　系统只索引已发布的采购技能。正文按名称加载，同一清单控制允许同步到沙箱的文件。联网搜索默认关闭。
- **沙箱**　开发演示使用状态文件系统，不执行 shell。生产要求独立的 managed 容器；以非 root 用户运行，设置只读根文件系统、断网、资源限制和 seccomp。活动请求阻止空闲回收。Web 启动时检查 Docker TCP 地址、TLS 开关和证书文件。使用 `python -m scripts.check_sandbox` 在目标引擎验证真实容器、超时及文件往返。
- **下载**　生成文件写入按租户、账号划分的目录。下载接口通过 Bearer 认证校验归属。历史无归属文件需要经核对迁移。

## 5. 查问题从哪里下手

| 症状 | 检查入口 |
| --- | --- |
| 审批提交返回 409 | 会话租约是否在用，服务端是否仍有同一个待处理卡 |
| 审批返回 403 | JWT 角色，或 MCP 内部审批记录是否匹配 |
| 已批准，ERP 结果待核对 | 按请求编号定位审计与写请求，再按单号在 ERP 核对 |
| 查询或下单返回 503 | Web 就绪、MongoDB、审批写入、MCP 发布清单及内部认证 |
| 浏览器没有增量文本 | 代理是否缓冲 SSE，是否有请求超时或前端解析失败 |
| 沙箱操作失败 | 镜像、Docker 权限、运行时、只读目录和容器资源限额 |

每个 API 请求携带 `X-Request-Id`，可关联 Web、MCP 与 ERP 日志。`/health` 检查进程，`/ready` 检查 MongoDB。生产的 `/metrics` 需要 `metrics` 或 `admin` 角色。流式 HTTP 指标计时包括响应流的完整生命周期。

关联测试包括 [订单契约](tests/test_order_contract.py)、[图中断](tests/test_agent_runtime.py)、[完整写入链路](tests/test_order_flow.py)、[幂等](tests/test_idempotency.py) 与 [安全边界](tests/test_security_boundaries.py)。
