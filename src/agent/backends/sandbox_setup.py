"""前面的sandbox = CustomOpenSandbox(container_name="erp-sandbox")
是连接Docker容器，而我们现在要创建一个Docker容器，就需要提前告诉Docker
，容器叫什么名字，使用多少内存，使用多少gpu，能不能联网，使用什么编程语言，于是
我们创建了一个类叫做sandboxconfig（一张Docker容器配置表）"""

"""你的ERP-AGENT要让大模型生成的代码在Docker容器里运行，但不能让这些代码无限制的占用资源或获得系统权限，因此
以下这一段代码是在给Docker容器制定运行规则。"""
import json
import docker
from pathlib import Path
from dataclasses import dataclass, field
from typing import Optional

from .custom_opensandbox import CustomOpenSandbox
from ..log_utils import sandbox_logger
from ..config import SANDBOX_WORK_DIR, SANDBOX_IMAGE

# 项目根目录（用于定位本地文件同步到沙箱）
PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent.parent


@dataclass
class SandboxConfig:#sandboxconfig让开发者容易配置，host_config_kwargs让Docker容易接收
    image: str = SANDBOX_IMAGE
    name: str = "erp-sandbox"
    work_dir: str = SANDBOX_WORK_DIR

    read_only: bool = True
    memory_limit: str = "512m"
    cpu_limit: float = 1.0
    network_mode: str = "bridge"
    tmpfs_size: str = "128m"
    drop_all_caps: bool = True
    use_seccomp: bool = True
    seccomp_path: str = ""

    runtimes: list[str] = field(default_factory=lambda: ["python"])
    env_vars: dict[str, str] = field(default_factory=dict)#合并到environment字典，并传给run










#secure computing（seccomp） 它是Linux的一种安全机制，可以限制程序允许调用哪些操作系统接口
_BUILTIN_SECCOMP = str(Path(__file__).parent / "seccomp.json")#找到与当前sandbox_setup.py位于同一文件夹中的seccomp.json,把它的路径保存到_BUILTIN_SECCOMP变量里。
"""找到安全规则文件——判断是否启用——读取规则"""


def create_secure_sandbox(config: SandboxConfig | None = None) -> CustomOpenSandbox:
    if config is None:
        config = SandboxConfig()

    seccomp_path = config.seccomp_path or _BUILTIN_SECCOMP
    seccomp_profile = None
    if config.use_seccomp and Path(seccomp_path).exists():
        with open(seccomp_path, "r") as f:
            seccomp_profile = f.read()



#连接Docker，清理同名旧容器，为新容器准备安全配置
    client = docker.from_env()

    try:
        #找到了同名容器，先停止旧容器，再强制删除它
        existing = client.containers.get(config.name)
        sandbox_logger.info(f"Removing existing container: {config.name}")
        existing.stop(timeout=3)
        existing.remove(force=True)
        #没有找到同名容器，则什么也不做，继续往下执行
    except docker.errors.NotFound:
        pass



    #python字典，用来集中保存Docker的配置参数
    host_config_kwargs = {
        "read_only": config.read_only,
        "mem_limit": config.memory_limit,
        "nano_cpus": int(config.cpu_limit * 1e9),
        "pids_limit": 256,
        "tmpfs": {
            "/tmp": f"rw,noexec,nosuid,size={config.tmpfs_size}",
            "/workspace": f"rw,noexec,nosuid,size=256m",
        },
        #可以把Docker容器想象成一个房间，里面放个两个独立的临时储物箱：/tmp和/workspace，就是
        #给docker容器里的两个不同文件夹，各自安排一块有独立容量限制的临时存储空间
    }#tmfps=temporary file system 临时文件系统，普通文件一般保存在硬盘上，而tmfps主要使用内存。
    #noexec：不允许操作系统直接从这个区域启动程序文件，但并不禁止其他程序（如python解释器）把这里的文件当成数据读取运行
    #nosuid（set user id）：执行时不能借助文件的特殊权限变成更高的身份




