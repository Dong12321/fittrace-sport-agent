# PRD / AI 工程任务书 · Sprint v0.0.2-P1（真语义混合检索 + Wiki 关联扩展 + 全链路监控看板）

> **致执行 Agent（Codex）**：这是 Sprint v0.0.2-P1 工程任务书，目标是解决 `docs/reviews/代码审查_v0.0.1.md` 中最高价值的 P1 架构短板：让 RAG 用上真正的语义向量双路召回、让 Wiki 链接真正参与检索、补齐全链路 Token/延迟监控聚合看板、并优化教学回答误杀与图重复编译问题。完成后由审查官做逐行 Diff 复审。

---

## 0. 全局约束与红线（MUST FOLLOW）

1. **运行环境**：Python **3.10**（禁止使用未做兼容的 Python 3.11+ 特性）。
2. **禁止触碰**：严禁修改、删除或泄露 `runtime/provider.env`、`runtime/state.sqlite3`、`runtime/knowledge-wiki.sqlite3`、`runtime/cloud-backups/`。
3. **测试隔离与零外网费用**：所有自动化测试必须使用 `tmp_path` 隔离数据库/缓存文件，**不得**向真实百炼或 B 站发网络请求。
4. **向后兼容**：既有 163 项后端测试、23/26 边界探针、前端 `npm test` 必须全部保持通过。

---

## 1. Story 1：RAG 真语义混合召回 + Wiki 1-hop 链接扩展（对应审查 K-02、K-03）

### 具体规格
1. **RAG 复用百炼 `text-embedding-v4` 做真语义向量缓存与混合召回（`rag/retrieval.py` & `backend/app/providers.py` & `backend/app/agent.py`）**：
   - 在 `rag/retrieval.py` 中支持**可选的真实语义向量检索**（由调用方或可注入的 `embedder` 提供，避免在离线/demo/单测模式下触发真实外网调用）：
     - 向量缓存文件路径：`Path(os.environ.get("SPORT_AGENT_RUNTIME_DIR", ...)) / "rag-embeddings-v1.json"`（按当前语料哈希 `corpus_hash` + `model` + `dimensions` 校验，语料更新或管理员编辑文档后自动失效重建；使用临时文件 + 原子 `replace` 写入，参照 `backend/app/intent.py` 的 `_write_dense_cache` 模式）。
     - 当 `agent.py` 的 `retrieve_node` 在 `provider == "bailian"`（且未禁用外部调用）时，可异步准备/传入百炼 `text-embedding-v4` 的查询向量和语料向量；若无 Key、超时、网络失败或 `provider == "demo"`，**安全静默降级**回原有本地 BM25 + LSA，不得让对话失败，并在检索 trace 中标注 `dense_mode: "bailian_embedding" | "local_lsa_fallback"`。
     - **解除真语义召回的一刀切截断**：当 `dense_mode == "bailian_embedding"` 时，即使 `sparse[i] == 0`（字面词完全不重合，例如口语“后场老跑不到位”匹配“后场步法”），只要语义余弦相似度 `dense[i] >= 0.50`，也必须保留进候选池参与 RRF 融合与重排！仅在 `local_lsa_fallback` 模式下保留 `sparse[i] > 0` 保护。
     - **保持同步函数 `retrieve(...)` 向后兼容**：所有直接调用 `rag.retrieve(query, sport, top_k=5)` 的旧代码与测试无需改签名，默认仍可离线运行通过。
2. **Wiki 检索真正利用 `links` 做 1-hop 关联扩展（`wiki.py`）**：
   - 在 `wiki.retrieve(query, sport, top_k=3, *, verified_topic=None)` 中：
     - 先按原有规则命中直接相关页面（`direct`）。
     - 若存在直接命中页面且结果数量不足 `top_k`（或前 1 名直接命中页面带有同专项有效 `links`），沿着 `page["links"]` 做 **1-hop 关联扩展**，把未重复的关联页面作为补充证据加入（若 `verified_topic` 非空，关联扩展也必须遵守 `is_teaching_source` 核验约束，防止把未核验页面混入教学问答！）。
     - 补充进来的关联页面在结果字典中标注 `"via_link_from": parent_page_id`（并在返回的 `trace` 中记录直接命中与关联扩展数量），便于管理端追踪。

