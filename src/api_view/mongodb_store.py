import json
from typing import Any, Optional, Sequence
from datetime import datetime

from pymongo import MongoClient
from langgraph.store.base import BaseStore, Item, Op, GetOp, PutOp, SearchOp, ListNamespacesOp

from ..agent.log_utils import web_logger


class MongoDBStore(BaseStore):


    def __init__(
        self,
        uri: str = "mongodb://localhost:27017",
        db_name: str = "erp_agent",
        collection_name: str = "langgraph_store",
    ):
        super().__init__()
        self._client = MongoClient(uri, serverSelectionTimeoutMS=5000)
        self._db = self._client[db_name]
        self._collection = self._db[collection_name]


        self._collection.create_index([("namespace", 1), ("key", 1)], unique=True)
        self._collection.create_index("updated_at")

        web_logger.info(
            f"MongoDBStore initialized: {db_name}.{collection_name}"
        )

    def _namespace_key(self, namespace: tuple[str, ...], key: str) -> str:

        ns_str = "::".join(namespace)
        return f"{ns_str}::{key}"


    def get(self, namespace: tuple[str, ...], key: str) -> Optional[Item]:

        doc_id = self._namespace_key(namespace, key)
        doc = self._collection.find_one({"_id": doc_id})
        if doc is None:
            return None
        return self._doc_to_item(doc)

    def put(self, namespace: tuple[str, ...], key: str, value: Any) -> Item:

        doc_id = self._namespace_key(namespace, key)
        now = datetime.now().isoformat()

        doc = {
            "_id": doc_id,
            "namespace": list(namespace),
            "key": key,
            "value": self._serialize_value(value),
            "created_at": now,
            "updated_at": now,
        }


        self._collection.update_one(
            {"_id": doc_id},
            {
                "$set": {
                    "namespace": list(namespace),
                    "key": key,
                    "value": self._serialize_value(value),
                    "updated_at": now,
                },
                "$setOnInsert": {"created_at": now},
            },
            upsert=True,
        )

        return Item(
            namespace=namespace,
            key=key,
            value=value,
            created_at=datetime.fromisoformat(self._collection.find_one({"_id": doc_id})["created_at"]),
            updated_at=datetime.fromisoformat(now),
        )

    def search(
        self,
        namespace_prefix: tuple[str, ...],
        *,
        filter: Optional[dict] = None,
        limit: int = 100,
        offset: int = 0,
    ) -> list[Item]:

        query = {f"namespace.{i}": part for i, part in enumerate(namespace_prefix)}

        if filter:

            for k, v in filter.items():
                query[f"value.{k}"] = v

        cursor = (
            self._collection.find(query)
            .sort("updated_at", -1)
            .skip(offset)
            .limit(limit)
        )

        return [self._doc_to_item(doc) for doc in cursor]

    def delete(self, namespace: tuple[str, ...], key: str) -> None:

        doc_id = self._namespace_key(namespace, key)
        self._collection.delete_one({"_id": doc_id})

    def list_namespaces(
        self,
        *,
        prefix: Optional[tuple[str, ...]] = None,
        max_depth: Optional[int] = None,
    ) -> list[tuple[str, ...]]:

        query = {}
        if prefix:
            query = {f"namespace.{i}": part for i, part in enumerate(prefix)}

        namespaces = set()
        for doc in self._collection.find(query, {"namespace": 1}):
            ns = tuple(doc.get("namespace", []))
            if max_depth:
                ns = ns[:max_depth]
            namespaces.add(ns)

        return sorted(namespaces)


    async def aget(self, namespace: tuple[str, ...], key: str) -> Optional[Item]:
        return self.get(namespace, key)

    async def aput(self, namespace: tuple[str, ...], key: str, value: Any) -> Item:
        return self.put(namespace, key, value)

    async def asearch(
        self,
        namespace_prefix: tuple[str, ...],
        *,
        filter: Optional[dict] = None,
        limit: int = 100,
        offset: int = 0,
    ) -> list[Item]:
        return self.search(namespace_prefix, filter=filter, limit=limit, offset=offset)

    async def adelete(self, namespace: tuple[str, ...], key: str) -> None:
        return self.delete(namespace, key)

    async def alist_namespaces(
        self,
        *,
        prefix: Optional[tuple[str, ...]] = None,
        max_depth: Optional[int] = None,
    ) -> list[tuple[str, ...]]:
        return self.list_namespaces(prefix=prefix, max_depth=max_depth)


    def batch(self, ops: Sequence[Op]) -> list[Any]:

        results = []
        for op in ops:
            if isinstance(op, GetOp):
                results.append(self.get(op.namespace, op.key))
            elif isinstance(op, PutOp):
                if op.value is None:
                    self.delete(op.namespace, op.key)
                else:
                    self.put(op.namespace, op.key, dict(op.value))
                results.append(None)
            elif isinstance(op, SearchOp):
                results.append(self.search(op.namespace_prefix, filter=op.filter, limit=op.limit, offset=op.offset))
            elif isinstance(op, ListNamespacesOp):
                namespaces = self.list_namespaces(max_depth=op.max_depth)
                for condition in op.match_conditions or ():
                    if condition.match_type == "prefix":
                        namespaces = [ns for ns in namespaces if len(ns) >= len(condition.path) and all(p == "*" or p == ns[i] for i, p in enumerate(condition.path))]
                    elif condition.match_type == "suffix":
                        namespaces = [ns for ns in namespaces if len(ns) >= len(condition.path) and all(p == "*" or p == ns[len(ns) - len(condition.path) + i] for i, p in enumerate(condition.path))]
                results.append(namespaces[op.offset:op.offset + op.limit])
            else:
                raise TypeError(f"Unsupported store operation: {type(op).__name__}")
        return results

    async def abatch(self, ops: Sequence[Op]) -> list[Any]:
        return self.batch(ops)


    @staticmethod
    def _serialize_value(value: Any) -> Any:

        if isinstance(value, (str, int, float, bool, type(None))):
            return value
        if isinstance(value, dict):
            return value
        if isinstance(value, (list, tuple)):
            return list(value)

        return str(value)

    @staticmethod
    def _doc_to_item(doc: dict) -> Item:

        namespace = tuple(doc.get("namespace", []))
        return Item(
            namespace=namespace,
            key=doc.get("key", ""),
            value=doc.get("value"),
            created_at=datetime.fromisoformat(doc["created_at"]),
            updated_at=datetime.fromisoformat(doc["updated_at"]),
        )

    @staticmethod
    def _ns_prefix_pattern(prefix: tuple[str, ...]) -> str:

        escaped = [p.replace(".", "\\.").replace("[", "\\[").replace("]", "\\]") for p in prefix]
        return "^" + "\\.".join(escaped) if escaped else ""

    def close(self):

        if self._client:
            self._client.close()
            self._client = None