#设置网络
    if config.network_mode == "none":
        host_config_kwargs["network_mode"] = "none"
    else:
        host_config_kwargs["network_mode"] = config.network_mode#在host_config_kwargs字典中增加一个键值对



#设置Linux权限：
    if config.drop_all_caps:
        host_config_kwargs["cap_drop"] = ["ALL"]
        host_config_kwargs["cap_add"] = ["CHOWN", "SETUID", "SETGID", "DAC_OVERRIDE"]



#设置seccomp安全选项
    security_opts = []
    if seccomp_profile:
        security_opts.append(f"seccomp={seccomp_path}")
    security_opts.append("no-new-privileges:true")
    host_config_kwargs["security_opt"] = security_opts#配置保存到字典
#设置python环境变量
    environment = {"PYTHONDONTWRITEBYTECODE": "1", "PYTHONUNBUFFERED": "1"}
    environment.update(config.env_vars)#把用户配置的环境变量合并进environment字典



#把前面准备好的配置交给Docker，创建并启动一个容器。
    try:
        sandbox_logger.info(#记录日志
            f"Creating secure sandbox: {config.name} "
            f"(image={config.image}, memory={config.memory_limit}, "
            f"cpu={config.cpu_limit}, network={config.network_mode})"
        )
           #调用Docker SDK，Docker创建并启动容器
        container = client.containers.run(
            image=config.image,
            name=config.name,
            command="sleep infinity",
            detach=True,#启动 Docker 容器后，容器继续在后台运行，而外面的 Python 程序不用等待它结束，可以立即执行下一行代码。
            working_dir=config.work_dir,
            environment=environment,
            **host_config_kwargs,#‘**’意思是把字典拆开，作为多个关键字参数传给函数
        )
#记录创建成功的日志
        sandbox_logger.info(
            f"Secure sandbox created: {config.name} ({container.id[:12]})"
        )


#安全容器创建失败——>降级处理（不再进行严格的安全配置）
    except Exception as e:
        # 安全创建失败时，回退到基础模式
        sandbox_logger.warning(
            f"Secure sandbox creation failed ({e}), falling back to basic mode"
        )
#尝试清理同名旧容器
        try:
            existing = client.containers.get(config.name)
            existing.stop(timeout=3)
            existing.remove(force=True)
        except docker.errors.NotFound:
            pass
#使用基础配置重新创建容器
        container = client.containers.run(
            image=config.image,
            name=config.name,
            command="sleep infinity",
            detach=True,
            working_dir=config.work_dir,
            environment=environment,
        )
        sandbox_logger.info(
            f"Basic sandbox created (fallback): {config.name} ({container.id[:12]})"
        )

    client.close()
#创建沙箱对象，用它连接并操作刚刚创建的容器
    sandbox = CustomOpenSandbox(container_name=config.name)
#初始化容器中的python等运行环境
    _init_runtimes(sandbox, config.runtimes)

    return sandbox #Docker容器是实际运行代码的地方，sandbox是操作它的python对象（遥控器）





def _init_runtimes(sandbox: CustomOpenSandbox, runtimes: list[str]):
    """
    根据配置初始化多语言运行时

    支持的运行时：
    - python: 预装在 python:3.11-slim 镜像中
    - go:     通过二进制包安装（轻量）
    - node:   通过 NodeSource 安装
    - java:   通过 OpenJDK 安装
    - rust:   通过 rustup 安装
    """
    for runtime in runtimes:
        try:
            if runtime == "python":
                _init_python_runtime(sandbox)
            elif runtime == "go":
                _init_go_runtime(sandbox)
            elif runtime == "node":
                _init_node_runtime(sandbox)
            elif runtime == "java":
                _init_java_runtime(sandbox)
            elif runtime == "rust":
                _init_rust_runtime(sandbox)
            else:
                sandbox_logger.warning(f"Unknown runtime: {runtime}")
        except Exception as e:
            sandbox_logger.error(f"Failed to init runtime '{runtime}': {e}")




