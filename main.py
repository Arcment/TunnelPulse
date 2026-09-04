import argparse
import asyncio
import contextlib
import logging
import os
from typing import Tuple

from config.loader import ProfileConfig, get_profile, load_config
from core.ssh_proxy import SSHProxy
from core.socks_server import SocksServer
from core.stats import StatsManager
from ui.tui_app import ProxyTUI


def parse_addr(addr: str) -> Tuple[str, int]:
    if ":" not in addr:
        raise ValueError(f"Invalid address '{addr}', expected host:port")
    host, port_str = addr.rsplit(":", 1)
    return host, int(port_str)


async def run_app(args: argparse.Namespace) -> None:
    for path in (args.log_file, args.tui_log):
        if path:
            os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    logging.basicConfig(
        level=getattr(logging, args.log_level.upper()),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        handlers=[logging.FileHandler(args.log_file, encoding="utf-8")] if args.log_file else [],
        force=True,
    )
    if args.ssh_host:
        profile = ProfileConfig(ssh_host=args.ssh_host)
    else:
        config = load_config(args.config)
        profile = get_profile(config, args.profile)
    if args.ssh_config:
        profile.ssh_config_path = args.ssh_config
    if args.socks_addr:
        profile.local_socks_addr = args.socks_addr
    bind_host, bind_port = parse_addr(profile.local_socks_addr)

    stats = StatsManager(window_seconds=10)
    ssh_proxy = SSHProxy(
        host=profile.ssh_host,
        port=profile.ssh_port,
        username=profile.ssh_user,
        password=profile.ssh_password,
        client_keys=profile.ssh_key_path,
        config_path=profile.ssh_config_path,
        stats=stats,
    )
    socks_server = SocksServer(bind_host, bind_port, ssh_proxy=ssh_proxy, stats=stats)

    async def _keep_ssh_connected() -> None:
        while True:
            try:
                await ssh_proxy.connect()
            except Exception as exc:
                logging.warning("SSH connect failed: %s; retrying in 3s", exc)
                await asyncio.sleep(3)
                continue
            await asyncio.sleep(5)

    ssh_task = asyncio.create_task(_keep_ssh_connected())
    try:
        await socks_server.start()
        if args.tui_log:
            os.environ["TEXTUAL_LOG"] = args.tui_log
        tui = ProxyTUI(
            stats_provider=stats,
            socks_addr=profile.local_socks_addr,
            ssh_status=lambda: ssh_proxy.is_connected,
        )
        await tui.run_async()
    finally:
        ssh_task.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await ssh_task
        await socks_server.stop()
        await ssh_proxy.close()


def main() -> None:
    parser = argparse.ArgumentParser(description="Async SSH SOCKS5 proxy with TUI monitor")
    parser.add_argument("--config", default="config/example.yaml", help="Path to YAML config file")
    parser.add_argument("--profile", default=None, help="Profile name to use from config")
    parser.add_argument("--ssh-host", help="SSH config Host alias; bypasses YAML config/profile")
    parser.add_argument("--ssh-config", help="OpenSSH config file (default: ~/.ssh/config)")
    parser.add_argument("--socks-addr", help="Override SOCKS listen address (default: 127.0.0.1:1080)")
    parser.add_argument(
        "--log-level",
        default="INFO",
        choices=["DEBUG", "INFO", "WARNING", "ERROR"],
        help="Logging verbosity",
    )
    parser.add_argument(
        "--log-file",
        default="logs/app.log",
        help="Write application logs to this file (no console logging)",
    )
    parser.add_argument(
        "--tui-log",
        default="logs/textual.log",
        help="Write Textual UI logs to this file",
    )
    args = parser.parse_args()
    try:
        asyncio.run(run_app(args))
    except KeyboardInterrupt:
        pass


if __name__ == "__main__":
    main()
