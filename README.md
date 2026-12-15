# Codex Xingchi 早期压缩

这个小工具在 Codex app-server 和交互式 TUI 之间加一道本地桥接。它让长会话在下一条用户输入开始前先压缩上下文，并核对压缩摘要是否真的写入会话历史。

## 何时触发

只有 app-server 当前线程的 `modelProvider` 和该会话 rollout 的 `session_meta.model_provider` **都精确等于 `xingchi`** 时，桥接才会自动提前压缩。字段缺失或二者不一致时，普通请求照常转发，自动压缩跳过。这个范围限制避免把星驰的历史段阈值套到其他站点。

满足以下任一条件后，下一条用户输入会先触发摘要：

- 活跃历史达到 90 个 assistant 连续段。
- 最近一次请求用量达到 160,000 tokens，或已知上下文窗口的 65%，以较低值为准。

工具调用、推理项和 assistant 消息按 Codex proxy 的连续段口径计数。工具仍在运行、调用回执未配对、会话正在执行或 rollout 无法核实时，桥接不会提交待处理的用户输入。摘要需要有成功终态，并且摘要及其任务完成记录都写入原会话后，原输入才提交一次。摘要失败时，输入会被挡下。检查草稿和任务状态后再决定是否重试。

已完成的工具调用不会因这次压缩自动重放。传给下一轮的附注只记录调用配对、状态和必要的轮询句柄，不复制原始工具参数或完整输出。工具操作本身是否可重试仍取决于实际系统状态和操作的幂等性。

`/compact` 请求仍携带旧历史。若当前上游在生成摘要前就拒绝这段历史，压缩无法救回该次请求。单轮长任务也可能在下一条用户消息到来前达到限制。codex-proxy 的普通生成入口会继续按自己的历史合并规则处理请求，早期压缩和代理历史合并承担不同阶段的工作。

## Linux 安装和启动

需要可用的 Codex CLI、Python 3.11 或更新版本，以及 `CODEX_HOME` 中现有的 Codex 配置。安装脚本创建独立虚拟环境和按代码内容标识的版本目录。它不会写入 Codex 配置、密钥或系统 PATH。

从仓库目录运行：

```sh
./install-local.sh
CODEX_BIN="$(command -v codex)" CODEX_HOME="$HOME/.codex-xingchi" \
  "$HOME/.local/bin/codex-auto"
```

恢复会话可用同一个入口：

```sh
CODEX_BIN="$(command -v codex)" CODEX_HOME="$HOME/.codex-xingchi" \
  "$HOME/.local/bin/codex-auto" resume
```

如果现有安装在其他位置，请将 `CODEX_BIN` 指向实际 CLI 可执行文件，并将 `CODEX_HOME` 指向已经配置好的 Codex 主目录。默认 `CODEX_HOME` 是 `$HOME/.codex-xingchi`。如果配置使用其他 provider，桥接会跳过自动压缩。先前打开的 Codex TUI 不会被接管，必须由用户主动用此入口启动或恢复会话。

升级会保留已安装版本。若目标版本目录已存在，脚本会核对文件并复用，不覆盖内容不符的目录。更新入口文件前，脚本会在版本目录中备份已有的普通文件。入口在 `~/.local/bin/codex-auto`，请将 `~/.local/bin` 加到自己的 PATH，或使用完整路径。

## Windows

Windows 提供相同逻辑的独立入口和安装器。安装与启动方法见 [`windows/README.md`](windows/README.md)。安装器不会启动桌面客户端，也不会改 CC Switch 配置。笔记本使用者应在已有的 PowerShell 窗口主动启动命令。

## 测试

离线测试不访问模型：

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
python -m unittest -v test_history test_guard
python proxy_lab/verify.py --check
```

本地 PTY 联测脚本是 `lab.py`。只有明确加上 `--online` 才会发模型请求。它需要显式设置 `CODEX_BIN` 和星驰凭据环境变量，测试输出不会打印凭据。发布前请先查看脚本和测试案例的副作用。
