# TunnelPulse — AsyncSSH SOCKS5 代理与 TUI

基于 asyncio 和 AsyncSSH 的 SOCKS5 代理。直接引用本机 `~/.ssh/config` 中的主机别名，通过一条长连接转发流量，并用 Textual TUI 展示连接数、字节数和实时速率。

[English](README.md)

## 连接复用的范围

- **复用配置**：从 SSH 配置继承 `HostName`、`User`、`Port`、`IdentityFile` 等信息，无需在 YAML 中重复填写。
- **复用连接**：每个运行中的代理实例维护一条 AsyncSSH 连接；每个 SOCKS 请求在该连接上打开独立通道，无需重新登录。并发连接请求由锁保护，连接失效后才重新建立连接。
- **进程之间独立**：程序首次启动仍需连接和认证，退出时关闭自己建立的连接。它不会接管终端、VS Code 等程序已有的 SSH 会话，也不使用 OpenSSH 的 `ControlMaster`、`ControlPath` 或 `ControlPersist`。

AsyncSSH 支持 `Include`、常用 `Match` 条件、`ProxyJump`、`ProxyCommand` 等配置，但并不支持 OpenSSH 的全部选项。详见 [AsyncSSH 支持的客户端配置](https://asyncssh.readthedocs.io/en/stable/api.html)。使用跳板机时，还会有连接跳板机所需的 SSH 连接。

## 安装

需要 Python 3.10+：

```bash
python -m pip install asyncssh textual pyyaml
```

## 快速开始

假设 `~/.ssh/config` 已有以下配置；也可以直接使用你已有的其他 `Host` 别名：

```sshconfig
Host work
    HostName work.example.com
    User alice
    Port 22
    IdentityFile ~/.ssh/id_ed25519
```

直接通过别名启动，无需 YAML：

```bash
python main.py --ssh-host work
```

默认监听 `127.0.0.1:1080`。使用自定义监听端口：

```bash
python main.py --ssh-host work --socks-addr 127.0.0.1:1081
```

通过代理访问网络，并在 SSH 远端解析目标域名：

```bash
curl --socks5-hostname 127.0.0.1:1080 https://example.com
```

按 `q` 退出 TUI。程序只支持 SOCKS5 CONNECT，不支持 UDP 转发或 SOCKS 用户名/密码认证。

## 使用 YAML 管理多个 Profile

参考 `config/example.yaml`：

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

Profile 名称与 SSH 别名可以不同；`ssh_host` 对应 SSH 配置中的 `Host`。

```bash
python main.py --config config/example.yaml --profile work
```

不传 `--config` 时读取 `config/example.yaml`；不传 `--profile` 时使用 `default_profile`，未设置时使用第一个 Profile。示例中的 `work` 需要替换为本机已有的 SSH 别名。

### 可选覆盖项

| YAML 字段 | 作用 | 未设置时 |
| --- | --- | --- |
| `ssh_host` | SSH 别名或实际主机地址 | 必填 |
| `local_socks_addr` | 本地 SOCKS 监听地址 | `127.0.0.1:1080` |
| `ssh_config_path` | 自定义 OpenSSH 配置文件 | `~/.ssh/config` |
| `ssh_port` | 覆盖 SSH 端口 | 继承 SSH 配置 |
| `ssh_user` | 覆盖 SSH 用户名 | 继承 SSH 配置 |
| `ssh_key_path` | 覆盖身份密钥文件 | 继承 SSH 配置及 AsyncSSH 默认值 |
| `ssh_password` | 显式提供认证密码 | 不主动提供密码 |

省略覆盖项或填写 `null` 会保留配置继承。旧版 YAML 的用户名、端口和密钥字段仍可使用；如果希望完全继承本机配置，应移除这些字段。

也可以从命令行选择另一个 SSH 配置文件：

```bash
python main.py --ssh-host work --ssh-config ~/.ssh/config-work
```

`--ssh-host` 会跳过 YAML 和 Profile，其他设置使用应用默认值。`--ssh-config` 和 `--socks-addr` 可与两种启动方式一起使用，并覆盖对应的 YAML 值。显式 YAML 连接参数优先于 SSH 配置。

## 认证、主机校验与重连

密钥及 SSH agent 的选择交由 AsyncSSH 根据配置处理。加密密钥可先通过 `ssh-add ~/.ssh/id_ed25519` 加入 agent，再启动程序。

程序默认校验远端主机密钥，使用 SSH 配置中的 `UserKnownHostsFile` 等设置，或默认的 `~/.ssh/known_hosts`。初次连接时，如果主机尚未被信任，可以先运行 `ssh work`，核对服务器指纹后保存记录。旧版代码默认关闭主机校验，此行为已修正；旧配置连接到未记录的服务器时可能因此报错。

应用沿用 10 秒连接超时和 30 秒保活间隔，这两个应用参数优先于 SSH 配置中的相应设置。后台每 5 秒检查连接状态；健康连接直接复用，连接失败后间隔 3 秒重试。SSH 中断会使已有转发失效；重新连接后可以接受新请求，不会重放中断的请求。

## 日志

默认日志写入文件，避免覆盖 TUI：

```bash
python main.py --ssh-host work --log-level INFO --log-file logs/app.log --tui-log logs/textual.log
```

- 应用日志：`logs/app.log`；连接、认证、主机校验失败时可在这里查看原因。
- Textual 日志：`logs/textual.log`，可通过 `--tui-log` 指定。

## 代码结构与测试

- `core/ssh_proxy.py`：SSH 配置继承、长连接及通道转发。
- `core/socks_server.py`：本地 SOCKS5 CONNECT 服务。
- `core/stats.py`：连接和全局流量统计。
- `config/loader.py`：YAML 配置与 Profile 选择。
- `ui/tui_app.py`：实时统计界面。
- `main.py`：命令行入口及运行生命周期。
- `tests/test_ssh_config.py`：配置继承、并发复用、断线重连和主机校验测试。

```bash
python -m unittest discover -s tests -v
```

测试只使用临时配置、临时密钥和本机测试服务器，不连接真实远端，也不修改本机 SSH 配置。
