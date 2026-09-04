import asyncio
import logging
import os
import uuid
from typing import Optional

try:
    import asyncssh
except ImportError:  # pragma: no cover - asyncssh is an external dep
    asyncssh = None

from .stats import StatsManager

LOG = logging.getLogger(__name__)


class SSHProxy:
    """Resolve an SSH config alias and share one AsyncSSH connection per instance.

    This reuses configuration and channels, not another process's OpenSSH session.
    """

    def __init__(
        self,
        host: str,
        port: Optional[int] = None,
        username: Optional[str] = None,
        password: Optional[str] = None,
        client_keys: Optional[str] = None,
        known_hosts: Optional[str] = None,
        connect_timeout: float = 10.0,
        keepalive_interval: float = 30.0,
        stats: Optional[StatsManager] = None,
        config_path: Optional[str] = None,
    ) -> None:
        self.host = host
        self.port = port
        self.username = username
        self.password = password
        self.client_keys = client_keys
        self.known_hosts = known_hosts
        self.config_path = config_path
        self.connect_timeout = connect_timeout
        self.keepalive_interval = keepalive_interval
        self._conn: Optional["asyncssh.SSHClientConnection"] = None
        self._conn_lock = asyncio.Lock()
        self._stats = stats
        self._closed = False

    @property
    def is_connected(self) -> bool:
        return self._conn is not None and not self._conn.is_closed()

    async def connect(self) -> None:
        if asyncssh is None:
            raise RuntimeError("asyncssh is required for SSHProxy")
        async with self._conn_lock:
            if self._closed:
                raise RuntimeError("SSH proxy is closed")
            if self.is_connected:
                return
            # Omitted arguments inherit ~/.ssh/config and AsyncSSH defaults.
            # In particular, None disables keys/host verification in AsyncSSH;
            # it must not be passed for absent application settings.
            options = {
                "connect_timeout": self.connect_timeout,
                "keepalive_interval": self.keepalive_interval,
            }
            for name, value in (
                ("port", self.port),
                ("username", self.username),
                ("password", self.password),
            ):
                if value is not None:
                    options[name] = value
            if self.client_keys:
                options["client_keys"] = [os.path.expanduser(self.client_keys)]
            if self.known_hosts:
                options["known_hosts"] = os.path.expanduser(self.known_hosts)
            if self.config_path:
                options["config"] = [os.path.expanduser(self.config_path)]
            LOG.info("Connecting using SSH host/config alias %s", self.host)
            self._conn = await asyncssh.connect(self.host, **options)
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
            self._closed = True
            if self._conn:
                LOG.info("Closing SSH connection")
                self._conn.close()
                try:
                    await self._conn.wait_closed()
                finally:
                    self._conn = None
