# 历史合并与提前压缩联测

2026-12-15，阶段记录。原始测试已落盘，不应重复提交。代码在本目录，测试子目录 .lab 不随开源发布。

已核实：合成前缀、真实官方 Codex 0.177.4 交互 TUI、gpt-6.3-astra max、现有测试代理。线上 auto105 的摘要输入 105 段，22,050 tokens，随后 0 段，10,003 tokens，4 项状态全部正确，无新工具调用。late 的摘要流内 502，未替换历史，仍有 105 段的普通请求成功，27,016 tokens。early 90 段摘要成功，首条 0 段，续聊遇到流错误。auto90 第一次摘要流内 502 被拦截，测试退出命令误碰恢复的草稿，第二次摘要 90→0，18,651→9,890 tokens，四项正确，无新工具调用，此组单列。rejected 本地 100 段拒绝对照只见摘要 105→400，无续发。独立 Go 代理结果见 evidence/proxy.json。此前单元测试通过。没有把上述前缀当作 105 次真实生成，也未观测线上手机出口。

当前选择在 90 段时，下一条真实用户请求进入前自动压缩，等待确认才提交一次。生成中靠代理的 >90 段或 >600 项合并，以及原生 token 阈值，避免在工具执行时打断。保留本地审计，失败不重放。下一阶段需完成 provider 范围门控的集成验证，并更新已安装版本。

## 2026-12-15 10:34 UTC 安装交接

双方已安装 Git 7c38811 的 guard.py 和 history.py，SHA-256 已与 evidence/windows_install.json 核对。本机命令 `codex-auto`，可用 `codex-auto resume` 选择已关闭的原会话。笔记本在已有 PowerShell 输入 `& "$env:USERPROFILE\.codex-auto-continue\codex-auto.cmd"`。不会替换正在运行的会话或接管桌面。
- 本机安装目录 ~/.local/share/codex-auto/7c38811，入口 ~/.local/bin/codex-auto。实测安装版同一 TUI 仅一次正常输入，90 段自动摘要，确认后原问题只提交一次，0 段回答，18,651→8,561 tokens，四项正确，无新工具调用，原始审计仅保留在本机的测试目录。
- 笔记本隔离配置直连 max 回显精确匹配，工具数 0，安装入口 --check 和 26 项测试通过，无 GUI。直连无手机合并和轮换。未测试桌面交互。已安装，不要重复安装或重新发起回显。
- 续接点：保留全部实测，不重测线上。Telegram 通知已于 10:39 UTC 发送，回执 message_id 660。GitHub 公开发布仍待完成。测试目录中的完整本地审计不随发布。


## 2026-12-15 14:50 UTC checkpoint

已确认恢复状态：Git 主分支 HEAD ae43b2f。Telegram 上次通知已送达，message_id 660；不重复发送。Linux 本机及辰星笔记本仍安装 7c38811，不重做之前的回显、模型测试或依赖安装。本地代码 guard.py、history.py、test_history.py 有 provider 范围改动，另有未跟踪 test_guard.py、lab.py、README.md、install-local.sh。

安全审查发现自动压缩需限制给 Xingchi。现已增加双重门控，要求 app-server 线程 provider 和 rollout 的 session_meta.model_provider 均精确为 xingchi。新增处理 thread/settings/updated，防止线程切换 provider 后沿用旧标记。未知、缺失、不一致时跳过提前压缩，普通请求照常转发。

验证：30 项离线单测通过，Ruff 和 Python 编译检查通过。proxy_lab/verify.py --check 的 43 个已保存检查点全部通过。模拟 Codex TUI provider=xingchi、rollout=xingchi 时触发 90 段压缩并只提交一次续聊。其他/未知/冲突 provider 和切换到 12zx 的设置通知均不触发压缩。未发起新的真实模型请求。

当前需做：完成公开文件及 Linux installer 审查；提交 provider 门控和 README、安装脚本、RESULT；以 SSH 后台把更新后的 guard.py、history.py 部署到两台既有安装，并验证哈希/本地 --check（不启动 GUI、不发模型请求）；用 GitHub MCP 创建或更新公开仓库并读回验证。Telegram 回执已存在，避免对相同内容重发。

## 2026-12-16 01:05 +08 checkpoint

重置后重新核对完成。Git HEAD 为 `5b50e08`，工作区干净。提交已包含 Xingchi provider 双重门控、provider 切换事件处理、Linux/Windows 用法文档、Linux installer、脱敏 checkpoint 和 31 项测试。Telegram 仍只有既有回执 `660`，没有重发。GitHub 仓库尚未创建，Git remote 为空。未做新的模型调用或依赖安装。

