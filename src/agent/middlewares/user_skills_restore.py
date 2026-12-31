#假设用户通过assign_skill给agent安装了一个自定义技能，例如供应商风险分析技能。
#如果docker沙箱被销毁或重建，原来在docker沙箱中的文件不会保留，因此
#需要将用户自定义的技能持久化保存，并在agent执行前恢复到沙箱中
import hashlib
from typing import Any, Dict

from langchain.agents.middleware import AgentMiddleware, Runtime
from ..log_utils import middleware_logger


class UserSkillsRestoreMiddleware(AgentMiddleware):
    """_store:读取持久化技能，

        _user_id:确定恢复哪个用户的技能
        _sandbox_backend:操作沙箱
        _restored_hashes:记录已恢复文件的哈希
        _restored_skills:记录本次扫描识别出的技能
        """

    def __init__(self, store=None, user_id: str = "default_user", sandbox_backend=None):
        self._store = store
        self._user_id = user_id
        self._sandbox_backend = sandbox_backend
        
        self._restored_hashes: Dict[str, str] = {}
        
        self._restored_skills: set = set()
        self.tools = []

    @property
    def name(self) -> str:
        return "UserSkillsRestoreMiddleware"
    #恢复技能的入口：

    def before_agent(self, state: Any, runtime: Runtime) -> dict[str, Any] | None:
        #agent执行前，首先判断两个条件：
        #1.有没有store？没有就不知道去哪里获取技能
        # 有没有沙箱后端？没有就不知道把技能恢复到哪里
        #如果两者都存在，就调用 _restore_skills 
        if self._store is None or self._sandbox_backend is None:
            return None

        self._restore_skills()
        return None
        """思想：每次Agent执行前都检查是否需要回复的新技能，而不是只在第一次启动时恢复。"""



        #_restore_skills():核心方法
    def _restore_skills(self):
        #第一步，从store中获取用户技能
        try:
            
            namespace = ("persisted-skills", self._user_id)
            try:
                items = self._store.search(namespace)
            except Exception as e:
                middleware_logger.error(
                    f"Failed to search persisted skills: {e}"
                )
                return

            
            if not items:
                middleware_logger.debug(
                    f"No persisted skills for user {self._user_id}"
                )
                return

            restored_count = 0
            skipped_count = 0
            current_skills = set()

            for item in items:
                #提取技能内容并比较哈希
                try:
                    skill_key = getattr(item, "key", None)
                    skill_value = getattr(item, "value", None)
                     #获取每个技能的名称和存储数据
                    if not skill_key or not skill_value:
                        continue#如果其中任何一个为空，跳过当前技能，继续处理下一个技能

                    if not isinstance(skill_value, dict):
                        continue#判断skill_value是否为字典。不过不是字典，也直接跳过。


                    #获取技能文件的具体内容以及需要恢复到沙箱中的路径
                    skill_content = skill_value.get("content", "")
                    skill_path = skill_value.get(
                        "path", f"/skills/custom/{skill_key}"
                    )

                    if not skill_content:
                        continue

                    current_skills.add(skill_key)

                    #计算MD5:
                    content_hash = hashlib.md5(
                        skill_content.encode("utf-8") if isinstance(skill_content, str)
                        else skill_content
                    ).hexdigest()
                    #如果哈希没有变化，就跳过该文件，否则进入恢复流程。
                    if self._restored_hashes.get(skill_path) == content_hash:
                        skipped_count += 1
                        continue  

                    #创建父目录
                    try:
                        dir_path = "/".join(skill_path.rstrip("/").split("/")[:-1])
                        if dir_path:
                            self._sandbox_backend.execute(f"mkdir -p '{dir_path}'")
                    except Exception as e:
                        middleware_logger.error(
                            f"Failed to create directory for {skill_path}: {e}"
                        )
                        continue

                    #如果沙箱中已经存在同名技能文件，先备份旧文件，再进行覆盖
                    if self._sandbox_backend.file_exists(skill_path):
                        
                        backup_path = f"{skill_path}.bak"
                        try:
                            self._sandbox_backend.cp(skill_path, backup_path)
                            middleware_logger.debug(
                                f"Backed up existing skill: {skill_path} -> {backup_path}"
                            )
                        except Exception:
                            pass  

                    # 写入技能文件 
                    """将技能写入沙箱
                       更新哈希缓存
                       增加恢复数量"""
                    self._sandbox_backend.write_file(skill_path, skill_content)
                    self._restored_hashes[skill_path] = content_hash
                    restored_count += 1

                except Exception as e:
                    middleware_logger.error(
                        f"Failed to restore skill '{getattr(item, 'key', 'unknown')}': {e}"
                    )

            #记录恢复结果
            self._restored_skills = current_skills

            if restored_count > 0:
                middleware_logger.info(
                    f"Restored {restored_count} persisted skills for user {self._user_id} "
                    f"(skipped {skipped_count} unchanged)"
                )
            elif skipped_count > 0:
                middleware_logger.debug(
                    f"All persisted skills up to date for {self._user_id} "
                    f"({skipped_count} skills, 0 changes)"
                )

        except Exception as e:
            # 使用 error 级别日志（技能丢失是功能性故障）
            middleware_logger.error(
                f"Skills restore failed for user {self._user_id}: {e}",
                exc_info=True,
            )

    def invalidate(self):
        
        self._restored_hashes.clear()
        self._restored_skills.clear()
        middleware_logger.info("UserSkillsRestore cache invalidated")

    def get_restored_skills(self) -> set:
        
        return set(self._restored_skills)
