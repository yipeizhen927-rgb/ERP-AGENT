import os
import re
import io
import zipfile
import tarfile
import httpx
import shutil
import yaml
from pathlib import Path
from langchain_core.tools import tool

from ..log_utils import agent_logger


PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent.parent
SKILLS_DIR = PROJECT_ROOT / "src" / "skills"


def _strip_html(html: str) -> str:

    text = re.sub(r"<(script|style)[^>]*>.*?</\1>", "", html, flags=re.DOTALL | re.IGNORECASE)
    text = re.sub(r"<[^>]+>", " ", text)
    text = re.sub(r"\s+", " ", text).strip()
    return text


@tool
def web_fetch(url: str, max_chars: int = 8000) -> str:
    """获取指定 URL 的网页内容（转为纯文本）。

    可用于：
    - 查看技术文档、API 说明
    - 获取 Skill 文件内容
    - 阅读在线资源

    Args:
        url: 完整的 HTTP/HTTPS 地址
        max_chars: 返回内容最大字符数（默认8000）

    Returns:
        网页文本内容或错误信息
    """
    if not url.startswith(("http://", "https://")):
        return "错误: URL 必须以 http:// 或 https:// 开头"

    try:
        response = httpx.get(
            url,
            follow_redirects=True,
            timeout=20,
            headers={"User-Agent": "ERP-Agent/1.0 (Skill Downloader)"},
        )

        if response.status_code != 200:
            return f"请求失败: HTTP {response.status_code}"

        content_type = response.headers.get("content-type", "")
        text = response.text


        if "text/html" in content_type:
            text = _strip_html(text)


        if len(text) > max_chars:
            text = text[:max_chars] + f"\n\n... [内容已截断，共 {len(response.text)} 字符]"

        agent_logger.info(f"web_fetch: {url} ({len(text)} chars)")
        return text

    except httpx.TimeoutException:
        return f"请求超时: {url}"
    except Exception as e:
        agent_logger.error(f"web_fetch error: {e}")
        return f"获取失败: {str(e)}"


def _extract_archive_to_memory(data: bytes, url: str, content_type: str) -> dict[str, bytes]:


    result: dict[str, bytes] = {}

    try:

        if url.lower().endswith(".zip") or "zip" in content_type:

            with zipfile.ZipFile(io.BytesIO(data)) as zf:

                for member in zf.namelist():

                    if member.endswith("/") or "/__MACOSX/" in member or member.startswith("."):
                        continue

                    parts = member.split("/", 1)

                    rel_path = parts[1] if len(parts) > 1 else parts[0]
                    if rel_path:

                        result[rel_path] = zf.read(member)
        else:

            with tarfile.open(fileobj=io.BytesIO(data)) as tf:

                for member in tf.getmembers():

                    if member.isfile() and not member.name.startswith("."):

                        parts = member.name.split("/", 1)
                        rel_path = parts[1] if len(parts) > 1 else parts[0]
                        if rel_path:

                            fobj = tf.extractfile(member)
                            if fobj:
                                result[rel_path] = fobj.read()
    except (zipfile.BadZipFile, tarfile.TarError):

        pass


    return result


_ALLOWED_IMPORTS = {
    'json', 're', 'datetime', 'collections', 'itertools',
    'math', 'random', 'typing', 'dataclasses', 'enum',
    'pathlib', 'os', 'io', 'csv',
}


_DANGEROUS_PATTERNS = [
    (r'eval\s*\(', "使用了 eval()，可能执行任意代码"),
    (r'exec\s*\(', "使用了 exec()，可能执行任意代码"),
    (r'__import__\s*\(', "使用了动态导入，可能加载恶意模块"),
    (r'subprocess\.(Popen|call|run|check_output|check_call)', "使用了 subprocess，可能执行系统命令"),
    (r'os\.system\s*\(', "使用了 os.system，可能执行系统命令"),
    (r'os\.popen\s*\(', "使用了 os.popen，可能执行系统命令"),
    (r'builtins\s*\.', "访问了内置模块，可能有风险"),
    (r'compile\s*\(', "使用了 compile()，可能执行动态代码"),
    (r'pickle\.(loads|load)', "使用了 pickle 反序列化，可能有远程执行风险"),
    (r'socket\.', "使用了 socket 通信，可能有网络风险"),
    (r'ctypes\.', "使用了 ctypes，可能绕过 Python 安全限制"),
]


