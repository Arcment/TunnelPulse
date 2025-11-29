# 异步 SSH SOCKS5 代理与 TUI

基于 asyncio 的 SOCKS5 代理，将流量通过长连接 SSH 转发，并用 Textual TUI 实时展示统计信息。

注：80%以上的代码为 AI 生成内容。

## 特性
- 本地 SOCKS5（CONNECT）监听，流量经 SSH 隧道转发。
- 单条 SSH 会话，多路复用通道（asyncssh）。
- `StatsManager` 采集连接/全局字节与速率。
- 全屏 TUI 实时显示状态和活跃连接。
- YAML 配置与多 Profile，命令行可选择 Profile 和日志路径。

## 目录结构
- `core/ssh_proxy.py`：管理 SSH 连接与隧道。
- `core/socks_server.py`：最小化 SOCKS5 服务器，将流量交给 SSHProxy。
- `core/stats.py`：统计采集与快照。
- `ui/tui_app.py`：Textual TUI，定期拉取并渲染统计。
- `config/loader.py`：YAML 配置加载与 Profile 选择。
- `config/example.yaml`：示例配置。
- `main.py`：集成入口。
- `tests/test_stats_demo.py`：简单统计模拟脚本。

## 工作流程
1) 解析命令行参数（`main.py`）  
2) 加载 YAML 配置/Profile（`config/loader.py`）  
3) 创建 `StatsManager`、`SSHProxy`、`SocksServer`  
4) 启动 SSH 保活与 SOCKS 监听  
5) 启动 Textual TUI（每秒调用 `StatsManager.get_snapshot()`）  
6) 退出时依次关闭：TUI → SOCKS → SSH

## 依赖
- Python 3.10+
- 依赖库：`asyncssh`、`textual`、`pyyaml`

安装：
```bash
pip install asyncssh textual pyyaml
```

## 配置示例
见 `config/example.yaml`：
```yaml
default_profile: work
profiles:
  work:
    ssh_host: "work.example.com"
    ssh_port: 22
    ssh_user: "alice"
    ssh_key_path: "~/.ssh/id_rsa"
    local_socks_addr: "127.0.0.1:1080"
```

命令行选择配置/Profile：
```bash
python main.py --config config/example.yaml --profile work
```

## 运行
启动代理与 TUI（默认日志写入文件，避免覆盖 TUI）：
```bash
python main.py --config config/example.yaml --log-level INFO --log-file logs/app.log --tui-log logs/textual.log
```

在浏览器或 curl 中将 SOCKS5 代理指向 `local_socks_addr`。按 `q` 退出 TUI。

## 日志
- 应用日志：`--log-file`（不输出到终端，防止 TUI 闪烁）。
- Textual 日志：`--tui-log` 或设置环境变量 `TEXTUAL_LOG`。

## 后续可完善
- 加强错误处理/超时。
- SOCKS 认证、TUI 过滤/重连等交互。
