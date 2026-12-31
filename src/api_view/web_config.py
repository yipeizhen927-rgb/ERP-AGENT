import os
from motor.motor_asyncio import AsyncIOMotorClient
from ..agent.env_utils import get_env

MONGODB_URI = get_env("MONGODB_URI", "mongodb://localhost:27017")
MONGODB_DB_NAME = get_env("MONGODB_DB_NAME", "erp_agent")


_client: AsyncIOMotorClient = None


def get_mongo_client() -> AsyncIOMotorClient:

    global _client
    if _client is None:
        _client = AsyncIOMotorClient(MONGODB_URI)
    return _client


def get_db():

    return get_mongo_client()[MONGODB_DB_NAME]


async def close_mongo_client():

    global _client
    if _client:
        _client.close()
        _client = None