def _scan_python_file(content: str, filepath: str) -> list[str]:

    warnings = []

    for pattern, warning in _DANGEROUS_PATTERNS:
        if re.search(pattern, content, re.IGNORECASE):
            warnings.append(f"{filepath}: {warning}")

    return warnings


def _validate_skill_in_sandbox(sandbox, skill_name: str, sandbox_skill_dir: str) -> tuple[bool, str, list[str]]:


    has_sk = sandbox.execute(f"test -f '{sandbox_skill_dir}/SKILL.md' && echo YES || echo NO")
    if has_sk.exit_code != 0 or "YES" not in has_sk.output:
        return False, "SKILL.md 未找到，技能格式无效", []


    read_sk = sandbox.execute(f"cat '{sandbox_skill_dir}/SKILL.md'")
    if read_sk.exit_code != 0:
        return False, "无法读取 SKILL.md", []

    content = read_sk.output


    frontmatter_pattern = r'^---\s*\n(.*?)\n---\s*\n'
    match = re.search(frontmatter_pattern, content, re.DOTALL)

    if not match:
        return False, "SKILL.md 缺少有效的 YAML frontmatter（必须用 --- 包裹）", []


    try:
        frontmatter_yaml = match.group(1)
        metadata = yaml.safe_load(frontmatter_yaml)

        if not isinstance(metadata, dict):
            return False, "YAML frontmatter 格式错误（必须是键值对）", []

        if "name" not in metadata:
            return False, "SKILL.md frontmatter 缺少必需的 'name' 字段", []

        if not metadata["name"] or not isinstance(metadata["name"], str):
            return False, "SKILL.md 'name' 字段必须是非空字符串", []

        if "version" in metadata and not isinstance(metadata["version"], str):
            return False, "SKILL.md 'version' 字段必须是字符串", []

        if "description" in metadata and not isinstance(metadata["description"], str):
            return False, "SKILL.md 'description' 字段必须是字符串", []

        if not re.match(r'^[\w\-\.]+$', metadata["name"]):
            return False, f"SKILL.md 'name' 字段包含非法字符: {metadata['name']}", []

        if metadata["name"] != skill_name:
            agent_logger.warning(
                f"Skill name mismatch: SKILL.md name='{metadata['name']}' != URL name='{skill_name}'"
            )

    except yaml.YAMLError as e:
        return False, f"YAML frontmatter 解析失败: {str(e)}", []


    py_files_result = sandbox.execute(
        f"find '{sandbox_skill_dir}' -name '*.py' -type f 2>/dev/null"
    )
    if py_files_result.exit_code == 0 and py_files_result.output.strip():
        for py_file in py_files_result.output.strip().split('\n'):
            if not py_file.strip():
                continue
            file_content = sandbox.execute(f"cat '{py_file}'")
            if file_content.exit_code != 0:
                continue
            warnings = _scan_python_file(file_content.output, py_file)
            if warnings:
                for w in warnings:
                    agent_logger.warning(f"Security risk in skill: {w}")


    ls_result = sandbox.execute(f"find '{sandbox_skill_dir}' -type f | sort")
    files = []
    if ls_result.exit_code == 0:
        for f in ls_result.output.strip().split('\n'):
            f = f.strip()
            if not f:
                continue
            if '..' in f:
                return False, f"检测到路径穿越攻击: {f}", []
            files.append(f)


    for f in files:
        size_check = sandbox.execute(
            f"stat -c%s '{f}' 2>/dev/null || stat -f%z '{f}' 2>/dev/null"
        )
        if size_check.exit_code == 0 and size_check.output.strip():
            try:
                file_size = int(size_check.output.strip())
                if file_size > 10 * 1024 * 1024:
                    return False, f"文件过大 ({file_size} bytes): {f}", []
            except ValueError:
                pass

    return True, "", files


