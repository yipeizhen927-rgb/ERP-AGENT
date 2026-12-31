
import time
import threading
from typing import Dict, Optional
from datetime import datetime, timedelta

from .custom_opensandbox import CustomOpenSandbox
from .sandbox_setup import create_and_setup_sandbox, SandboxConfig, create_secure_sandbox
from ..log_utils import sandbox_logger

#定义沙箱管理过程中可能出现的五种状态
class SandboxState:#集中管理沙箱状态名称的类
    WARM = "warm"     #已准备好，等待使用
    CLAIMED = "claimed"#已分配给用户
    CACHED = "cached" #分配关系已保存
    CREATING = "creating" #正在创建沙箱
    DESTROYED = "destroyed"#已销毁




#为每个沙箱建立一份档案
class SandboxEntry:

    def __init__(
        self,
        sandbox: CustomOpenSandbox,
        user_id: str = "",
        state: str = SandboxState.WARM,#表示如果没有传入状态，就默认是WARM，也就是空闲，等待认领
    ):#创建沙箱档案
        self.sandbox = sandbox
        self.user_id = user_id#这三行把传入的参数保存为对象属性
        self.state = state
        self.created_at = datetime.now()#档案创建的时间
        self.claimed_at: Optional[datetime] = None#沙箱被用户认领的时间
        self.last_active_at = datetime.now() #最近一次活动的时间

    def touch(self):#更新最近活动时间
        self.last_active_at = datetime.now()

    @property
    def container_name(self) -> str:
        return self.sandbox.container_name

    @property
    def container_id(self) -> str:
        return self.sandbox.container_id

    def is_healthy(self) -> bool:#检查容器是否正常
        return self.sandbox.ping()

    def to_dict(self) -> dict:#把沙箱档案里的信息整理成Python字典
        return {
            "container_name": self.container_name,
            "container_id": self.container_id,
            "user_id": self.user_id,
            "state": self.state,
            "created_at": self.created_at.isoformat(),
            "claimed_at": self.claimed_at.isoformat() if self.claimed_at else None,
            "last_active_at": self.last_active_at.isoformat(),
        }






class SandboxManager:#沙箱管理器：统一管理多个沙箱及其档案
                     #而上一个sandboxentry：管理一个沙箱的档案

    _instance: Optional['SandboxManager'] = None#保存唯一的管理器实例，最开始为None

    def __new__(cls): #负责创建对象
        if cls._instance is None:
            cls._instance = super().__new__(cls)
            cls._instance._initialized = False
        return cls._instance

    def __init__(#负责初始化对象
        self,
        warm_pool_size: int = 2,
        idle_timeout_minutes: int = 30,
    ):
        if self._initialized:
            return #第一次没有初始化，不执行return，执行下面的代码
                   #第二次，初始化过了，执行return
        self._initialized = True

        self._entries: Dict[str, SandboxEntry] = {}
        self._user_map: Dict[str, str] = {}

        self._warm_pool_size = warm_pool_size
        self._idle_timeout = timedelta(minutes=idle_timeout_minutes)
        self._lock = threading.Lock()

        sandbox_logger.info(
            f"SandboxManager initialized (warm_pool={warm_pool_size}, "
            f"idle_timeout={idle_timeout_minutes}min)"
        )






    def ensure_warm_pool(self):#保证有足够的空闲沙箱
        with self._lock:#前面self._lock = threading.lock()是创建这把锁，现在with self.lock()是使用这把锁
            warm_count = sum(
                1 for e in self._entries.values()
                if e.state == SandboxState.WARM #每找到一个空闲沙箱，就加一
            )

            needed = self._warm_pool_size - warm_count
            if needed <= 0:
                return   #如果不缺沙箱，直接return，不继续执行此函数下面的所有代码

            sandbox_logger.info(f"Warm pool refill: need {needed} more containers")

        for i in range(needed):
            try:
                entry = self._create_warm_container()
                with self._lock:
                    self._entries[entry.container_name] = entry
                sandbox_logger.info(
                    f"Warm pool container created: {entry.container_name}"
                )
            except Exception as e:
                sandbox_logger.error(f"Failed to create warm pool container: {e}")