最终回归已通过：
- `ruff check guard.py history.py test_history.py test_guard.py windows/*.py proxy_lab/verify.py`
- `python -m unittest -v test_history test_guard`，31 项通过
- `python -B proxy_lab/verify.py --check`，43 个已保存代理检查点通过
- Python 编译检查、`bash -n install-local.sh`、`git diff --check`
- 最终代码 provider-gate 集成样本 90 段→0 段，模拟摘要后只提交一次原请求，4 项合成状态正确，0 新工具调用

本机和 Windows 部署仍是旧版 `7c38811`，未更新。当前 CLI 隧道指向 12zx，不用此会话做新模型测试。笔记本可用 `ssh-laptop.sh` 后台连接，但刚才用不兼容的 Windows 命令壳检查文件列表失败，没有修改远端。需用 `cmd /c` 或正确 PowerShell 调用先读取实际路径/哈希；只有确认目标文件确实为旧版后才覆盖，保持不弹窗、不启动 GUI。部署后写回两个远端的 SHA 和 `--check` 结果。

GitHub MCP 可由 `python3 ../scripts/ghmcp-phone.py` 调用。认证账户是 `midi-HL`，此前复核仓库搜索返回 0 个同名仓库，未创建。继续发布前重查一次现状。公开仓库名 `codex-auto-continue`，明确 `private=false`，只推送已提交的公开源码、文档和 `evidence/`，绝不包含 `GOAL.md`、`.lab/`、原始 rollout、密钥或设备路径。创建后推送并读回主要文件和提交 SHA。

通知方面，原安装结果 Telegram 已发，不重复。provider gate 与当前新版本交付可单独发送一条更新，必须先看最新回执记录以免重复。模拟器按原排队规则，不要自行启动；笔记本始终只走 SSH 后台，不开桌面窗口。

## 2026-12-16 04:47 +08 checkpoint

本次重置后先做只读恢复核对，未重复发布、部署、发消息、装包或模型请求。工作区确认仍为 `main`，HEAD `5b50e08`，未提交项只有本文件和 `install-local.sh`。没有活动的安装器、发布器或 Codex 测试进程。

已核实的部署状态：本机入口 `~/.local/bin/codex-auto` 指向版本 `701ab878d94cb428`，其中 `guard.py`、`history.py`、`requirements.txt` 与当前源一致，隔离 venv 可导入 `websockets 16.1.1`。旧版 `~/.local/share/codex-auto/7c38811` 仍保留。辰星笔记本通过 SSH 后台只读核验仍是旧版 `7c38811`，当前没有相关进程，没有打开窗口或模拟器。

安装器审查已补强。联网 pip 失败时仍可复用显式 `CODEX_AUTO_WEBSOCKETS_SOURCE` 或本机旧安装中的 websockets 副本，版本读取同时支持上游 `tag = version = commit` 和 `__version__` 两种格式，并在复制后由 venv 实际导入校验 14.x–16.x。隔离临时 HOME、`PIP_NO_INDEX=1` 的安装回退实测成功，复用了 16.1.1，未改现有入口。

当前离线验证：`.lab/venv/bin/ruff check ...` 通过，`python -m unittest -v test_history test_guard` 31 项通过，`proxy_lab/verify.py --check` 的 43 个保存检查点通过，Python 编译检查、`bash -n install-local.sh`、`git diff --check` 通过。未进行新的真实模型调用。

仍待完成的原计划事项：提交本次安装器和交接文档修改；随后仅在确认目标仍为旧版后，用 SSH 后台把新源码部署到笔记本并运行本地 `--check`，不启动 GUI；最后通过已有 GitHub MCP 创建公开仓库并读回提交和文件，发送一条包含新交付状态的 Telegram 更新。GitHub 当前无 remote、无 tag、无本地发布记录，因此这些动作尚未重复执行。

## 2026-12-16 05:18 +08 delivery update

完成 `2177e25` 后按上次交接继续，未发模型请求，也没有启动模拟器或桌面窗口。

- 笔记本旧版状态经 SSH 复核后，后台更新了 `guard.py` 与 `history.py`。旧源码已按 SHA 前缀备份，`start.py`、启动器、独立配置和密钥均未改动。更新后 SHA-256 分别为 `69310d0042147e8295ae76e6c2bf7a6fac7b2168712b7b6e7f2c5b3ee9c2c1b5` 和 `1e5bb752de7d47dd371aa0f3e712d59b71e49fce21c8edfa3279067a41036ea1`，与工作区源码一致。远端隔离 Python 可导入 `websockets 16.1.1`，两份源码编译检查通过。未运行 launcher `--check`，因为该检查还需要从现有终端继承星驰密钥，避免读取或打印凭据。
- 一次 SSH 标准输入传输探针未传入数据，曾短暂把两个远端源码目标写为空文件。发现后没有运行入口，立即从刚创建的备份恢复并核对旧哈希。改用 SFTP 临时文件传输、SHA 校验后再替换，最终状态已验证。这个故障和恢复过程保留在此供审计。
- GitHub MCP 认证账户核实为 `midi-HL`。搜索 `user:midi-HL codex-auto-continue` 返回 0 个同名仓库后，已创建公开仓库 `midi-HL/codex-auto-continue`。仓库尚无源码推送，需在本次最终文档提交后推送并读回确认。推送范围只限 `git ls-files` 中源码、README、测试、`evidence/` 和 Windows 安装文件，不包含 `GOAL.md`、`.lab/`、缓存、原始 rollout 或密钥。
- Telegram `telegram-ready` 回执 `message_id 660` 是旧安装通知，不代表当前 provider gate 和本次部署通知已发送。当前增量交付通知尚未发送，待 GitHub 推送和读回成功后只发送一次。

