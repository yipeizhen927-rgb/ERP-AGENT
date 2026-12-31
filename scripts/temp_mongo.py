"""为本地演示及集成测试创建独立的、只监听回环地址的 MongoDB 子进程。"""
import shutil
import socket
import subprocess
from contextlib import contextmanager
from tempfile import TemporaryDirectory

from pymongo import MongoClient


def local_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


@contextmanager
def temporary_mongo():
    binary = shutil.which("mongod")
    if not binary:
        raise RuntimeError("请将 mongod 加入 PATH，演示不会连接现有数据库")
    port = local_port()
    uri = f"mongodb://127.0.0.1:{port}/?directConnection=true"
    with TemporaryDirectory(prefix="procurement-") as root:
        process = subprocess.Popen(
            [binary, "--dbpath", root, "--port", str(port), "--bind_ip", "127.0.0.1",
             "--wiredTigerCacheSizeGB", "0.25", "--quiet"],
            stdout=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        try:
            with MongoClient(uri, serverSelectionTimeoutMS=18000) as client:
                client.admin.command("ping")
            yield uri
        finally:
            process.terminate()
            process.wait(timeout=15)
