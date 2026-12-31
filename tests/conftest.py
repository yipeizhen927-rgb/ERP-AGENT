"""集成测试只使用本机临时 MongoDB，不读取业务连接串。"""
import os
import shutil
import uuid

import pytest
from pymongo import MongoClient
from scripts.temp_mongo import temporary_mongo


@pytest.fixture(scope="session")
def mongo_uri():
    # CI 使用独立的 MongoDB service；本地在随机端口启动独立子进程。
    if os.getenv("TEST_MONGO_PORT"):
        port = int(os.environ["TEST_MONGO_PORT"])
        yield f"mongodb://127.0.0.1:{port}/?directConnection=true"
        return
    binary = shutil.which("mongod")
    if not binary:
        pytest.skip("需 mongod 或临时库 TEST_MONGO_PORT")
    with temporary_mongo() as uri:
        yield uri


@pytest.fixture
def mongo_db(mongo_uri, monkeypatch):
    from src.api_view import web_config
    from src.mcp_server import idempotency

    name = "test_procurement_" + uuid.uuid4().hex
    for module in (web_config, idempotency):
        monkeypatch.setattr(module, "MONGODB_URI", mongo_uri)
        monkeypatch.setattr(module, "MONGODB_DB_NAME", name)
    store = idempotency.IdempotencyStore()
    monkeypatch.setattr(idempotency, "idempotency_store", store)
    with MongoClient(mongo_uri) as client:
        try:
            yield client[name]
        finally:
            store.close()
            client.drop_database(name)


@pytest.fixture
def order():
    return {
        "orderNumber": "PO20261227001", "supplierId": 8,
        "expectedDeliveryDate": "2027-01-12", "warehouseLocation": "一号仓",
        "orderDetail": [{"partId": 23, "quantity": 3, "unitPrice": 0.1}],
    }
