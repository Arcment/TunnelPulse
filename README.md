# TunnelPulse — AsyncSSH SOCKS5 Proxy with TUI

An asyncio and AsyncSSH SOCKS5 proxy which reads host aliases from your local `~/.ssh/config`, shares a persistent SSH connection across requests, and displays connection counts, traffic totals, and rates in a Textual TUI.

[简体中文](README-zh.md)

## What is reused

- **Configuration:** inherit `HostName`, `User`, `Port`, `IdentityFile`, and other supported SSH settings without duplicating them in YAML.
- **Connection:** each running proxy instance owns one AsyncSSH connection. SOCKS requests open separate channels on it without logging in again. A lock prevents concurrent callers from creating duplicate connections; a closed connection is replaced when needed.
- **Process boundary:** startup still establishes and authenticates a connection, and exit closes that connection. TunnelPulse does not attach to SSH sessions owned by a terminal, VS Code, or another process. OpenSSH `ControlMaster`, `ControlPath`, and `ControlPersist` are not used.

AsyncSSH supports `Include`, common `Match` conditions, `ProxyJump`, `ProxyCommand`, and other settings, but not every OpenSSH option. See [supported client configuration options](https://asyncssh.readthedocs.io/en/stable/api.html). Jump hosts require additional SSH connections along the configured route.

## Installation

Requires Python 3.10+:

```bash
python -m pip install asyncssh textual pyyaml
```

## Quick start

Given an entry in `~/.ssh/config` such as the following, or any existing host alias:

```sshconfig
Host work
    HostName work.example.com
    User alice
    Port 22
    IdentityFile ~/.ssh/id_ed25519
```

Start directly with the alias, without YAML:

```bash
python main.py --ssh-host work
```

The default SOCKS listener is `127.0.0.1:1080`. To choose another port:

```bash
python main.py --ssh-host work --socks-addr 127.0.0.1:1081
```

Send traffic through the proxy, resolving destination names on the SSH server:

```bash
curl --socks5-hostname 127.0.0.1:1080 https://example.com
```

Press `q` to exit. Only SOCKS5 CONNECT is supported; UDP forwarding and SOCKS username/password authentication are not implemented.

## Multiple YAML profiles

See `config/example.yaml`:

```yaml
default_profile: work
profiles:
  work:
    ssh_host: work
    local_socks_addr: "127.0.0.1:1080"
  home:
    ssh_host: home
    local_socks_addr: "127.0.0.1:1081"
```

Profile names can differ from SSH aliases. The `ssh_host` value matches a `Host` entry in the SSH configuration.

```bash
python main.py --config config/example.yaml --profile work
```

Without `--config`, the app reads `config/example.yaml`. Without `--profile`, it selects `default_profile`, or the first profile if no default is specified. Replace the example alias `work` with an alias from your configuration.

### Optional overrides

| YAML field | Purpose | When omitted |
| --- | --- | --- |
| `ssh_host` | SSH alias or actual hostname | Required |
| `local_socks_addr` | Local SOCKS listener | `127.0.0.1:1080` |
| `ssh_config_path` | Custom OpenSSH configuration file | `~/.ssh/config` |
| `ssh_port` | Override SSH port | Inherit SSH configuration |
| `ssh_user` | Override username | Inherit SSH configuration |
| `ssh_key_path` | Override identity file | Inherit SSH configuration and AsyncSSH defaults |
| `ssh_password` | Explicit authentication password | No password supplied |

Omit overrides or set them to `null` to inherit settings. Existing YAML files with explicit usernames, ports, and keys remain supported. Remove those fields to inherit their values from the SSH configuration.

A custom SSH configuration can also be selected from the command line:

```bash
python main.py --ssh-host work --ssh-config ~/.ssh/config-work
```

`--ssh-host` bypasses YAML and profile selection, using application defaults for other settings. `--ssh-config` and `--socks-addr` work in either mode and override the corresponding YAML values. Explicit YAML connection parameters override SSH configuration settings.

## Authentication, host verification, and reconnection

AsyncSSH selects keys and the SSH agent according to its configuration. For an encrypted key, you can load it into your agent with `ssh-add ~/.ssh/id_ed25519` before starting the app.

Server host keys are verified using SSH settings such as `UserKnownHostsFile`, or the default `~/.ssh/known_hosts`. For a new host, run `ssh work`, verify the server fingerprint, and save the host key before using TunnelPulse. Previous versions disabled verification by default; this has been corrected, so connections to unrecorded hosts may now fail with existing application configurations.

The app retains its 10-second connection timeout and 30-second keepalive interval, which take precedence over the corresponding SSH settings. A background loop checks connection status every 5 seconds; healthy connections are reused, and failed connection attempts are retried after 3 seconds. A lost SSH connection interrupts existing forwards. Reconnection enables new requests but does not replay interrupted ones.

## Logging

Logs go to files by default to keep the TUI readable:

```bash
python main.py --ssh-host work --log-level INFO --log-file logs/app.log --tui-log logs/textual.log
```

- Application log: `logs/app.log`, including connection, authentication, and host verification errors.
- Textual log: `logs/textual.log`, configurable with `--tui-log`.

## Code layout and tests

- `core/ssh_proxy.py`: SSH configuration inheritance, persistent connection, and channel forwarding.
- `core/socks_server.py`: local SOCKS5 CONNECT server.
- `core/stats.py`: per-connection and global traffic metrics.
- `config/loader.py`: YAML configuration and profile selection.
- `ui/tui_app.py`: live statistics interface.
- `main.py`: command-line entry point and application lifecycle.
- `tests/test_ssh_config.py`: configuration inheritance, concurrent reuse, reconnection, and host verification tests.

```bash
python -m unittest discover -s tests -v
```

Tests use temporary configurations, temporary keys, and local test servers. They do not contact real remote hosts or modify your SSH configuration.
