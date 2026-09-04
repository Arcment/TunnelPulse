"""Configuration and connection reuse tests, using only local test servers."""
import asyncio
import contextlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

import asyncssh

from config.loader import get_profile, load_config
from core.ssh_proxy import SSHProxy


class ConfigTests(unittest.TestCase):
    def load_yaml(self, contents):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "profiles.yaml"
            path.write_text(contents)
            return load_config(str(path))

    def test_alias_only_profile(self):
        config = self.load_yaml("profiles:\n  work:\n    ssh_host: work-alias\n")
        profile = get_profile(config, None)
        self.assertEqual(profile.ssh_host, "work-alias")
        self.assertIsNone(profile.ssh_port)
        self.assertIsNone(profile.ssh_user)
        self.assertIsNone(profile.ssh_key_path)
        self.assertEqual(profile.local_socks_addr, "127.0.0.1:1080")

    def test_legacy_overrides_and_custom_config(self):
        config = self.load_yaml(
            "profiles:\n  work:\n    ssh_host: work-alias\n    ssh_port: '2222'\n"
            "    ssh_user: alice\n    ssh_key_path: ~/.ssh/key\n"
            "    ssh_config_path: ~/.ssh/custom\n    local_socks_addr: 127.0.0.1:1081\n"
        )
        profile = get_profile(config, "work")
        self.assertEqual(profile.ssh_port, 2222)
        self.assertEqual(profile.ssh_user, "alice")
        self.assertEqual(profile.ssh_key_path, str(Path.home() / ".ssh/key"))
        self.assertEqual(profile.ssh_config_path, str(Path.home() / ".ssh/custom"))
        self.assertEqual(profile.local_socks_addr, "127.0.0.1:1081")

    def test_null_overrides_inherit_defaults(self):
        profile = get_profile(self.load_yaml(
            "profiles:\n  work:\n    ssh_host: alias\n    ssh_port: null\n    ssh_user: null\n"
        ), None)
        self.assertIsNone(profile.ssh_port)
        self.assertIsNone(profile.ssh_user)


class ConnectionTests(unittest.IsolatedAsyncioTestCase):
    async def test_unspecified_settings_are_not_passed_as_none(self):
        conn = Mock()
        conn.is_closed.return_value = False
        conn.wait_closed = AsyncMock()
        with patch("core.ssh_proxy.asyncssh.connect", AsyncMock(return_value=conn)) as connect:
            proxy = SSHProxy("work-alias")
            await proxy.connect()
            self.assertEqual(connect.call_args.args, ("work-alias",))
            self.assertEqual(connect.call_args.kwargs, {
                "connect_timeout": 10.0, "keepalive_interval": 30.0,
            })
            await proxy.close()
            with self.assertRaisesRegex(RuntimeError, "closed"):
                await proxy.connect()
            self.assertEqual(connect.await_count, 1)

    async def test_explicit_overrides_are_forwarded(self):
        conn = Mock()
        conn.is_closed.return_value = False
        with patch("core.ssh_proxy.asyncssh.connect", AsyncMock(return_value=conn)) as connect:
            proxy = SSHProxy(
                "alias", port=2222, username="alice", password="test-password",
                client_keys="~/.ssh/key", known_hosts="~/.ssh/known_hosts",
                config_path="~/.ssh/custom",
            )
            await proxy.connect()
            kwargs = connect.call_args.kwargs
            self.assertEqual(kwargs["port"], 2222)
            self.assertEqual(kwargs["username"], "alice")
            self.assertEqual(kwargs["password"], "test-password")
            self.assertEqual(kwargs["client_keys"], [str(Path.home() / ".ssh/key")])
            self.assertEqual(kwargs["known_hosts"], str(Path.home() / ".ssh/known_hosts"))
            self.assertEqual(kwargs["config"], [str(Path.home() / ".ssh/custom")])

    async def test_failed_connect_can_retry(self):
        conn = Mock()
        conn.is_closed.return_value = False
        with patch("core.ssh_proxy.asyncssh.connect", AsyncMock(side_effect=[OSError("offline"), conn])) as connect:
            proxy = SSHProxy("alias")
            with self.assertRaises(OSError):
                await proxy.connect()
            self.assertFalse(proxy.is_connected)
            await proxy.connect()
            self.assertTrue(proxy.is_connected)
            self.assertEqual(connect.await_count, 2)


class LocalSSHTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.connections = []
        self.proxies = []
        self.echo_tasks = set()
        self.auth_users = []
        client_key = asyncssh.generate_private_key("ssh-ed25519")
        client_key.write_private_key(self.root / "identity")
        host_key = asyncssh.generate_private_key("ssh-ed25519")
        outer = self

        class Server(asyncssh.SSHServer):
            def connection_made(self, conn):
                outer.connections.append(conn)

            def begin_auth(self, username):
                outer.auth_users.append(username)
                return True

            def public_key_auth_supported(self):
                return True

            def validate_public_key(self, username, key):
                return username == "configured-user" and key == client_key.convert_to_public()

            def connection_requested(self, dest_host, dest_port, orig_host, orig_port):
                return dest_host == "127.0.0.1" and dest_port == outer.echo_port

        async def echo(reader, writer):
            task = asyncio.current_task()
            self.echo_tasks.add(task)
            try:
                while data := await reader.read(65536):
                    writer.write(data)
                    await writer.drain()
            finally:
                writer.close()
                with contextlib.suppress(Exception):
                    await writer.wait_closed()
                self.echo_tasks.discard(task)

        self.echo_server = await asyncio.start_server(echo, "127.0.0.1", 0)
        self.echo_port = self.echo_server.sockets[0].getsockname()[1]
        self.ssh_server = await asyncssh.create_server(
            Server, "127.0.0.1", 0, server_host_keys=[host_key],
        )
        port = self.ssh_server.get_port()
        (self.root / "known_hosts").write_text(
            f"[127.0.0.1]:{port} " + host_key.export_public_key().decode()
        )
        included = self.root / "included"
        included.write_text(
            f'HostName 127.0.0.1\nPort {port}\nUser configured-user\n'
            f'IdentityFile "{self.root}/identity"\n'
            f'UserKnownHostsFile "{self.root}/known_hosts"\nIdentitiesOnly yes\n'
        )
        self.config = self.root / "config"
        self.config.write_text(f'Host work-alias\n    Include "{included}"\n')

    async def asyncTearDown(self):
        for proxy in self.proxies:
            await proxy.close()
        for conn in self.connections:
            conn.close()
            await conn.wait_closed()
        self.ssh_server.close()
        await self.ssh_server.wait_closed()
        self.echo_server.close()
        await self.echo_server.wait_closed()
        tasks = list(self.echo_tasks)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    def proxy(self, **kwargs):
        proxy = SSHProxy("work-alias", config_path=str(self.config), **kwargs)
        self.proxies.append(proxy)
        return proxy

    async def test_alias_include_key_and_concurrent_channel_reuse(self):
        proxy = self.proxy()
        await asyncio.gather(*(proxy.connect() for _ in range(10)))
        self.assertEqual(len(self.connections), 1)
        self.assertEqual(self.auth_users, ["configured-user"])
        self.assertTrue(proxy.is_connected)

        async def exchange(index):
            reader, writer = await proxy._conn.open_connection("127.0.0.1", self.echo_port)
            payload = bytes([index]) * 70000
            try:
                writer.write(payload)
                await writer.drain()
                self.assertEqual(await asyncio.wait_for(reader.readexactly(len(payload)), 5), payload)
            finally:
                writer.close()
                await writer.wait_closed()

        await asyncio.gather(*(exchange(i) for i in range(5)))
        await proxy.connect()
        self.assertEqual(len(self.connections), 1)

    async def test_disconnect_reconnects_once_for_concurrent_callers(self):
        proxy = self.proxy()
        await proxy.connect()
        old = proxy._conn
        self.connections[0].close()
        await asyncio.wait_for(old.wait_closed(), 5)
        self.assertFalse(proxy.is_connected)
        await asyncio.gather(*(proxy.connect() for _ in range(5)))
        self.assertTrue(proxy.is_connected)
        self.assertIsNot(proxy._conn, old)
        self.assertEqual(len(self.connections), 2)

    async def test_untrusted_host_key_is_rejected(self):
        (self.root / "known_hosts").write_text("")
        proxy = self.proxy()
        with self.assertRaises(asyncssh.HostKeyNotVerifiable):
            await proxy.connect()
        self.assertFalse(proxy.is_connected)
        self.assertEqual(self.auth_users, [])


if __name__ == "__main__":
    unittest.main()
