import asyncio
import time
from collections import deque
from dataclasses import dataclass
from typing import Deque, Dict, List, Optional, Tuple


@dataclass
class ConnectionSnapshot:
    conn_id: str
    dest_host: str
    dest_port: int
    created_at: float
    up_bytes: int
    down_bytes: int
    up_rate: float
    down_rate: float
    lifetime: float


@dataclass
class StatsSnapshot:
    timestamp: float
    total_connections: int
    active_connections: int
    total_up: int
    total_down: int
    up_rate: float
    down_rate: float
    connections: List[ConnectionSnapshot]


class _ConnState:
    __slots__ = (
        "dest_host",
        "dest_port",
        "created_at",
        "up_bytes",
        "down_bytes",
        "buckets",
    )

    def __init__(self, dest_host: str, dest_port: int, created_at: float) -> None:
        self.dest_host = dest_host
        self.dest_port = dest_port
        self.created_at = created_at
        self.up_bytes = 0
        self.down_bytes = 0
        self.buckets: Deque[Tuple[int, int, int]] = deque()


class StatsManager:
    """Collects per-connection and global traffic metrics."""

    def __init__(self, window_seconds: int = 10) -> None:
        self._window_seconds = window_seconds
        self._lock = asyncio.Lock()
        self._connections: Dict[str, _ConnState] = {}
        self._total_up = 0
        self._total_down = 0
        self._total_connections = 0
        self._global_buckets: Deque[Tuple[int, int, int]] = deque()

    async def on_conn_start(self, conn_id: str, dest_host: str, dest_port: int) -> None:
        now = time.time()
        async with self._lock:
            self._connections[conn_id] = _ConnState(dest_host, dest_port, now)
            self._total_connections += 1

    async def on_conn_bytes(
        self, conn_id: str, up_bytes: int = 0, down_bytes: int = 0
    ) -> None:
        now = time.time()
        bucket = int(now)
        async with self._lock:
            state = self._connections.get(conn_id)
            if not state:
                return
            state.up_bytes += up_bytes
            state.down_bytes += down_bytes
            self._total_up += up_bytes
            self._total_down += down_bytes
            self._update_bucket(state.buckets, bucket, up_bytes, down_bytes)
            self._update_bucket(self._global_buckets, bucket, up_bytes, down_bytes)

    async def on_conn_close(self, conn_id: str) -> None:
        async with self._lock:
            self._connections.pop(conn_id, None)

    async def get_snapshot(self) -> StatsSnapshot:
        now = time.time()
        cutoff = int(now) - self._window_seconds
        async with self._lock:
            self._prune(self._global_buckets, cutoff)
            connections: List[ConnectionSnapshot] = []
            for cid, state in self._connections.items():
                self._prune(state.buckets, cutoff)
                up_rate, down_rate = self._bucket_rate(state.buckets, now)
                connections.append(
                    ConnectionSnapshot(
                        conn_id=cid,
                        dest_host=state.dest_host,
                        dest_port=state.dest_port,
                        created_at=state.created_at,
                        up_bytes=state.up_bytes,
                        down_bytes=state.down_bytes,
                        up_rate=up_rate,
                        down_rate=down_rate,
                        lifetime=max(0.0, now - state.created_at),
                    )
                )
            up_rate, down_rate = self._bucket_rate(self._global_buckets, now)
            snapshot = StatsSnapshot(
                timestamp=now,
                total_connections=self._total_connections,
                active_connections=len(self._connections),
                total_up=self._total_up,
                total_down=self._total_down,
                up_rate=up_rate,
                down_rate=down_rate,
                connections=sorted(connections, key=lambda c: c.created_at, reverse=True),
            )
        return snapshot

    def _update_bucket(
        self, buckets: Deque[Tuple[int, int, int]], bucket: int, up: int, down: int
    ) -> None:
        if not buckets or buckets[-1][0] != bucket:
            buckets.append((bucket, up, down))
        else:
            last_bucket, last_up, last_down = buckets.pop()
            buckets.append((last_bucket, last_up + up, last_down + down))

    def _prune(self, buckets: Deque[Tuple[int, int, int]], cutoff: int) -> None:
        while buckets and buckets[0][0] < cutoff:
            buckets.popleft()

    def _bucket_rate(
        self, buckets: Deque[Tuple[int, int, int]], now: float
    ) -> Tuple[float, float]:
        if not buckets:
            return 0.0, 0.0
        first_ts = buckets[0][0]
        window = max(1.0, min(self._window_seconds, now - first_ts + 1))
        up = sum(b[1] for b in buckets)
        down = sum(b[2] for b in buckets)
        return up / window, down / window
