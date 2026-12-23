# 循练离线验收

最近一次见[复训、流式回答与备份验收](../issues/012-停练后继续制定计划.md)。历史记录见[在对话里完成多项任务](../issues/011-对话中连续处理多项任务.md)、[体重和训练负重](../issues/010-饮食计划区分体重与训练负重.md)和[训练计划验收](2026-12-19-训练计划验收.md)。检查结束后，由 Codex 读报告并按[持续改进流程](../workflows/improvement.md)行动。

在“循练网页”根目录双击 [验收.cmd](../验收.cmd) 运行全量检查，或在 PowerShell 使用下面的命令。文件所在位置见 [目录迁移表](../decisions/001-目录与测试归档.md)。

| 命令 | 会检查什么 | 用途 |
|---|---|---|
| `.\验收.cmd quick` | 路径、报告判定、关键条件和请求规则、前端及两个仓库内小程序测试 | 改动后的快速反馈 |
| `.\验收.cmd plan` | 对话、追问、条件合并、拒绝、器材约束、确认、临时例外、饮食体重、边界检查和意图集 | 包含[连续对话](tests/integration/test_conversation.py)和 [W03 专项](tests/integration/test_nutrition_weight.py) |
| `.\验收.cmd evals` | 边界检查、完整条件的 Agent 题、合成用户、RAG 与 Wiki 工作流、检索与意图指标 | 对比应用行为 |
| `.\验收.cmd full` | 全部 pytest、仓库内 Node 测试、生产构建、接口自检和 evals | 跨模块改动和交付 |
| `.\验收.cmd boundary` | 26 项独立边界检查（含 5 项辅助诊断） | 必须全部通过，包括 E01 轨迹循环检查 |
| `.\验收.cmd legacy` | 旧 Agent 题集原样重放，不补充任何档案 | 历史诊断。当前为 9/13，退出码 1，见 [007](../issues/007-调整意图与前置条件.md) |

先有项目的 Python 虚拟环境和前端依赖，详见 [根目录说明](../README.md)。也可直接运行 `.\.venv\Scripts\python.exe -B workflows/check.py full`。所有检查用临时数据库，默认不调用外部模型。不会启动常驻服务、替用户确认真实计划或导出历史账号记录。

每次执行会新建 `evals/runs/<时间>-<范围>/`。先看 `验收结果.md`，逐项日志、JUnit XML 和 JSON 留在同目录。机器读取 `summary.json` 和进程退出码。0 表示当前范围的必达条件通过，另看“有遗留”与逐题变化，1 表示至少一个检查未通过，命令用法错误也会返回非零值。在 Windows 中可用 `$LASTEXITCODE` 读取。运行结果不纳入 Git，长期要保留的结论经过脱敏后再写入问题记录。

## 怎样读结果

[复盘程序](../workflows/review.py) 用 [变更前基线](baselines/offline-20261219.json) 对照原题。基线来自 12 月 18 日最后的全量与旧题回放、12 月 19 日的隔离边界复测。输入摘要使用排序后的紧凑 JSON，忽略空白，检测原题内容变动。改变前提后需单独建组，禁止以新结果自动覆盖参照。

- 日常 plan、evals、full 用相同的严格边界标准。失败、漏题、重复题、明细与总数矛盾或进程异常都会阻止通过。原来允许单列的 E01 现在也必须通过。
- 离线意图的 64 题按主、次标签逐题对照。两个标签集都必须全对，修好的旧题不能再次退步。检索从返回文档编号重算排名和指标，新漏召回会阻止通过，排名变化另记。离线结果不能代表在线模型。
- 全量检查按[旧测试名册](baselines/tests-20261218.json)核对原来的 248 项 Python 和 17 项 JavaScript。新加题不能代替缺失的旧题。`inputs.json` 保存主要源码、题目和测试的校验值，开始和结束时不一致会阻止通过。依赖版本、操作系统及私有运行目录不在此清单中。
- [工作流程](../workflows/evaluation-review.md) 要求 Codex 阅读本轮报告。`summary.json` 的 `review` 区分新增失败、已恢复、仍失败和下一步。未选范围没有通过结论。机器检查不替代业务判断。

## 题集和测试

