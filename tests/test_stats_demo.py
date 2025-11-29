import asyncio
import time

from core.stats import StatsManager


async def main() -> None:
    stats = StatsManager(window_seconds=5)
    await stats.on_conn_start("demo-1", "example.com", 80)
    await stats.on_conn_start("demo-2", "example.org", 443)

    for i in range(3):
        await stats.on_conn_bytes("demo-1", up_bytes=1000 * (i + 1), down_bytes=500)
        await stats.on_conn_bytes("demo-2", up_bytes=700, down_bytes=1200)
        await asyncio.sleep(1)

    await stats.on_conn_close("demo-2")
    snapshot = await stats.get_snapshot()
    print(f"Total connections: {snapshot.total_connections}")
    print(f"Active connections: {snapshot.active_connections}")
    for conn in snapshot.connections:
        print(
            f"{conn.conn_id} -> {conn.dest_host}:{conn.dest_port} "
            f"up={conn.up_bytes} down={conn.down_bytes} "
            f"rate={int(conn.up_rate)}/{int(conn.down_rate)} Bps "
            f"age={int(conn.lifetime)}s"
        )


if __name__ == "__main__":
    asyncio.run(main())
