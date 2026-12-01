import threading
from typing import Any, Dict, List, Optional, Tuple

NO_SORT_KEY = ""  


class InMemoryStore:
    def __init__(self) -> None:
        self._data: Dict[str, Dict[str, Dict[str, Any]]] = {}
        self._lock = threading.Lock()

    def put(self, table: str, pk: str, sk: Optional[str], value: Any) -> None:
        with self._lock:
            self._data.setdefault(table, {}).setdefault(pk, {})[sk or NO_SORT_KEY] = value

    def get(self, table: str, pk: str, sk: Optional[str]) -> Optional[Any]:
        return self._data.get(table, {}).get(pk, {}).get(sk or NO_SORT_KEY)

    def exists(self, table: str, pk: str, sk: Optional[str]) -> bool:
        return (sk or NO_SORT_KEY) in self._data.get(table, {}).get(pk, {})

    def delete(self, table: str, pk: str, sk: Optional[str]) -> bool:
        with self._lock:
            partition = self._data.get(table, {}).get(pk)
            if partition is None or (sk or NO_SORT_KEY) not in partition:
                return False
            del partition[sk or NO_SORT_KEY]
            if not partition:
                del self._data[table][pk]
            return True

    def query(
        self,
        table: str,
        pk: str,
        sk_from: Optional[str] = None,
        sk_to: Optional[str] = None,
        limit: int = 100,
    ) -> List[Dict[str, Any]]:
        partition = dict(self._data.get(table, {}).get(pk, {}))  
        items = []
        for sk in sorted(partition):
            if sk_from is not None and sk < sk_from:
                continue
            if sk_to is not None and sk > sk_to:
                break
            items.append({"partition_key": pk, "sort_key": sk or None, "value": partition[sk]})
            if len(items) >= limit:
                break
        return items

    def count(self, table: Optional[str] = None) -> int:
        tables = [table] if table else list(self._data)
        return sum(len(p) for t in tables for p in self._data.get(t, {}).values())

    def drop_table(self, table: str) -> None:
        with self._lock:
            self._data.pop(table, None)


    def partitions(self) -> List[Tuple[str, str]]:
        with self._lock:
            return [(t, pk) for t, parts in self._data.items() for pk in parts]

    def export(self, parts: List[Tuple[str, str]]) -> List[Dict[str, Any]]:
        out = []
        with self._lock:
            for table, pk in parts:
                items = self._data.get(table, {}).get(pk)
                if items:
                    out.append({"table": table, "partition_key": pk, "items": dict(items)})
        return out

    def import_(self, exported: List[Dict[str, Any]]) -> None:
        with self._lock:
            for p in exported:
                self._data.setdefault(p["table"], {}).setdefault(
                    p["partition_key"], {}).update(p["items"])

    def drop(self, parts: List[Tuple[str, str]]) -> None:
        with self._lock:
            for table, pk in parts:
                self._data.get(table, {}).pop(pk, None)
