# 循练项目地图

循练为健身、羽毛球和篮球用户提供学习、计划、记录与复盘。场景从对话开始，确定的写入由业务层执行。要交给 Codex 做一件事，先看 [如何交付任务](../workflows/README.md)。

| 想知道什么 | 从哪里读 |
|---|---|
| 网页如何流式回答、怎样限制调用与恢复数据 | [对话服务与异地备份](deployment/对话服务与异地备份.md) |
| 怎么运行、配置模型和查看训练记录 | [使用与配置](使用与配置.md) |
| 用户入口、权限和数据归属 | [网页入口](../src/frontend/src/App.jsx)、[FastAPI](../src/backend/app/main.py)、[业务存储](../src/backend/app/store.py) |
| 对话为何进了某一条流程 | [请求理解](../src/backend/app/understanding.py)、[意图分类](../src/backend/app/intent.py)、[流程图实现](../src/backend/app/agent.py) |
| 一句话多个请求、中途改口与失败提示 | [对话分项及结果](../src/backend/app/conversation.py)、[网页对话卡片](../src/frontend/src/Conversation.jsx)、[聊天记录恢复](../src/frontend/src/conversation.js) |
| 哪些信息需要本人确认 | [确认约定](../decisions/004-对话任务与本人确认.md)、[对话确认](../src/backend/app/chat_actions.py)、[训练数据](../src/backend/app/record_details.py)、[个人规则](../src/backend/app/personal_rules.py) |
| 补充条件会保留多久 | [计划信息收集](../src/backend/app/coaching_workflow.py)、[一次性例外](../decisions/002-本次计划与长期档案.md)、[续改草稿](../decisions/003-训练计划条件与确认.md) |
| 为什么某个草稿被拦截 | [动作依赖与器材校验](../src/backend/app/plan_limits.py)、[故障 009](../issues/009-训练计划意图与器材校验.md) |
| 为什么声称调用了工具 | [工具定义和执行](../src/backend/app/function_tools.py)、[MCP 客户端](../src/backend/app/mcp_client.py)、[运行追踪](../src/backend/app/tracing.py) |
| 检索结果与来源 | [RAG](../src/rag/README.md)、[Wiki](../src/wiki.py)、[资料正文](../src/data/exploration_cards.json) |
| 用哪个小程序 | [仓库业务端](../src/miniapp/README.md)、[独立连通性探针](../src/miniapp-connectivity/README.md) |
| 如何验证修复 | [题集、测试、结果](../evals/README.md)、[问题索引](../issues/README.md) |

## 一次计划的检查顺序

1. 从身份和当前专项确定能读到的档案。意图分类区分提问、计划、调整、训练记录和取消。
2. 时间、器材、场地和搭档条件在同一任务中逐项合并。审查 `workflow.collected` 与 `workflow.sources`，再看 `rewrite` 的 `constraints`。若正在修改待确认草稿，核对 `revision_of` 指向本人的可用草稿。
3. 工具 `prepare_training_plan` 返回用于拟定草稿的条件。模型或离线生成器给出候选方案，校验总时长、依赖和来源后保存待确认草稿。
4. 核对 `draft_plan.constraints`，确认前检查 `active_plan` 未改变。用户确认时，存储层检查归属、专项、版本、有效条件和重复提交。保存新修订版与停用旧草稿应当一起成功或一起回退。

## 既有材料

[系统架构与业务样例](系统架构与业务样例.md) 保存原始架构图和边界分析。2026-12-18 更新了路径与部分业务说明，历史章节仍需结合现行测试阅读。[移动端草案](Today调研与健身移动端基础架构.md) 和 [前期规划](planning/) 是设想。[旧版审查记录](reviews/) 与 [部署记录](deployment/) 保留产生时的上下文，不表示现网已经执行。

## 维护入口

项目启动位置与私有运行目录保持在根层。路径变更参照 [迁移表](../decisions/001-目录与测试归档.md)。[通用经验](../memory/README.md) 记录跨任务仍有用的约束。