### 验收标准
- 单测用 mock embedder 验证：即使 query 与 chunk 字面重叠为 0（`sparse == 0`），开启真实语义向量后仍能靠余弦相似度（`>= 0.50`）成功召回目标 chunk，且缓存命中后不重复调用 embedder；embedder 故障时自动降级回 LSA 且不抛异常。
- 单测验证 Wiki 检索命中页面 A 后，能沿 `links` 带出关联页面 B 并标记 `via_link_from="A"`；且在 `verified_topic` 模式下不会带出未核验的关联页面。

---

## 2. Story 2：全链路 LLM 记账 + `/api/admin/metrics` 监控聚合看板（对应审查 O-01、O-02）

### 具体规格
1. **数据库新增 `llm_usage_ledger` 表（`backend/app/store.py`）**：
   - 字段：
     - `id TEXT PRIMARY KEY`
     - `run_id TEXT NOT NULL`
     - `user_id TEXT NOT NULL`
     - `stage TEXT NOT NULL`（枚举：`intent_embed` / `intent_model` / `rag_embed` / `tool_select` / `generate` / `repair`）
     - `model TEXT NOT NULL`
     - `status TEXT NOT NULL`（`ok` / `error` / `quota_or_rate_limit` / `network_error` 等）
     - `prompt_tokens INTEGER NOT NULL DEFAULT 0`
     - `completion_tokens INTEGER NOT NULL DEFAULT 0`
     - `total_tokens INTEGER NOT NULL DEFAULT 0`
     - `duration_ms REAL NOT NULL DEFAULT 0`
     - `created_at TEXT NOT NULL`
   - 建索引：`CREATE INDEX IF NOT EXISTS idx_usage_created ON llm_usage_ledger(created_at)`、`CREATE INDEX IF NOT EXISTS idx_usage_run ON llm_usage_ledger(run_id)`。
   - 在 `Store` 新增 `record_usage(entries: list[dict])` 与 `metrics(days: int = 7) -> dict` 方法。
2. **全链路采集写入（`backend/app/providers.py` & `backend/app/agent.py`）**：
   - 在 `embed_intent_texts`、`classify_bailian_intent`、`select_bailian_tools`、`generate_bailian`（含 `repair` 阶段）和 `rag_embed` 中，收集每次真实调用（含成功与失败/fallback 尝试）的 `stage`、`model`、`status`、`duration_ms` 和 `usage`（`prompt_tokens` / `completion_tokens` / `total_tokens`，响应缺失时填 0）。
   - 在 `run_chat` 结束（无论成功还是 `guarded` 捕获失败）时，把本次收集到的全部 LLM 调用记录统一写入 `store.record_usage(...)`。
3. **聚合监控接口（`GET /api/admin/metrics?days=7`，`backend/app/main.py`）**：
   - 需 `Depends(admin_user)`，`days` 限制 `1..90`，默认 `7`。
   - 返回清晰 JSON 结构：
     - `days`: int
     - `total_runs`: int、`completed_runs`: int、`failed_runs`: int、`error_rate`: float（0–1，保留 4 位）
     - `latency_ms`: `{"p50": float | None, "p95": float | None, "avg": float | None}`（按每条 run 的总耗时统计）
     - `intent_methods`: dict[str, int]（如 `rules-v2` / `semantic-dense-v1` / `model` 等各层命中数）
     - `tool_failures`: int（轨迹中 `tool_call` 状态为 `error` 的总数）
     - `fallback_count`: int（`llm_usage_ledger` 中非 `ok` 的模型重试/降级尝试次数）
     - `tokens`: `{"prompt": int, "completion": int, "total": int}`
     - `by_stage`: list[dict]（按 `stage` 聚合调用数、失败数、平均耗时、总 Token）
     - `daily`: list[dict]（按自然日聚合 `day`、`runs`、`failed_runs`、`total_tokens`）
