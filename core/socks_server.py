import asyncio
import contextlib
import ipaddress
import itertools
import logging
import struct
from typing import Optional, Tuple

from .ssh_proxy import SSHProxy
from .stats import StatsManager

LOG = logging.getLogger(__name__)


class SocksServer:
    """Minimal SOCKS5 server supporting CONNECT."""

    def __init__(
        self,
        bind_host: str,
        bind_port: int,
        ssh_proxy: SSHProxy,
        stats: Optional[StatsManager] = None,
    ) -> None:
        self.bind_host = bind_host
        self.bind_port = bind_port
        self._ssh_proxy = ssh_proxy
        self._stats = stats
        self._server: Optional[asyncio.base_events.Server] = None
        self._serve_task: Optional[asyncio.Task] = None
        self._conn_seq = itertools.count(1)

    async def start(self) -> None:
        self._server = await asyncio.start_server(
            self._handle_client, self.bind_host, self.bind_port
        )
        self._serve_task = asyncio.create_task(self._server.serve_forever())
        LOG.info("SOCKS5 listening on %s:%s", self.bind_host, self.bind_port)

    async def stop(self) -> None:
        if self._serve_task:
            self._serve_task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._serve_task
        if self._server:
            self._server.close()
            await self._server.wait_closed()
            LOG.info("SOCKS5 listener closed")

    async def _handle_client(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> None:
        conn_id = f"c{next(self._conn_seq)}"
        peer = writer.get_extra_info("peername")
        LOG.debug("Accepted SOCKS connection %s from %s", conn_id, peer)
        try:
            if not await self._handshake(reader, writer):
                return
            dest = await self._read_request(reader, writer)
            if not dest:
                return
            dest_host, dest_port = dest
            await self._send_reply(writer, 0x00)
            await self._ssh_proxy.create_tunnel(dest_host, dest_port, reader, writer, conn_id)
        except Exception as exc:  # pragma: no cover - defensive logging
            LOG.warning("SOCKS connection %s error: %s", conn_id, exc)
        finally:
            try:
                writer.close()
                await writer.wait_closed()
            except Exception:
                pass

    async def _handshake(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> bool:
        header = await reader.readexactly(2)
        ver, nmethods = header[0], header[1]
        if ver != 5:
            return False
        methods = await reader.readexactly(nmethods)
        if 0 not in methods:  # only "no auth" is supported
            await writer.write(b"\x05\xff")
            await writer.drain()
            return False
        writer.write(b"\x05\x00")
        await writer.drain()
        return True

    async def _read_request(
        self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
    ) -> Optional[Tuple[str, int]]:
        data = await reader.readexactly(4)
        ver, cmd, _, atyp = data
        if ver != 5 or cmd != 1:
            await self._send_reply(writer, 0x07)
            return None
        dest_host: str
        if atyp == 1:  # IPv4
            addr = await reader.readexactly(4)
            dest_host = str(ipaddress.IPv4Address(addr))
        elif atyp == 3:  # domain
            length = (await reader.readexactly(1))[0]
            dest_host = (await reader.readexactly(length)).decode()
        elif atyp == 4:  # IPv6
            addr = await reader.readexactly(16)
            dest_host = str(ipaddress.IPv6Address(addr))
        else:
            await self._send_reply(writer, 0x08)
            return None
        dest_port = struct.unpack("!H", await reader.readexactly(2))[0]
        return dest_host, dest_port

    async def _send_reply(self, writer: asyncio.StreamWriter, rep: int) -> None:
        reply = b"\x05" + bytes([rep]) + b"\x00\x01" + b"\x00\x00\x00\x00" + b"\x00\x00"
        writer.write(reply)
        await writer.drain()
