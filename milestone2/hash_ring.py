import bisect
import hashlib
from typing import Dict, Iterable, List, Optional, Tuple


def _hash(value: str) -> int:
    return int.from_bytes(hashlib.md5(value.encode("utf-8")).digest()[:8], "big")


class ConsistentHashRing:
    def __init__(self, nodes: Iterable[str] = (), vnodes: int = 100):
        self.vnodes = vnodes
        self._ring: List[Tuple[int, str]] = []  
        self._hashes: List[int] = []
        self._nodes: set = set()
        for node in nodes:
            self.add_node(node)

    @property
    def nodes(self) -> List[str]:
        return sorted(self._nodes)

    def __len__(self) -> int:
        return len(self._nodes)

    def __contains__(self, node: str) -> bool:
        return node in self._nodes

    def add_node(self, node: str) -> None:
        if node in self._nodes:
            return
        self._nodes.add(node)
        for i in range(self.vnodes):
            bisect.insort(self._ring, (_hash(f"{node}#{i}"), node))
        self._hashes = [h for h, _ in self._ring]

    def remove_node(self, node: str) -> None:
        if node not in self._nodes:
            return
        self._nodes.discard(node)
        self._ring = [(h, n) for h, n in self._ring if n != node]
        self._hashes = [h for h, _ in self._ring]

    def get_node(self, key: str) -> Optional[str]:
        if not self._ring:
            return None
        idx = bisect.bisect_right(self._hashes, _hash(key)) % len(self._ring)
        return self._ring[idx][1]

    def copy(self) -> "ConsistentHashRing":
        clone = ConsistentHashRing(vnodes=self.vnodes)
        clone._ring = list(self._ring)
        clone._hashes = list(self._hashes)
        clone._nodes = set(self._nodes)
        return clone

    def distribution(self, keys: Iterable[str]) -> Dict[str, int]:
        counts = {n: 0 for n in self._nodes}
        for k in keys:
            counts[self.get_node(k)] += 1
        return counts
