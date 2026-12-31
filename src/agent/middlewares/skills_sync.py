"""本地skills文件发生变化后,需要同步到Docker沙箱中
否则Agent可以使用旧版本的技能，但是每次重新上传所有文件效率太低，
因此采用基于 MD5 哈希的增量同步机制。"""
import hashlib
import os
from pathlib import Path
from typing import Any

from langchain.agents.middleware import AgentMiddleware, Runtime
from ..log_utils import middleware_logger


class SkillsSyncMiddleware(AgentMiddleware):
    
    """初始化同步环境:主要准备五个东西
1.本地技能文件存放路径
2.操作沙箱的后端对象
3.记录文件上一次扫描时的哈希值
4.记录上一次扫描有哪些文件
5.是否执行过首次同步流程
设计思想：保存上一次同步相关的文件信息，为下一次增量同步做准别"""

    def __init__(self, skills_dir: str | Path | None = None, sandbox_backend=None):
        self._skills_dir = Path(skills_dir) if skills_dir else None
        self._sandbox_backend = sandbox_backend
        
        self._file_hashes: dict[str, str] = {}
        
        self._last_synced_files: set[str] = set()

        
        self._first_sync_done = False
        self.tools = []

    @property
    def name(self) -> str:
        return "SkillsSyncMiddleware"
    """before_agent():同步流程入口
    检查本地Skills目录是否存在，不存在则直接结束
    """
    def before_agent(self, state: Any, runtime: Runtime) -> dict[str, Any] | None:
        
        if not self._skills_dir or not self._skills_dir.exists():
            return None
        """根据是否拥有沙箱后端，选择不同的处理方式 """
        if self._sandbox_backend is not None:
            
            self._sync_to_sandbox()
        else:
            
            self._validate_local_skills()

        return None
   
    def _validate_local_skills(self):
        #这个方法主要检查每个技能目录中有没有Python脚本和依赖文件
        #在本地开放环境中了解技能目录的基本情况
        
        skill_count = 0
        for skill_md in self._skills_dir.rglob("SKILL.md"):
            skill_count += 1
            skill_dir = skill_md.parent
            
            has_scripts = any(skill_dir.glob("*.py"))
            has_deps = (skill_dir / "requirements.txt").exists()
            middleware_logger.debug(
                f"Skill validated: {skill_dir.name} "
                f"(scripts={has_scripts}, deps={has_deps})"
            )
        middleware_logger.info(
            f"Skills validated: {skill_count} skills in {self._skills_dir}"
        )

    def _sync_to_sandbox(self):
        
        if not self._sandbox_backend:
            return

        # 扫描本地文件，遍历本地技能文件，计算每个技能文件的MD5，生成一个字典
        current_files: dict[str, str] = {}  # rel_path → hash
        for file_path in self._skills_dir.rglob("*"):
            if file_path.is_file() and not self._should_skip(file_path):
                rel_path = str(file_path.relative_to(self._skills_dir))
                file_hash = self._compute_hash(file_path)
                current_files[rel_path] = file_hash

        current_file_set = set(current_files.keys())

        # 上传新增或修改的文件
        #将本次计算的哈希值与上一次缓存的哈希值进行比较
        #如果文件发生变化，就读取文件内容
        #然后将文件写入沙箱
        uploaded = 0
        for rel_path, file_hash in current_files.items():
            if self._file_hashes.get(rel_path) != file_hash:
                try:
                    file_path = self._skills_dir / rel_path
                    
                    if self._is_text_file(file_path):
                        content = file_path.read_text(encoding="utf-8")
                    else:
                        content = file_path.read_bytes()

                    remote_path = f"/skills/{rel_path}"
                    self._sandbox_backend.write_file(remote_path, content)
                    uploaded += 1
                except Exception as e:
                    middleware_logger.error(f"Failed to sync {rel_path}: {e}")

        # 通过两个集合相减，找出上次存在，这次不存在的文件
        #然后尝试删除沙箱中对应的文件
        deleted = 0
        removed_files = self._last_synced_files - current_file_set
        for rel_path in removed_files:
            try:
                remote_path = f"/skills/{rel_path}"
                self._sandbox_backend.rm(remote_path)
                deleted += 1
            except Exception as e:
                middleware_logger.warning(f"Failed to remove {rel_path}: {e}")

        # 将本次文件信息保存下来，作为下一次同步时的比较依据
        self._file_hashes.update(current_files)
        
        for rel_path in removed_files:
            self._file_hashes.pop(rel_path, None)
        self._last_synced_files = current_file_set
        self._first_sync_done = True

        # 记录本次上传了多少文件，删除了多少文件
        if uploaded > 0 or deleted > 0:
            middleware_logger.info(
                f"Skills synced: {uploaded} uploaded, {deleted} deleted "
                f"(total: {len(current_files)} files)"
            )
        elif not self._first_sync_done:
            middleware_logger.info(
                f"Skills sync: {len(current_files)} files (no changes)"
            )
#过滤无关文件，判断哪些文件不需要同步
#例如python缓存文件、mac系统文件
    def _should_skip(self, file_path: Path) -> bool:
        
        skip_patterns = {
            "__pycache__", ".pyc", ".pyo", ".git", ".DS_Store",
            "node_modules", ".egg-info",
        }
        name = file_path.name
        return any(pat in name for pat in skip_patterns)
#判断文件类型：根据文件后缀判断它是不是文本文件
    @staticmethod
    def _is_text_file(file_path: Path) -> bool:
        
        text_extensions = {
            ".md", ".txt", ".py", ".yaml", ".yml", ".json",
            ".csv", ".toml", ".cfg", ".ini", ".sh", ".bash",
            ".js", ".ts", ".html", ".css", ".xml", ".rst",
        }
        return file_path.suffix.lower() in text_extensions
#计算单个文件哈希
    @staticmethod
    def _compute_hash(file_path: Path) -> str:
        
        return hashlib.md5(file_path.read_bytes()).hexdigest()
    #计算整个技能目录的哈希：用一个哈希值判断整个技能是否发生变化
    def compute_skill_folder_hash(self, skill_dir: Path) -> str:
        
        if not skill_dir.is_dir():
            return ""
        folder_hash = hashlib.md5()
        for file_path in sorted(skill_dir.rglob("*")):
            if file_path.is_file() and not self._should_skip(file_path):
                rel = str(file_path.relative_to(skill_dir))
                file_hash = self._compute_hash(file_path)
                folder_hash.update(f"{rel}:{file_hash}".encode())
        return folder_hash.hexdigest()
#以前的同步记录不可信了，把记录全部清空，下次重新上传所有符合条件的Skills文件
    def invalidate(self):
        
        self._file_hashes.clear()
        self._last_synced_files.clear()
        self._first_sync_done = False
        middleware_logger.info("SkillsSync cache invalidated, will full sync next time")
