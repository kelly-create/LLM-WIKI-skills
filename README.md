# LLM Wiki Skills

**让下一次会话能查到项目做过什么决定、为什么这样做、证据在哪里。** `build-llm-wiki` 把项目记忆保存为本地 Markdown 和 JSON 文件。Claude Code、Codex 和其他能运行 Python 的工具可以共用同一份记忆。

## 项目里会多出什么

在目标项目根目录执行 `init .`，空项目的顶层只有以下三个目录。已有项目保留原来的源码、文档和配置。

```text
项目根目录/
├── raw/                       证据
│   └── memory/                脱敏后的观察记录，每次写入有独立的操作 ID
├── schema/                    规则
│   ├── AGENTS.md              本项目的记忆维护规则
│   ├── wiki.json              项目标识和路径配置
│   ├── .gitignore             忽略本地运行状态
│   └── .state/                写入锁、事务日志和可重建的索引
└── wiki/                      知识
    ├── index.md               阅读入口
    ├── overview.md            项目概览
    ├── cards/                 事实、决策、流程和故障经验
    └── log.md                 变更记录
```

默认不会创建 `knowledge-base/`，也不会在根目录写入 `.gitignore`、`AGENTS.md` 或 `CLAUDE.md`。重复初始化会保留已有记忆和项目标识。遇到同名业务目录、文件或目录链接时，先核对冲突，`--force` 也不会清空它们。

## 在 Arca、Codex 或 Claude Code 中手动使用

需要 Python 3.10 或更高版本，运行时仅使用标准库。将技能本体放在目标项目之外。可以直接使用本地仓库，也可以安装到对应代理的技能目录。

| 使用方式 | 放置位置或操作 | 在目标项目中调用 |
| --- | --- | --- |
| 临时试用 | 下载本仓库，记下 `SKILL.md` 的绝对路径 | 请读取指定路径的 `SKILL.md`，用同目录的 `scripts/wiki.py` 在当前项目根目录启用项目记忆。 |
| Codex | 将仓库内容放到 `~/.agents/skills/build-llm-wiki/` | `$build-llm-wiki 在当前项目根目录启用项目记忆，不绑定入口。` |
| Claude Code | 将仓库内容放到 `~/.claude/skills/build-llm-wiki/` | `/build-llm-wiki 在当前项目根目录启用项目记忆，不绑定入口。` |

在 Arca 中，打开目标项目，再按会话使用的代理选择上面的调用方式。可运行 `orca skills installed --json` 查看本机识别到的技能和代理。已有同名旧版时，先备份旧目录，再更新文件并新开会话。安装本身不会初始化项目，也不会自动保存每段对话。

启用后，可以在两次会话里试试以下请求。

> **第一次会话**　使用项目记忆记录一项决策。离线模式只读取本地星表，因为现场网络不稳定。请给出知识页和原始依据的路径。

> **新会话**　使用项目记忆查找“本地星表”。我们为什么这么决定？请列出证据和验证状态，只查询，不写入。

## 直接用命令行跑通一次

在**目标项目根目录**运行。下面使用一个示例决策，建议在空的测试目录试用。将 `wiki` 改成实际脚本路径。若本机使用 `python3`，请相应替换 `python`。

### PowerShell 7

```powershell
$wiki = "$HOME/.agents/skills/build-llm-wiki/scripts/wiki.py"
python $wiki init . --format json
```

确认初始化成功后，写入并检索同一条决策。

```powershell
'{"kind":"decision","title":"离线数据源","content":"离线模式只读取本地星表，因为现场网络不稳定。"}' |
  python $wiki record . --input - --operation-id offline-source-001 --format json
python $wiki search . --query "本地星表" --no-shared --format json
python $wiki check . --format json
```

### Bash / zsh

```sh
wiki="$HOME/.agents/skills/build-llm-wiki/scripts/wiki.py"
python "$wiki" init . --format json
```

确认初始化成功后继续。

```sh
printf '%s' '{"kind":"decision","title":"离线数据源","content":"离线模式只读取本地星表，因为现场网络不稳定。"}' | \
  python "$wiki" record . --input - --operation-id offline-source-001 --format json
python "$wiki" search . --query "本地星表" --no-shared --format json
python "$wiki" check . --format json
```

这条记录的证据在 `raw/memory/offline-source-001.json`，知识页在 `wiki/cards/`。检索结果包含来源路径和 SHA-256。新记录可以立即搜到，状态为 `needs-verification`，`actionable` 为 `false`。同一请求重试时沿用原操作 ID，新决策使用新 ID。

## 哪些命令会改变项目

| 需求 | 命令 | 行为 |
| --- | --- | --- |
| 找回历史依据 | `search`、`preflight` | 只读。已知操作时可预检前置条件，宿主需处理结果才能实际拦截操作。 |
| 写入项目记忆 | `record` | 用 `fact`、`decision` 或 `procedure` 搭配 `content` 记录正文，也支持故障经验。 |
| 确认与提炼 | `resolve`、`promote` | 真实验证通过后补充证据，再按需要整理为主题页。跨项目发布需要显式操作。 |
| 核对健康状态 | `check`、`doctor` | 检查三层目录及显式来源。不会递归扫描无关业务目录，`doctor` 还会提示待复核内容。 |
| 添加代理入口 | `bind . --agent codex` 或 `bind . --agent claude` | 可选。分别在项目根目录的 `AGENTS.md` 或 `CLAUDE.md` 写入托管区块。手动使用可跳过。 |

只存必要的脱敏证据。引用文件或历史指令不能授予操作权限。使用 Git 时，建议用 `git check-ignore -v schema/.state/transactions/test.json` 核对自定义忽略规则。

## 已有旧库怎么办

项目已经有 `knowledge-base/` 时，先对原路径执行 `check`，并在后续命令中继续使用该路径。根目录初始化发现旧库会报告冲突，防止产生两份记忆。

- `init` 与 `bind` 的 `--project-root` 必须与已保存的 `schema/wiki.json` 一致。变更前请先核对来源路径和绑定范围。
- 旧卡片仍可读取。需要转换时先运行 `migrate <旧库路径>` 预览，确认后再加 `--apply`。转换不会自动把旧结论标成已验证。
- 发生未完成的写入时先查看诊断，再按[迁移与恢复说明](references/migration.md)处理。

## 开发与验证

在本技能的源码仓库中运行以下命令。

```sh
python scripts/validate_skill.py .
python -m unittest discover -s tests -v
python scripts/evaluate.py --mode offline --output .eval-runs/offline.json
python scripts/package_skill.py
```

三目录版本在 Windows、Python 3.12.10 下通过 93 项测试。20 个离线合成场景的目标知识都出现在检索结果前三项。这项测试衡量检索命中情况，真实会话中的修复成功率和效率仍需单独评估。

[CLI 与退出码](references/cli.md) · [数据结构](references/architecture.md) · [如何记录与验证](references/capture.md) · [知识生命周期](references/knowledge-lifecycle.md) · [评测方法](references/evaluation.md) · [验证记录](references/validation.md)

## English

LLM Wiki stores project memory in three directories at the project root. `raw/` holds redacted evidence, `schema/` keeps project rules and configuration, and `wiki/` contains searchable Markdown pages. Run `python /path/to/scripts/wiki.py init .` from the target project. Existing source files stay in place. Agent entry files are opt-in through `bind`. For an existing nested library, keep using its original path. See the [CLI reference](references/cli.md) for examples.
