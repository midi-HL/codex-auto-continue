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
