import asyncio
import random
import time
from typing import Callable, Optional, Protocol

from textual import events
from textual.app import App, ComposeResult
from textual.containers import Container, VerticalScroll
from textual.reactive import reactive
from textual.widgets import DataTable, Footer, Header, Static

from core.stats import StatsManager, StatsSnapshot


class StatsProvider(Protocol):
    async def get_snapshot(self) -> StatsSnapshot:
        ...


class ProxyTUI(App):
    """Textual-based TUI showing SSH/SOCKS stats."""

    CSS = """
    Screen {
        layout: vertical;
    }
    #status_bar {
        dock: top;
        background: $boost;
        height: 3;
    }
    #footer_bar {
        dock: bottom;
    }
    #table_container {
        height: 1fr;
    }
    """

    BINDINGS = [
        ("q", "quit", "Quit"),
        ("r", "reconnect", "Reconnect SSH"),
    ]

    def __init__(
        self,
        stats_provider: StatsProvider,
        socks_addr: str,
        ssh_status: Callable[[], bool],
    ) -> None:
        super().__init__()
        self.stats_provider = stats_provider
        self.socks_addr = socks_addr
        self._ssh_status = ssh_status
        self.start_time = time.time()
        self.ssh_label = reactive("disconnected")
        self.table: Optional[DataTable] = None
        self.status: Optional[Static] = None

    def compose(self) -> ComposeResult:
        self.status = Static(id="status_bar")
        yield Header()
        yield self.status
        with Container(id="table_container"):
            table = DataTable(id="conn_table", zebra_stripes=True)
            table.add_columns(
                "ID",
                "Dest",
                "Up (bytes)",
                "Down (bytes)",
                "Up rate/s",
                "Down rate/s",
                "Lifetime (s)",
            )
            self.table = table
            with VerticalScroll():
                yield table
        yield Footer(id="footer_bar")

    async def on_mount(self) -> None:
        self.set_interval(1, self._refresh_view, pause=False)

    async def _refresh_view(self) -> None:
        snapshot = await self.stats_provider.get_snapshot()
        self.ssh_label = "connected" if self._ssh_status() else "disconnected"
        if self.status:
            uptime = int(time.time() - self.start_time)
            self.status.update(
                f"[bold]SSH:[/bold] {self.ssh_label} | "
                f"[bold]SOCKS:[/bold] {self.socks_addr} | "
                f"[bold]Uptime:[/bold] {uptime}s | "
                f"[bold]Active:[/bold] {snapshot.active_connections} | "
                f"[bold]Rate:[/bold] {int(snapshot.up_rate)}/{int(snapshot.down_rate)} Bps"
            )
        if self.table:
            await self._render_table(snapshot)

    async def _render_table(self, snapshot: StatsSnapshot) -> None:
        assert self.table is not None
        self.table.clear()
        for conn in snapshot.connections:
            self.table.add_row(
                conn.conn_id,
                f"{conn.dest_host}:{conn.dest_port}",
                str(conn.up_bytes),
                str(conn.down_bytes),
                f"{int(conn.up_rate)}",
                f"{int(conn.down_rate)}",
                f"{int(conn.lifetime)}",
            )

    async def action_quit(self) -> None:
        await self.shutdown()
        self.exit()

    async def action_reconnect(self) -> None:
        # Hook for future reconnection logic
        self.log("Reconnect requested")

    async def shutdown(self) -> None:
        # Placeholder for graceful shutdown hooks
        return


class MockStatsProvider(StatsManager):
    """Generates fake stats for demo use."""

    def __init__(self) -> None:
        super().__init__(window_seconds=5)
        self._conn_ids = [f"m{idx}" for idx in range(3)]
        self._seeded = False

    async def _ensure_seeded(self) -> None:
        if self._seeded:
            return
        now = time.time()
        for conn_id in self._conn_ids:
            await self.on_conn_start(conn_id, f"{conn_id}.example.com", 80)
            await self.on_conn_bytes(
                conn_id,
                up_bytes=random.randint(5_000, 20_000),
                down_bytes=random.randint(5_000, 20_000),
            )
            # Pretend connections started earlier
            if conn_id in self._connections:
                self._connections[conn_id].created_at = now - random.randint(1, 30)
        self._seeded = True

    async def get_snapshot(self) -> StatsSnapshot:
        await self._ensure_seeded()
        for conn_id in self._conn_ids:
            await self.on_conn_bytes(
                conn_id,
                up_bytes=random.randint(0, 2000),
                down_bytes=random.randint(0, 2000),
            )
        return await super().get_snapshot()


if __name__ == "__main__":
    # Demo: mock data refreshing every second. Install textual with `pip install textual`.
    app = ProxyTUI(
        stats_provider=MockStatsProvider(),
        socks_addr="127.0.0.1:1080",
        ssh_status=lambda: True,
    )
    asyncio.run(app.run_async())