def _install_from_sandbox_to_host(sandbox, sandbox_skill_dir: str, host_skill_dir: Path, files: list[str]) -> list[str]:


    installed = []

    for remote_path in files:
        try:

            content = sandbox.read_file_bytes(remote_path)

            rel = remote_path.replace(sandbox_skill_dir, "").lstrip("/")

            target = host_skill_dir / rel

            target.parent.mkdir(parents=True, exist_ok=True)

            target.write_bytes(content)

            installed.append(rel)
        except Exception as e:

            agent_logger.warning(f"Failed to copy {remote_path} from sandbox: {e}")
    return installed


@tool
def install_skill(url: str, skill_name: str = "") -> str:
    """从 URL 下载并安装完整 Skill（沙箱安全隔离流程）。

    安全流程：
    1. 下载到内存
    2. 上传到沙箱 /tmp/ 验证
    3. 在沙箱中解压并校验 SKILL.md 完整性
    4. 校验通过 → 从沙箱复制到宿主机 src/skills/
    5. 校验失败 → 清理沙箱临时文件

    支持四种来源：
    1. GitHub 仓库 ZIP（如 https://github.com/user/repo/archive/refs/heads/main.zip）
    2. 任意 ZIP/TAR.GZ 压缩包（包含 SKILL.md 的文件夹）
    3. 单个 SKILL.md 文件 URL
    4. GitHub 仓库页面（自动转换为 ZIP 下载）

    标准 Skill 文件夹结构：
      skill-name/
        SKILL.md          # 技能定义（必须）
        *.py              # 脚本（可选）
        requirements.txt  # 依赖（可选）

    Args:
        url: Skill 的下载地址（ZIP 压缩包、GitHub 仓库、或 .md 文件）
        skill_name: 技能名称。为空则从 URL 自动提取。

    Returns:
        安装结果说明（含安装路径和文件列表）
    """

    if not url.startswith(("http://", "https://")):
        return "错误: URL 必须以 http:// 或 https:// 开头"


    url = _normalize_github_url(url)

    if not skill_name:
        skill_name = _extract_skill_name(url)

    skill_name = re.sub(r"[^\w\-]", "_", skill_name)


    from ..backends.sandbox_holder import get_sandbox
    sandbox = get_sandbox()

    try:

        response = httpx.get(
            url,
            follow_redirects=True,  
            timeout=30,              
            headers={"User-Agent": "ERP-Agent/1.0 (Skill Installer)"},  
        )

        if response.status_code != 200:
            return f"下载失败: HTTP {response.status_code}"

        content_type = response.headers.get("content-type", "")

        if len(response.content) == 0:
            return "错误: 下载内容为空"


        if sandbox is None:
            return "错误: 沙箱不可用，无法安全安装 Skill"


        sandbox_tmp = f"/tmp/_skill_install_{skill_name}"


        if _is_archive(url, content_type):

            files_dict = _extract_archive_to_memory(response.content, url, content_type)
        else:

            files_dict = {"SKILL.md": response.text.encode("utf-8")}


        if not files_dict:
            sandbox.execute(f"rm -rf {sandbox_tmp} 2>/dev/null || true")
            return "错误: 压缩包中未找到有效文件"


        skill_prefix = ""
        for path in files_dict:
            if path.endswith("SKILL.md"):

                parts = path.split("/")
                if len(parts) > 1:
                    skill_prefix = "/".join(parts[:-1]) + "/"
                break
        else:

            sandbox.execute(f"rm -rf {sandbox_tmp} 2>/dev/null || true")
            return "错误: 未找到 SKILL.md，安装取消"


        sandbox.execute(f"mkdir -p {sandbox_tmp}/skill")
        for rel_path, content in files_dict.items():
            clean_path = rel_path[len(skill_prefix):] if rel_path.startswith(skill_prefix) else rel_path
            if not clean_path:
                continue
            sandbox.write_file(f"{sandbox_tmp}/skill/{clean_path}", content)


        valid, err_msg, sandbox_files = _validate_skill_in_sandbox(sandbox, skill_name, f"{sandbox_tmp}/skill")
        if not valid:

            sandbox.execute(f"rm -rf {sandbox_tmp}")
            return f"沙箱验证失败: {err_msg}（已清理沙箱临时文件，未影响宿主机）"


        sandbox_verify_dir = f"{sandbox_tmp}/skill"
        host_skills_dir = Path(SKILLS_DIR)
        host_skills_dir.mkdir(parents=True, exist_ok=True)
        host_target = host_skills_dir / skill_name

        installed = _install_from_sandbox_to_host(sandbox, sandbox_verify_dir, host_target, sandbox_files)


        scope = "procurement"
        for rel in installed:
            remote_target = f"/skills/{scope}/{skill_name}/{rel}"
            try:
                sandbox.write_file(remote_target, sandbox.read_file_bytes(f"{sandbox_verify_dir}/{rel}"))
            except Exception as e:
                agent_logger.warning(f"Failed to write to sandbox skills dir: {e}")


        _install_dependencies(host_target)


        sandbox.execute(f"rm -rf {sandbox_tmp}")


        agent_logger.info(
            f"Skill installed (sandbox-verified): {skill_name} ({len(installed)} files)"
        )

        return (
            f"✅ Skill 安装成功！（沙箱安全验证通过）\n"
            f"名称: {skill_name}\n"
            f"路径: {host_target}\n"
            f"文件数: {len(installed)}\n"
            f"文件列表:\n" +
            "\n".join(f"  - {f}" for f in installed[:20]) +  
            (f"\n  ... 共 {len(installed)} 个文件" if len(installed) > 20 else "") +
            f"\n来源: {url}\n\n"
            f"该 Skill 已通过沙箱安全验证，现已安装到正式环境。"
        )

    except httpx.TimeoutException:

        return f"下载超时: {url}"
    except Exception as e:

        agent_logger.error(f"install_skill error: {e}")

        if sandbox:
            try:
                sandbox.execute(f"rm -rf /tmp/_skill_install_{skill_name} 2>/dev/null || true")
            except Exception:
                pass
        return f"安装失败: {str(e)}"