def _init_python_runtime(sandbox: CustomOpenSandbox):
    """初始化 Python 运行时（预装常用包）"""
    resp = sandbox.execute("python3 --version")
    if resp.exit_code == 0:
        sandbox_logger.info(f"Python runtime: {resp.output.strip()}")
    else:
        sandbox_logger.warning("Python not available in sandbox")

    # 安装常用数据分析包
    resp = sandbox.execute(
        "pip install --no-cache-dir matplotlib pandas numpy -q 2>&1 | tail -5"
    )
    if resp.exit_code == 0:
        sandbox_logger.info("Python packages installed: matplotlib, pandas, numpy")



def _init_go_runtime(sandbox: CustomOpenSandbox):
    """安装 Go 运行时"""
    resp = sandbox.execute("go version 2>/dev/null || echo NOT_INSTALLED")
    if "NOT_INSTALLED" not in resp.output:
        sandbox_logger.info(f"Go runtime: {resp.output.strip()}")
        return

    sandbox_logger.info("Installing Go runtime...")
    resp = sandbox.execute(
        #下载Go
        "wget -q https://go.dev/dl/go1.22.4.linux-amd64.tar.gz -O /tmp/go.tar.gz "
        #解压安装
        "&& tar -C /usr/local -xzf /tmp/go.tar.gz "
        #清理安装包
        "&& rm /tmp/go.tar.gz "
        #设置执行路径
        "&& export PATH=$PATH:/usr/local/go/bin "
        #检查版本
        "&& go version",
        timeout=120,
    )
    if resp.exit_code == 0:
        sandbox_logger.info(f"Go installed: {resp.output.strip()}")
    else:
        sandbox_logger.warning(f"Go install failed: {resp.output}")




def _init_node_runtime(sandbox: CustomOpenSandbox):
    """安装 Node.js 运行时"""
    resp = sandbox.execute("node --version 2>/dev/null || echo NOT_INSTALLED")
    if "NOT_INSTALLED" not in resp.output:
        sandbox_logger.info(f"Node runtime: {resp.output.strip()}")
        return

    sandbox_logger.info("Installing Node.js runtime...")
    resp = sandbox.execute(
        "apt-get update -qq && apt-get install -y -qq nodejs npm 2>&1 | tail -3 "
        "&& node --version",
        timeout=120,
    )
    if resp.exit_code == 0:
        sandbox_logger.info(f"Node installed: {resp.output.strip()}")
    else:
        sandbox_logger.warning(f"Node install failed: {resp.output}")


def _init_java_runtime(sandbox: CustomOpenSandbox):
    """安装 Java (OpenJDK) 运行时"""
    resp = sandbox.execute("java --version 2>/dev/null || echo NOT_INSTALLED")
    if "NOT_INSTALLED" not in resp.output:
        sandbox_logger.info(f"Java runtime: {resp.output.strip()}")
        return

    sandbox_logger.info("Installing Java runtime...")
    resp = sandbox.execute(
        "apt-get update -qq && apt-get install -y -qq default-jdk-headless 2>&1 | tail -3 "
        "&& java --version",
        timeout=180,
    )
    if resp.exit_code == 0:
        sandbox_logger.info(f"Java installed: {resp.output.strip()}")


def _init_rust_runtime(sandbox: CustomOpenSandbox):
    """安装 Rust 运行时"""
    resp = sandbox.execute("rustc --version 2>/dev/null || echo NOT_INSTALLED")
    if "NOT_INSTALLED" not in resp.output:
        sandbox_logger.info(f"Rust runtime: {resp.output.strip()}")
        return

    sandbox_logger.info("Installing Rust runtime...")
    resp = sandbox.execute(
        "curl --proto '=https' --tlsv1.2 -sSf https://sh.rustup.rs | sh -s -- -y 2>&1 | tail -5 "
        "&& source $HOME/.cargo/env && rustc --version",
        timeout=180,
    )
    if resp.exit_code == 0:
        sandbox_logger.info(f"Rust installed: {resp.output.strip()}")