#创建一个预热容器

    def _create_warm_container(self) -> SandboxEntry:
        ts = int(time.time() * 1000) % 100000
        name = f"erp-sandbox-warm-{ts}"#得到一个动态生成的容器名称

        config = SandboxConfig(name=name, runtimes=["python"])#创建和配置Docker沙箱
        sandbox = create_secure_sandbox(config)
        sandbox.execute("mkdir -p /workspace /skills /data /analysis /output")#创建文件夹

        return SandboxEntry(sandbox=sandbox, state=SandboxState.WARM)#创建sandboxentry档案






    def get_sandbox(self, user_id: str) -> CustomOpenSandbox:
        with self._lock:
            container_name = self._user_map.get(user_id)

            if container_name and container_name in self._entries:  #用户已经有健康沙箱——>直接返回，不创建新容器
                entry = self._entries[container_name]

                if entry.is_healthy():
                    entry.touch()
                    sandbox_logger.debug(f"Returning existing sandbox for {user_id}")
                    return entry.sandbox
                else:
                    sandbox_logger.warning(
                        f"Sandbox unhealthy for {user_id}, will rebuild"
                    )
                    self._remove_entry(entry)

        claimed = self._claim_from_warm_pool(user_id)#用户没有可以复用的沙箱，但预热池有空闲容器，领取后直接返回
        if claimed:
            return claimed

        restored = self._restore_from_mongodb(user_id)#前两步没有可用沙箱，但数据库记录能帮助恢复原有容器连接
        if restored:
            return restored

        sandbox_logger.info(f"No warm/cached sandbox for {user_id}, creating new")
        return self._create_for_user(user_id)#前面三种方式都失败，创建一个新沙箱




#从预热池中找到一个空闲且正常的Docker沙箱，分配给用户，并返回沙箱对象。（取出已有对象，并修改属性）
    def _claim_from_warm_pool(self, user_id: str) -> Optional[CustomOpenSandbox]:
        with self._lock:
            for entry in self._entries.values():
                if entry.state == SandboxState.WARM and entry.is_healthy():
                    entry.user_id = user_id
                    entry.state = SandboxState.CLAIMED
                    entry.claimed_at = datetime.now()
                    entry.touch()
                    self._user_map[user_id] = entry.container_name

                    sandbox_logger.info(
                        f"Claimed warm sandbox {entry.container_name} for {user_id}"
                    )

                    self._persist_to_mongodb(entry)

                    threading.Thread(
                        target=self.ensure_warm_pool,
                        daemon=True,
                    ).start()

                    return entry.sandbox

        return None