4. **管理端监控看板 UI（`frontend/src/Admin.jsx`）**：
   - 在管理端导航新增 **「运行监控」** Tab（调用 `GET /api/admin/metrics?days=7`，支持切换 `7天 / 30天`），用简洁清晰的卡片和表格展示：总对话数与失败率、P50/P95 响应耗时、总 Token 消耗与分阶段明细、模型重试/工具报错次数、意图路由分布。
   - 保持现有精简 CSS 风格，不引入重型第三方图表库。

### 验收标准
- 单测模拟包含多阶段调用（成功 + fallback 失败 + repair）的运行与失败运行，验证 `llm_usage_ledger` 准确落库，`/api/admin/metrics?days=7` 返回的 `total_runs`、`error_rate`、`latency_ms.p50/p95`、`fallback_count`、`tokens.total`、`by_stage` 数值完全准确，非管理员/小程序 Bearer Token 访问返回 403。

---

## 3. Story 3：教学回答正则防误杀 + LangGraph 编译缓存（对应审查 A-04、A-05）

### 具体规格
1. **修复教学回答 `_TRAINING_QUANTITY` 误杀正常动作讲解（`backend/app/agent.py`）**：
   - 当前 `_TRAINING_QUANTITY` 会把“外展 30 度”“停顿 1 秒”“分 3 个要点”“双脚比肩宽 10 厘米”等正常技术讲解直接判违规并整段丢弃回答。
   - 改为**精准拦截编造训练处方/负荷参数**：只拦截明确编造训练计划处方的表达（如 `做\s*\d+\s*组`、`每组\s*\d+\s*次`、`\d+\s*(?:组|轮).{0,6}\d+\s*次`、`\d+\s*(?:kg|公斤|千克|磅|lbs)`、`练(?:习)?\s*\d+\s*分钟`、`休息\s*\d+\s*(?:秒|分钟)` 等），**不再误杀**动作要点计数（如“3 个要点”“2 个步骤”）、身体角度/距离描述（如“30 度”“半步”“10 厘米”）或瞬时发力停顿（如“停顿 1 秒”）。
   - 同时放宽字数硬上限从 `320` 到 `500` 字（与提示词保持合理缓冲，避免中文略长 20 字就被整段扔掉）。
2. **避免每次对话重复编译 LangGraph（`backend/app/agent.py`）**：
   - 通过 `RunnableConfig(configurable={"store": store})` 或模块级缓存编译后的图对象（仅编译一次，每个请求传入当前 `store`），减少每请求重复构图与编译开销，同时保证并发请求间的 `store` 严格隔离、互不串号。

### 验收标准
- 单测验证：教学回答包含“分 3 个要点：双脚外展约 30 度，下放停顿 1 秒，保持核心稳定。”时**不再被降级丢弃**；而包含“建议卧推 60kg 做 4 组每组 10 次”时**仍被准确拦截降级**。
- 单测验证：连续两次不同用户 `store` 并发调用 `run_chat` 复用同一个编译图对象，数据完全隔离不串号。

---

## 4. 必须执行的验证命令与输出要求

修改完成后，在 `E:\桌面\Personal agent\codex` 依次运行并确认全部通过：
1. `.venv\Scripts\python.exe -m pytest tests backend/tests rag/tests -q`
2. `.venv\Scripts\python.exe scripts\probe_boundaries.py`（至少保持 23/26 通过，不得退化）
3. `frontend` 目录执行 `npm.cmd test` 与 `npm.cmd run build`

最终输出简洁完工报告（修改文件清单、Story 1–3 完成情况、测试结果与风险点）。