提前压缩仍由 thread provider 与 rollout provider 双重门控，只在 `xingchi` 两边一致时触发。本次部署没有改这个范围，也没有因当前 12zx CLI 配置而对其他站点启用提前压缩。

## 2026-12-16 06:28 +08 checkpoint

重置后核对确认本地工作区干净，`main` 的 `HEAD` 为 `af936df`。上一轮末尾的 `git commit` 工具调用已成功完成，退出码为 0；本次继续先查询了 GitHub 分支，结果为空，确认仓库创建后尚未推送。

已用 Git 的原始提交历史推送到公开仓库 `midi-HL/codex-auto-continue` 的 `main`，保留项目提交链，没有用文件快照重建历史。GitHub MCP `list_commits` 读回最新 SHA `af936df23b40b10385ec31bc4dc88b72e8ac2374`，后续提交链中包含 `2177e254`、`5b50e08a`、`ae43b2f4`、`92979b36`。`RESULT.md` 远端 blob SHA 为 `14ac28a94e41fa4614c227e40872f214f2f465d0`，与本地 `git hash-object RESULT.md` 完全一致。

推送前对全部 24 个已跟踪文件（合计 170,580 字节）进行公开文件扫描，通过。未跟踪/忽略的 `GOAL.md`、`.lab/`、缓存与原始 rollout 未上传。尚需把本次公开推送读回证据和最终 Telegram 回执补进本文件，再提交并同步最后一个记录提交。

## 2026-12-16 06:30 +08 release verification

已将 `2d51efb4941baba3cff1d31eb69fe40a36867e5f` 推送到 GitHub `main` 并读回确认。远端提交列表以该 SHA 开头，并保留至 `92979b36` 的既有历史。对 `af936df` 时的 `RESULT.md` 读回确认，GitHub 返回 blob SHA `14ac28a94e41fa4614c227e40872f214f2f465d0`，与当时本地 `git hash-object` 一致；后续新增的本 checkpoint 提交已再次推送。

交付现状：本机新版本入口此前已安装并核实；辰星笔记本 `guard.py`、`history.py` 已通过 SSH/SFTP 安全更新并哈希一致；31 项回归、43 个代理检查点、Ruff、编译和隔离安装器回退均通过。用户原有“提前压缩仅用于星驰且星驰暂停时停用”的限制保持不变，未发送模型请求或启动 GUI。

最终只剩一条新的 Telegram 交付通知待发送。既有 `telegram-ready` 的 message id 660 是旧版本安装通知，不重复发送。新通知将在最终 RESULT 提交推送并读回成功后发送一次，回执再补记到 RESULT。

## 2026-12-16 06:37 +08 final checkpoint

Telegram 新版交付摘要已发送成功，`message_id 703`。此前 `message_id 660` 属于旧安装通知，没有重复发送。

最终状态核对：本地 `main` 干净，笔记本仅后台源码更新且哈希匹配，公开仓库保留完整本地提交历史，当前公开内容包含本最终报告和 Telegram 交付回执。平台重置前最后一次本地提交调用成功；本轮最终 GitHub MCP 读回曾在获取手机令牌时超时，随后以公开只读端点确认 `main` 与本地 `35c7889c8832e43d1648a02a2005dd74f628e2ea` 一致，并核验 Raw `RESULT.md` 已含当时最新章节。没有额外发布 tag/release，没有真实模型请求、GUI、模拟器、重复安装或重复部署。

截至此处已无待执行的安装或发布动作。压缩逻辑继续限定 Xingchi 双重 provider 匹配，适用范围没有更改。

## 2026-12-16 06:40 +08 post-reset verification

最终恢复回合再次只读核验笔记本。`guard.py` SHA-256 为 `69310d0042147e8295ae76e6c2bf7a6fac7b2168712b7b6e7f2c5b3ee9c2c1b5`，`history.py` 为 `1e5bb752de7d47dd371aa0f3e712d59b71e49fce21c8edfa3279067a41036ea1`；与工作区相同。Windows 独立 Python 仍可导入 `websockets 16.1.1`，源码编译通过。未发现与该独立入口相关的运行进程。此次只读复核没有重复部署或启动应用。
