"""用独立 Redis 验证跨实例限流和后台偏好消费者。"""
import asyncio
import os
import shutil
import subprocess
import time
import uuid
from unittest.mock import Mock

import pytest
import redis

from scripts.temp_mongo import local_port
from src.agent.memory import preference_worker as worker
from src.api_view.rate_limit import RedisTokenBucketLimiter


@pytest.fixture
def redis_url(tmp_path):
    if os.getenv("TEST_REDIS_PORT"):
        yield f"redis://127.0.0.1:{int(os.environ['TEST_REDIS_PORT'])}/0"
        return
    binary = shutil.which("redis-server")
    if not binary:
        pytest.skip("需要 redis-server 或临时库 TEST_REDIS_PORT")
    port = local_port()
    url = f"redis://127.0.0.1:{port}/0"
    process = subprocess.Popen(
        [binary, "--bind", "127.0.0.1", "--port", str(port), "--save", "", "--appendonly", "no"],
        cwd=tmp_path, stdout=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    try:
        with redis.Redis.from_url(url, socket_timeout=1, protocol=2) as client:
            for _ in range(100):
                if process.poll() is not None:
                    pytest.fail("Redis 子进程提前退出")
                try:
                    if client.ping():
                        break
                except redis.ConnectionError:
                    time.sleep(0.05)
            else:
                pytest.fail("等待 Redis 启动超时")
        yield url
    finally:
        process.terminate()
        process.wait(timeout=10)


def test_shared_limits_and_preference_delivery(redis_url, monkeypatch):
    key = uuid.uuid4().hex
    first = RedisTokenBucketLimiter(redis_url, 1, 1)
    second = RedisTokenBucketLimiter(redis_url, 1, 1)
    try:
        assert first.allow(f"{key}:u")[0]
        assert not second.allow(f"{key}:u")[0]
        assert second.allow(f"{key}:v")[0]
    finally:
        first._client.close()
        second._client.close()

    merge = Mock()
    store = object()
    monkeypatch.setattr(worker, "REDIS_URL", redis_url)
    monkeypatch.setattr(worker, "_QUEUE_KEY", "test:" + key)
    monkeypatch.setattr(worker, "merge_user_preferences", merge)

    async def verify():
        assert await worker.ensure_worker(store)
        try:
            assert worker._use_redis
            assert await worker.enqueue("tenant1", "buyer", {"preferred_output": "table"})
            async with asyncio.timeout(5):
                while not merge.called:
                    await asyncio.sleep(0.01)
            merge.assert_called_once_with(store, "buyer", {"preferred_output": "table"}, "tenant1")
        finally:
            await worker.stop_worker()

    asyncio.run(verify())
