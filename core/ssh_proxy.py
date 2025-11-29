import asyncio
import logging
import uuid
from typing import Optional

try:
    import asyncssh
except ImportError:  # pragma: no cover - asyncssh is an external dep
    asyncssh = None

from .stats import StatsManager

LOG = logging.getLogger(__name__)


class SSHProxy:
    """Maintains a single SSH connection and opens per-request tunnels."""

    def __init__(
        self,
        host: str,
        port: int,
        username: str,
        password: Optional[str] = None,
        client_keys: Optional[str] = None,
        known_hosts: Optional[str] = None,
        connect_timeout: float = 10.0,
        keepalive_interval: float = 30.0,
        stats: Optional[StatsManager] = None,
    ) -> None:
        self.host = host
        self.port = port
        self.username = username
        self.password = password
        self.client_keys = client_keys
        self.known_hosts = known_hosts
        self.connect_timeout = connect_timeout
        self.keepalive_interval = keepalive_interval
        self._conn: Optional["asyncssh.SSHClientConnection"] = None
        self._conn_lock = asyncio.Lock()
        self._stats = stats

    @property
    def is_connected(self) -> bool:
        if not self._conn:
            return False
        transport = getattr(self._conn, "_transport", None)
        if transport:
            return not transport.is_closing()
        return False

    async def connect(self) -> None:
        if asyncssh is None:
            raise RuntimeError("asyncssh is required for SSHProxy")
        async with self._conn_lock:
            if self.is_connected:
                return
            LOG.info("Connecting to SSH %s:%s as %s", self.host, self.port, self.username)
            self._conn = await asyncssh.connect(
                self.host,
                port=self.port,
                username=self.username,
                password=self.password,
                client_keys=self.client_keys,
                known_hosts=self.known_hosts,
                connect_timeout=self.connect_timeout,
                keepalive_interval=self.keepalive_interval,
            )
            LOG.info("SSH connection established")

    async def create_tunnel(
        self,
        dest_host: str,
        dest_port: int,
        reader: asyncio.StreamReader,
        writer: asyncio.StreamWriter,
        conn_id: Optional[str] = None,
    ) -> None:
        conn_id = conn_id or str(uuid.uuid4())
        if self._stats:
            await self._stats.on_conn_start(conn_id, dest_host, dest_port)
        try:
            if not self.is_connected:
                await self.connect()
            assert self._conn is not None
            remote_reader, remote_writer = await self._conn.open_connection(
                dest_host, dest_port
            )
        except Exception as exc:
            LOG.error("Failed to open SSH tunnel %s:%s: %s", dest_host, dest_port, exc)
            writer.close()
            await writer.wait_closed()
            if self._stats:
                await self._stats.on_conn_close(conn_id)
            return

        async def pump(src: asyncio.StreamReader, dst: asyncio.StreamWriter, up: bool) -> None:
            direction = "up" if up else "down"
            try:
                while not src.at_eof():
                    data = await src.read(65536)
                    if not data:
                        break
                    dst.write(data)
                    await dst.drain()
                    if self._stats:
                        await self._stats.on_conn_bytes(
                            conn_id, up_bytes=len(data) if up else 0, down_bytes=0 if up else len(data)
                        )
                LOG.debug("Pump %s finished for %s", direction, conn_id)
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # pragma: no cover - defensive logging
                LOG.warning("Pump %s error for %s: %s", direction, conn_id, exc)
            finally:
                try:
                    dst.write_eof()
                except Exception:
                    pass

        upstream = asyncio.create_task(pump(reader, remote_writer, True))
        downstream = asyncio.create_task(pump(remote_reader, writer, False))
        done, pending = await asyncio.wait(
            {upstream, downstream}, return_when=asyncio.FIRST_EXCEPTION
        )
        for task in pending:
            task.cancel()
        await asyncio.gather(*pending, return_exceptions=True)
        writer.close()
        remote_writer.close()
        await asyncio.gather(writer.wait_closed(), remote_writer.wait_closed(), return_exceptions=True)
        if self._stats:
            await self._stats.on_conn_close(conn_id)

    async def close(self) -> None:
        async with self._conn_lock:
            if self._conn:
                LOG.info("Closing SSH connection")
                self._conn.close()
                try:
                    await self._conn.wait_closed()
                finally:
                    self._conn = None