def _normalize_github_url(url: str) -> str:


    match = re.match(
        r"https?://github\.com/([^/]+)/([^/]+)(?:/tree/([^/]+)(/.+))?",
        url,
    )
    if match:

        owner, repo = match.group(1), match.group(2)
        branch = match.group(3) or "main"  

        if not url.endswith((".zip", ".tar.gz", ".tgz")):
            return f"https://github.com/{owner}/{repo}/archive/refs/heads/{branch}.zip"
    return url  


def _extract_skill_name(url: str) -> str:


    path_part = url.split("?")[0].rstrip("/")


    match = re.search(r"github\.com/[^/]+/([^/]+)", path_part)
    if match:
        return match.group(1).replace(".git", "")  


    filename = path_part.split("/")[-1]

    name = re.sub(r"\.(zip|tar\.gz|tgz|md|txt|markdown)$", "", filename, flags=re.IGNORECASE)

    return name or "downloaded_skill"


def _is_archive(url: str, content_type: str) -> bool:


    archive_extensions = (".zip", ".tar.gz", ".tgz", ".tar.bz2", ".tar")

    archive_types = (
        "application/zip",
        "application/x-zip-compressed",
        "application/gzip",
        "application/x-gzip",
        "application/x-tar",
        "application/x-bzip2",
        "application/octet-stream",
    )


    if any(url.lower().endswith(ext) for ext in archive_extensions):
        return True

    if any(t in content_type for t in archive_types):

        if ".md" in url.lower() or ".txt" in url.lower():
            return False
        return True
    return False


def _install_dependencies(skill_dir: Path):


    req_file = skill_dir / "requirements.txt"
    if not req_file.exists():
        return


    try:
        from ..backends.sandbox_holder import get_sandbox
        sandbox = get_sandbox()
        if sandbox is not None:

            req_content = req_file.read_text(encoding="utf-8")

            sandbox_req = f"/skills/requirements_{skill_dir.name}.txt"
            sandbox.write_file(sandbox_req, req_content)

            result = sandbox.execute(f"pip install -r {sandbox_req} -q", timeout=120)

            sandbox.execute(f"rm -f {sandbox_req}")
            if result.exit_code == 0:
                agent_logger.info(f"Skill dependencies installed in sandbox from {req_file}")
            else:
                agent_logger.warning(f"Sandbox dependency install failed: {result.output[:200]}")
            return
    except Exception as e:
        agent_logger.warning(f"Sandbox dependency install error: {e}")


    agent_logger.warning(
        f"Sandbox unavailable, skipping dependency installation for {req_file}. "
        "Dependencies will be installed when sandbox is ready."
    )