#为用户创建专属Docker沙箱，创建新对象，并把它登记到字典里
    def _create_for_user(self, user_id: str) -> CustomOpenSandbox:
        safe_user_id = "".join(c if c.isalnum() else "_" for c in user_id)## 将用户ID中的非字母数字字符替换为下划线，用于生成容器名称
        name = f"erp-sandbox-{safe_user_id}-{int(time.time()) % 10000}"#生成容器名称

        config = SandboxConfig(name=name, runtimes=["python"])
        sandbox = create_secure_sandbox(config)#此三行，创建沙箱
        sandbox.execute("mkdir -p /workspace /skills /data /analysis /output")

        entry = SandboxEntry(
            sandbox=sandbox,
            user_id=user_id,
            state=SandboxState.CLAIMED,
        )
        entry.claimed_at = datetime.now()

        with self._lock:
            self._entries[name] = entry
            self._user_map[user_id] = name

        self._persist_to_mongodb(entry)
        sandbox_logger.info(f"New sandbox created for {user_id}: {name}")
        return sandbox





    def _persist_to_mongodb(self, entry: SandboxEntry):
        """将沙箱映射持久化到 MongoDB"""
        try:
            from pymongo import MongoClient#导入MongoDB客户端
            import os#读取环境变量
            mongo_uri = os.getenv("MONGODB_URI", "mongodb://localhost:27017")
            #先看看系统有没有配置MONGODB_URI，如果有，就用它的值，如果没有，就使用默认地址
            db_name = os.getenv("MONGODB_DB_NAME", "erp_agent")

            client = MongoClient(mongo_uri, serverSelectionTimeoutMS=3000)#黄色部分：寻找可用服务器的超时时间是3000毫秒
            #创建一个用于连接和操作MongDB的客户端对象
            db = client[db_name]#获取名字为“db_name”的数据库对象

            db.sandbox_cache.update_one(
                {"user_id": entry.user_id},#在sandboxcache集合中，根据用户ID查找记录；如果找到了就更新，如果没找到，就新增一条
                {"$set": entry.to_dict()},
                upsert=True,
            )
            entry.state = SandboxState.CACHED#数据库写入成功后，将内存里的档案状态改为已缓存状态
            client.close()
            sandbox_logger.debug(f"Persisted sandbox cache for {entry.user_id}")
        except Exception as e:
            sandbox_logger.warning(f"Failed to persist sandbox cache: {e}")









    '''根据 user_id 查询 MongoDB
           ↓
       有记录吗？
       ↙      ↘
     没有      有
      ↓        ↓
 return None   获取容器名称
               ↓
           查找 Docker 容器
               ↓
       容器正常运行吗？
         ↙         ↘
        是          否
        ↓           ↓
   创建 Python    清理旧缓存
   沙箱包装对象      ↓
        ↓       return None
   return sandbox'''
#与_persist_from_mongodb()是一对相反函数
    def _restore_from_mongodb(self, user_id: str) -> Optional[CustomOpenSandbox]:
        try:
            from pymongo import MongoClient
            import os
            import docker
            mongo_uri = os.getenv("MONGODB_URI", "mongodb://localhost:27017")
            db_name = os.getenv("MONGODB_DB_NAME", "erp_agent")

            client = MongoClient(mongo_uri, serverSelectionTimeoutMS=3000)
            db = client[db_name]

            doc = db.sandbox_cache.find_one({"user_id": user_id})
            client.close()#根据user_id查找

            if not doc:
                return None

            container_name = doc.get("container_name", "")
            sandbox_logger.info(#这三行，是从查询结果doc中读取容器名称
                f"Found cached sandbox mapping: {user_id} -> {container_name}"
            )

            docker_client = docker.from_env()#它会创建一个Docker SDK客户端，通过环境配置连接Docker服务。
            try:
                container = docker_client.containers.get(container_name)#根据容器名称获取对应的Docker容器对象
                if container.status == "running":
                    sandbox = CustomOpenSandbox(container_name=container_name)#创建一个新的Python CustomOpenSandbox对象，让它连接刚刚找到的现有Docker容器
                    entry = SandboxEntry(
                        sandbox=sandbox,
                        user_id=user_id,  #创建一份新的Python沙箱档案，Docker容器是旧的，但CustomOpenSandbox和SandboxEntry对象是新建的
                        state=SandboxState.CACHED,
                    )
                    entry.claimed_at = datetime.now()

                    with self._lock:
                        self._entries[container_name] = entry
                        self._user_map[user_id] = container_name

                    sandbox_logger.info(
                        f"Restored sandbox from MongoDB cache: {container_name}"
                    )
                    return sandbox
                else:
                    sandbox_logger.info(
                        f"Cached container not running ({container.status}), cleaning cache"
                    )
                    self._cleanup_mongodb_cache(user_id)
            except docker.errors.NotFound:   #是Docker SDK中的一种异常类型，意思是按找容器名称查找时，没有找到对应的Docker容器
                sandbox_logger.info(
                    f"Cached container not found, cleaning cache"
                )
                self._cleanup_mongodb_cache(user_id)
            finally:
                docker_client.close()

        except Exception as e:
            sandbox_logger.warning(f"Failed to restore from MongoDB cache: {e}")

        return None