| 资产 | 当前内容 | 如何运行或核对 |
|---|---|---|
| [意图](cases/intent_eval.json) | 64 条标注题，独立于 [104 条匹配样例](../src/data/intent_examples.json) | 离线规则和精确样例匹配，单独报告分类准确率 |
| [检索](cases/rag_eval.json) | 30 题 | Hit@5 与 MRR@5，见 [RAG](../src/rag/README.md) |
| [Agent](cases/agent_eval.json) | 13 题，保留初版断言 | 现行验收搭配 [四份补充档案](cases/plan_profiles.json)。[缺条件测试](tests/integration/test_intake_prerequisites.py) 另测原输入 |
| [管理端基础工作流](cases/workflow_eval.json) | 10 题 | 离线各跑一次 RAG 与 Wiki，核对实际工具、结果与执行轨迹 |
| [连续对话](tests/integration/test_conversation.py) | 个人查询、多项任务、改口、确认、工具故障和错误回执 | `plan` 和 `full` 都执行。[网页测试](tests/web/api.test.mjs)额外检查会话恢复和打卡回执 |
| [计划多轮回放](cases/005-plan-constraints.json) | 5 个多轮对照 | [检查代码](tests/integration/test_plan_constraints.py)，见 [问题 005](../issues/005-多轮训练条件.md) |
| [计划与动作限制](tests/backend/test_plan_limits.py) | 口语、否定、冲突、分项时长、漏报依赖和草稿版本 | [完整对话与 API](tests/integration/test_plan_contract.py)，见 [问题 009](../issues/009-训练计划意图与器材校验.md) |
| [验收程序自检](tests/test_review.py) | 缺题、重复、跳过、明细矛盾、输入变动和进程成功但样例失败 | `quick` 和 `full` 都执行 |
| [五用户模拟](scripts/evaluate_five_users.py) | 新手、饮食限制、安全路由、写入确认、账号隔离 | 演示模型，不评定训练效果 |
| [前期种子](cases/03_首批工程评测种子.jsonl) | 12 条早期样例 | 资料留存，未算进当前通过数 |
| [自动化测试](tests/) | 后端、集成、检索、网页、小程序、连通探针 | `.\.venv\Scripts\python.exe -m pytest -q` 只运行 Python，完整检查包括 Node 与构建 |

## 千条意图评测和四轮对话

新增两套诊断，详见[首次对比、错例和统计口径](../issues/016-意图扩展评测与多轮回放.md)。全量验收会检查题库完整性和部分四轮用例。以下命令单独跑完整诊断，报告留在新目录，命令结束只表示回放完成。旧的 64 题验收和线上服务均保持原样。

```powershell
$python = '.\.venv\Scripts\python.exe'
$run = Join-Path 'evals/runs' (Get-Date -Format 'yyyyMMdd-HHmmss-fff')
& $python -B evals/scripts/evaluate_intent_expansion.py --output-dir "$run/intent"
& $python -B evals/scripts/replay_conversation_matrix.py --output-dir "$run/turns"
```

- [单轮题库](cases/intent_expansion_v1.json)含 1,024 条合成基础题。每条另有一个口语变体和一个引述变体，按基础题编号配对。先读 `intent/评测结果.md`，再用 `评测题库.csv` 查题，`metrics.json` 查分类指标，`trace.jsonl` 查每次判定。三组分开报告。复测时保留上轮目录，把 `--compare "$run/intent"` 传给同一脚本，并指定新输出目录。
- `待复核.csv` 隐藏了预期和预测。首轮仅看输入和专项填写主次意图与理由，之后用样本编号关联轨迹的 `review_id`。遇到需要前文才能确定、标注有争议或用户意图与引述混淆的题，保留原始记录和改判理由。未复核的候选题不作为人工判定。
- [四轮矩阵](cases/intent_conversation_matrix_v1.json)在临时数据库中生成 128 组对话，核查追问、改口、取消与重复确认。先读 `turns/summary.json`，按场景编号查 `conversations.jsonl`。每组从新数据库开始，使用 demo 和进程内读写，不走外部模型。
- [冻结清单](cases/intent_expansion_v1.manifest.json)核对题目、标签、旧题与匹配样例的摘要。修改语料时保留旧版，生成新版本后分别计分。衍生变体和被引用原句都属于评测数据，不得把错题原文复制进路由样例库再测。

## 原有档案与实际反馈

[旧验收记录](reports/TEST_REPORT.md) · [原始报告](reports/) · [界面截图](reports/browser/) · [2026-12-18 迁移验收](2026-12-18-迁移验收.md)

现有管理端的“运行记录与人工评审”可以保存正确预期，通过“核对复现条件并加入回归”收录案例，再在“自动回归”选择人工评审回归或基础流程。真实记录仍在原 `runtime` 数据库。离线命令不读取这些私有题，管理端的重跑也不会自动改代码。若某个案例需要改代码，把脱敏现象与期望交给 Codex，由它提取最小测试并实施修复。

[历史故障探针](scripts/probe_boundaries.py) 已按题接入。真实模型、云端操作和微信真机检查不纳入默认验收。独立小程序的测试位于仓库之外，在上层目录单独运行。
