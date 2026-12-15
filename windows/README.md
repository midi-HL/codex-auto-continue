# Windows x64 独立入口

这个入口在当前用户目录下安装 Codex CLI 0.177.4、Python 虚拟环境和独立的 Codex 配置。启动器只在用户主动调用时运行。安装不会切换 CC Switch 的提供商，不改系统 PATH、桌面客户端、既有的 Codex 配置或登录信息。

需要 Python 3.12 或更高版本及 pip。请在仓库根目录的 PowerShell 执行以下命令。安装器会下载校验过 SHA-512 的 Windows x64 CLI 和 websockets 依赖。

```powershell
python .\windows\install.py
$entry = "$env:USERPROFILE\.codex-auto-continue\codex-auto.cmd"
& $entry --check
& $entry
```

`--check` 仅检查本地配置和运行环境，不发模型请求。可以用 `& $entry resume` 恢复该入口自己的会话。正常使用保留 Codex 的交互审批。配置中的插件、钩子和桌面通知默认关闭。

提供商配置使用 HTTPS 星驰 `/v1`，指定 `gpt-6.3-astra` 和 `max`，只从现有环境读取 `OPENAI_API_KEY`。切换提供商后需要确认当前终端已获得对应的环境变量。若存在 CC Switch 和桌面 Codex 配置，启动器会核对选择的域名和已有的提供商凭据，发现不匹配就停止。勿在命令行、版本库或日志中粘贴密钥。

直连仅用当前提供商，无法获得代理的多密钥分摊或历史合并。正常任务边界达到 90 段时由桥接程序尝试提前压缩。若单个任务内部超过上游门槛，摘要请求仍可能被拒绝。切换回原入口即可停用，原入口看不到独立配置下的会话。升级时旧代码保存在安装目录的 `backups` 下，用户修改过的独立配置会阻止覆盖。

## 可选的无窗口直连验证

下列命令会通过独立的 CLI app-server 发送一次付费回显请求。使用临时目录、只读策略和零重试，记录有限的统计字段。已存在的证据文件会阻止重复执行。仅在明确要做新验证时运行。

```powershell
$base = "$env:USERPROFILE\.codex-auto-continue"
& "$base\venv\Scripts\python.exe" -I .\windows\probe.py .\windows\profile.toml "$base\direct_probe.jsonl"
```

[直连证据](../evidence/windows_direct.jsonl) 和 [安装核验](../evidence/windows_install.json) 分别记录模型回显和本机启动器检查。未启动桌面客户端，也未在 Windows 上操作交互式 TUI。