#清理失效的沙箱记录
    def _cleanup_mongodb_cache(self, user_id: str):
        try:
            from pymongo import MongoClient
            import os
            mongo_uri = os.getenv("MONGODB_URI", "mongodb://localhost:27017")
            db_name = os.getenv("MONGODB_DB_NAME", "erp_agent")

            client = MongoClient(mongo_uri, serverSelectionTimeoutMS=3000)
            db = client[db_name]
            db.sandbox_cache.delete_one({"user_id": user_id})
            client.close()
        except Exception as e:
            sandbox_logger.warning(f"Failed to cleanup MongoDB cache: {e}")







#重新创建用户沙箱
    def rebuild(self, user_id: str = "default_user") -> CustomOpenSandbox:
        with self._lock:
            container_name = self._user_map.get(user_id)#找到用户原来的沙箱
            if container_name and container_name in self._entries:
                entry = self._entries[container_name]#获取沙箱档案
                self._remove_entry(entry)#清理旧沙箱

        return self._create_for_user(user_id)#创建新的用户沙箱



#-------销毁操作--------
    def destroy_user_sandbox(self, user_id: str):#销毁某个用户的沙箱
        with self._lock:
            container_name = self._user_map.pop(user_id, None)
            if container_name and container_name in self._entries:
                entry = self._entries[container_name]
                self._remove_entry(entry)
                self._cleanup_mongodb_cache(user_id)
                sandbox_logger.info(f"Sandbox destroyed for user: {user_id}")

    def destroy_all(self):#销毁全部沙箱
        with self._lock:
            for entry in list(self._entries.values()):
                try:
                    entry.sandbox.destroy_container()
                except Exception:
                    pass
            self._entries.clear()
            self._user_map.clear()
        sandbox_logger.info("All sandboxes destroyed")





#--------自动维护---------
    def cleanup_idle_sandboxes(self):#回收超时沙箱
        now = datetime.now()
        with self._lock:
            for entry in list(self._entries.values()):
                if entry.state in (SandboxState.CLAIMED, SandboxState.CACHED):
                    idle_time = now - entry.last_active_at
                    if idle_time > self._idle_timeout:
                        sandbox_logger.info(
                            f"Reclaiming idle sandbox: {entry.container_name} "
                            f"(idle {idle_time.total_seconds()/60:.0f}min)"
                        )
                        user_id = entry.user_id
                        self._remove_entry(entry)
                        if user_id:
                            self._user_map.pop(user_id, None)
                            self._cleanup_mongodb_cache(user_id)

    def get_active_container(self, user_id: str = "default_user") -> Optional[str]:#查询用户的健康容器
        with self._lock:
            container_name = self._user_map.get(user_id)
            if container_name and container_name in self._entries:
                entry = self._entries[container_name]
                if entry.is_healthy():
                    return entry.container_id
        return None

    def health_check_all(self):#检查所有沙箱的健康状态
        with self._lock:
            unhealthy = []
            for name, entry in self._entries.items():
                if not entry.is_healthy():
                    unhealthy.append(entry)

        for entry in unhealthy:
            sandbox_logger.warning(
                f"Unhealthy sandbox detected: {entry.container_name} "
                f"(user={entry.user_id})"
            )
            if entry.user_id:
                self.rebuild(entry.user_id)
#-------底层清理--------
    def _remove_entry(self, entry: SandboxEntry):#其他函数可以调用它清理单个沙箱条目
        try:
            entry.sandbox.destroy_container()
        except Exception:
            pass
        entry.state = SandboxState.DESTROYED
        self._entries.pop(entry.container_name, None)
        if entry.user_id:
            self._user_map.pop(entry.user_id, None)


sandbox_manager = SandboxManager()
 
