#创建容器，并且给容器准备目录、运行环境、和项目文件
def create_and_setup_sandbox(
    user_id: str = "default",
    runtimes: list[str] | None = None,
) -> CustomOpenSandbox:
    """
    创建沙箱并初始化环境（向后兼容接口）

    Args:
        user_id: 用户ID（用于容器命名）
        runtimes: 运行时列表，默认 ["python"]

    Returns:
        CustomOpenSandbox 实例
    """
    sandbox_logger.info(f"Creating sandbox for user: {user_id}")

    # 生成用户隔离的容器名
    safe_user_id = "".join(c if c.isalnum() else "_" for c in user_id)
    container_name = f"erp-sandbox-{safe_user_id}"

    config = SandboxConfig(
        name=container_name,
        runtimes=runtimes or ["python"],
    )

    sandbox = create_secure_sandbox(config)

    # 初始化标准目录结构
    sandbox.execute("mkdir -p /workspace /skills /data /analysis /output")
    """在Docker容器里创建五个文件夹
/
├── workspace/
├── skills/
├── data/
├── analysis/
└── output/"""

    # === 关键：将项目文件同步到沙箱（实现真正的隔离测试）===
    _sync_project_files(sandbox)

    sandbox_logger.info(f"Sandbox created and initialized for user: {user_id}")
    return sandbox






def _sync_project_files(sandbox: CustomOpenSandbox):
    """
    将项目关键文件同步到沙箱内，确保沙箱内可以独立测试和运行代码。

    同步内容：
    1. src/skills/       → /skills/       （技能文件）
    环境变量文件不上传，避免把主机密钥复制到代码执行沙箱。
    3. requirements.txt  → /workspace/requirements.txt （依赖）
    4. src/mcp_server/   → /workspace/mcp_server/ （MCP 工具，可测试调用）
    5. src/agent/tools/  → /workspace/agent_tools/ （Agent 工具脚本）

    这样沙箱内不仅有工作空间，还有完整的测试环境。
    """
    sync_map = [
        # (本地路径, 沙箱目标路径, 描述)
        (PROJECT_ROOT / "src" / "skills", "/skills", "Skills"),
        (PROJECT_ROOT / "requirements.txt", "/workspace/requirements.txt", "requirements.txt"),
        (PROJECT_ROOT / "src" / "mcp_server", "/workspace/mcp_server", "MCP Server"),
        (PROJECT_ROOT / "src" / "agent" / "tools", "/workspace/agent_tools", "Agent Tools"),
        (PROJECT_ROOT / "src" / "agent" / "schema.py", "/workspace/schema.py", "Schema"),
        (PROJECT_ROOT / "src" / "agent" / "config.py", "/workspace/config.py", "Config"),
    ]

    synced = 0
    for local_path, remote_path, desc in sync_map:
        try:
            if local_path.is_dir():
                # 目录：tar 打包上传
                result = sandbox.upload_directory(str(local_path), remote_path)
                if result.startswith("OK"):#
                    sandbox_logger.info(f"Synced {desc}: {local_path} -> {remote_path}")
                    synced += 1
                else:
                    sandbox_logger.warning(f"Sync {desc} failed: {result}")
            elif local_path.is_file():
                # 单文件：直接写入
                content = local_path.read_bytes()
                sandbox.upload_files([(remote_path, content)])
                sandbox_logger.info(f"Synced {desc}: {local_path} -> {remote_path}")
                synced += 1
            else:
                sandbox_logger.debug(f"Skip sync {desc}: {local_path} not found")
        except Exception as e:
            sandbox_logger.warning(f"Sync {desc} error: {e}")

    sandbox_logger.info(f"Project files synced: {synced}/{len(sync_map)} items")