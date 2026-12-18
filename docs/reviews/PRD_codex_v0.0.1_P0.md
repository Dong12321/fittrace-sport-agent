# PRD / AI 工程任务书 · Sprint v0.0.1-P0（安全加固 + 核心缺陷修复）

> **致执行 Agent（Codex）**：本任务书由产品经理与架构审查官根据 `docs/reviews/代码审查_v0.0.1.md` 与 `reports/boundary-audit-2026-11-19.md` 编写。你负责在 `E:\桌面\Personal agent\codex` 仓库中完成全部 5 个 P0 需求项的编码、测试补全与构建验证。完成后由审查官做逐行 Diff 复审。

---

## 0. 全局约束与红线（MUST FOLLOW）

1. **运行环境**：Python **3.10**（本机 `.venv\Scripts\python.exe` 为 3.10.4，生产 Ubuntu 22.04 为 3.10.12），**严禁使用 Python 3.11+ 专属内置名**（如未做兼容的 `ExceptionGroup`）。
2. **禁止触碰**：
   - 严禁修改、读取敏感内容或删除 `runtime/provider.env`、`runtime/state.sqlite3`、`runtime/knowledge-wiki.sqlite3`、`runtime/cloud-backups/`。
   - 严禁向真实外部服务发请求（测试不得消耗真实百炼额度，不得真实爬取 B 站）。
   - 严禁破坏既有全部单元测试与集成测试。
3. **向后兼容原则**：
   - 邀请码强制注册由环境变量控制（见 Story 1），**未设置环境变量时保持原有测试默认行为**，但一旦启用 `SPORT_AGENT_INVITE_ONLY=1` 或配置了 `SPORT_AGENT_INVITE_CODE`，必须严格拦截无邀请码注册。
   - 保持 `StrictModel`（`extra="forbid"`）安全基线，不弱化已有任何鉴权、来源检查或幂等保护。

---

## 1. Story 1：公网邀请码注册与管理端分享（对应审查 S-01）

### 业务目标
系统已部署到公网，需要阻止陌生人自由注册盗刷百炼 API Key，同时让管理员可以方便地生成邀请码分享给熟人注册使用。

### 具体规格
1. **后端配置与 `/api/auth/me`**：
   - 支持两个环境变量：
     - `SPORT_AGENT_INVITE_ONLY`：值为 `"1" / "true" / "yes"`（不区分大小写）时启用邀请码注册制。
     - `SPORT_AGENT_INVITE_CODE`：可选静态口令（非空时亦视为开启邀请码注册，并允许使用该口令注册，方便快速分享）。
   - `GET /api/auth/me` 保留既有字段，并新增：
     - `"invite_required": bool` — 当 `db.has_users()` 为真且启用了邀请制（`SPORT_AGENT_INVITE_ONLY` 为真或 `SPORT_AGENT_INVITE_CODE` 非空）时为 `True`；**首个管理员（`bootstrap_admin=True`）永远不需要邀请码**。
2. **数据库与管理接口（`backend/app/store.py` & `backend/app/main.py`）**：
   - 在 `state.sqlite3` 新增表 `invite_codes`：
     - `code TEXT PRIMARY KEY`（随机安全码，如 10–12 位大写字母+数字，去掉易混淆字符）
     - `label TEXT NOT NULL DEFAULT ''`（备注：给谁用的，限 60 字）
     - `max_uses INTEGER NOT NULL DEFAULT 1`（1–100，支持一次性或多人共用）
     - `used_count INTEGER NOT NULL DEFAULT 0`
     - `created_by TEXT NOT NULL`
     - `created_at TEXT NOT NULL`
     - `expires_at REAL`（可选过期时间戳，默认可 7 天或不过期）
     - `revoked INTEGER NOT NULL DEFAULT 0`
   - 管理员接口（需 `Depends(admin_user)`，小程序 Bearer token 不可调）：
     - `GET /api/admin/invites`：返回邀请码列表（按创建时间倒序）。
     - `POST /api/admin/invites`：创建邀请码，接收 `StrictModel`：`label: str = ""`（max 60）、`max_uses: int = 1`（1..100）、`expires_days: int | None = 7`（1..365 或 `None`）。
     - `DELETE /api/admin/invites/{code}`（或 `POST /api/admin/invites/{code}/revoke`）：作废邀请码（置 `revoked=1`）。
3. **注册校验与原子扣减（`POST /api/auth/register`）**：
   - `AuthRequest`（或新增 `RegisterRequest(AuthRequest)`）：允许可选字段 `invite_code: str = Field(default="", max_length=64)`，保持 `login` / `mobile_login` 仍只接收 `username + password`。
   - 当 `invite_required` 为 `True` 且已有用户时：
     - 若 `invite_code` 为空或无效/已过期/已作废/已用完，返回 **HTTP 403**，明确中文提示 `"需要有效的邀请码才能注册"`（或 `"邀请码无效、已过期或已用完"`）。
     - 校验与 `used_count += 1` + 插入用户必须在**同一个 SQLite `BEGIN IMMEDIATE` 事务**中原子完成，防止并发双花一次性邀请码，且若用户名已存在（409）不得消耗邀请码次数！
     - 静态环境变量 `SPORT_AGENT_INVITE_CODE` 使用 `hmac.compare_digest` 恒定时间比对。
4. **前端同步更新（`frontend/src/App.jsx` & `frontend/src/Admin.jsx`）**：
   - 登录/注册页 `Auth`：当 `mode === 'register'` 且 `info?.invite_required` 为真时，显示必填「邀请码」输入框，注册提交时携带 `invite_code`（登录提交时**不要**携带 `invite_code`，避免 `AuthRequest` 报 extra forbidden）。
   - 管理后台 `Admin.jsx`：在管理端增加「邀请码管理」区域/Tab（保持与现有简洁风格一致），支持：填写备注与可用次数生成邀请码、一键复制邀请码、查看已用/总次数和状态、一键作废。
   - 必须运行 `npm run build` 更新 `frontend/dist`。

### 验收标准
- 未设环境变量时，所有旧测试无邀请码注册仍通过。
- 开启 `SPORT_AGENT_INVITE_ONLY=1` 时：首个管理员无需邀请码可注册；第二个用户无邀请码注册返回 403；使用管理员生成的一次性邀请码注册成功（200），再次复用同一邀请码被拒（403）；用户名冲突（409）不消耗邀请码次数；作废后无法使用。

---

## 2. Story 2：真实客户端 IP 限流与 `/api/chat` 频控配额（对应审查 S-02、S-03）

### 具体规格
1. **修复受信任代理下的真实客户端 IP 提取（`backend/app/main.py`）**：
   - 新增辅助函数 `client_ip(request: Request) -> str`：
     - 仅当 `request.client.host` 属于受信任本机代理 `{"127.0.0.1", "::1"}` 时，读取 `X-Real-IP`（去空白）或 `X-Forwarded-For` 的第一跳 IP；否则直接使用 `request.client.host`（防止公网直连时伪造头绕过）。
   - `auth_limit(request)` 改用 `client_ip(request)` 作为限流键，避免 Nginx 反代下所有公网用户共用 `127.0.0.1` 限流桶。
2. **新增 `/api/chat` 频控与每日真实模型调用配额（`backend/app/main.py` & `backend/app/store.py`）**：
   - **分钟级频控**：按 `user["id"]` 滑动窗口 60 秒内限制次数，默认 `SPORT_AGENT_CHAT_RPM=12`（支持环境变量覆盖；测试环境可通过环境变量调整）。超限返回 **HTTP 429**，中文提示 `"对话请求过于频繁，请稍后再试"`。
   - **每日真实模型调用配额**：
     - 仅针对 `body.provider == "bailian"` 且 `user["role"] != "admin"` 生效（管理员豁免，离线演示模式 `demo` 不计入）。
     - 默认上限 `SPORT_AGENT_DAILY_CHAT_LIMIT=50`（环境变量可配，设为 `0` 表示不限制）。
     - 基于 SQLite 中当天（UTC 或本地自然日一致即可，建议清晰记录）该用户已发起的 `bailian` 对话数或独立计数表判断；超限返回 **HTTP 429**，提示 `"今日 AI 对话次数已达上限，请明天再试或切换离线演示模式"`。

### 验收标准
- 模拟两个不同 `X-Real-IP`（客户端地址为 `127.0.0.1`）触发登录限流时，互不影响。
- 连续请求 `/api/chat` 超过 `SPORT_AGENT_CHAT_RPM` 返回 429；普通用户超过 `SPORT_AGENT_DAILY_CHAT_LIMIT` 返回 429，管理员不受日上限拦截，`demo` 模式不受日上限拦截。

---

## 3. Story 3：修复 Python 3.10 工具异常兼容与预算边界（对应审查 A-01、A-03）

参考 `reports/boundary-audit-2026-11-19.md` 中 T03–T10 与 A01：
1. **Python 3.10 异常兼容**：
   - 在 `backend/app/function_tools.py` 中安全定义 `_EXCEPTION_GROUP = getattr(builtins, "ExceptionGroup", ())`（或等效兼容写法），并显式捕获 `asyncio.TimeoutError` 与 `TimeoutError`，杜绝 Python 3.10 下出现 `NameError: ExceptionGroup`。
2. **工具异常与非法返回值隔离**：
   - 捕获工具内部未预期异常（如 `TypeError` 等），并校验工具返回值必须为 `dict`（若返回 `None` 或非 `dict`，转为 `{"status": "unavailable", "error_type": "InvalidToolResult"}` 并记 `status="error"`），不得导致整次对话抛未捕获异常崩溃。
3. **失败上限即时生效**：
   - 在工具循环中**每次**工具执行结束后立即累加失败次数并检查上限（`max_failures`），达到上限立即停止后续工具执行，记录终止原因为 `"failure_limit"`。
4. **超时保留已成功结果并补齐错误轨迹**：
   - 每次调用工具**前**记录起始时间；遇到超时或取消时，为当前失败工具写入明确的 `tool_call` 错误 span（含 `error_type="TimeoutError"`），并且**保留本轮或前序已经成功的工具结果**，不要把整个 `results` 清空。
5. **兜底路径共享总预算**：
   - 当模型工具决策失败进入本地 fallback 路径时，必须遵守剩余总时间预算、调用次数上限与失败次数上限，且计入调用计数，不得在时间预算已耗尽时仍继续执行。
6. **`null` 参数显式记录**：
   - 区分“模型未调用该工具”与“模型传入 `arguments=None`”，当传入非法 `null` 时不得静默当作默认参数而不留痕——要么直接按参数校验失败处理，要么在 trace 中显式记录 `invalid_arguments` / fallback 原因。

---

## 4. Story 4：修复饮食过敏/忌口红线漏洞（对应审查 A-02）

参考 `reports/boundary-audit-2026-11-19.md` 中 D01、A02、W02、D02：
1. **单餐推荐强制合并用户档案禁忌（`backend/app/function_tools.py`）**：
   - 执行 `meal` 工具时，必须从 `profile.get("restrictions", "")`（以及 `workflow` 已收集的 `restrictions` 如有）提取过敏/忌口与素食约束，与本轮消息和模型参数做**强制并集合并**，再做食物过滤。
   - 例如档案写着“对鱼过敏，不吃鱼”，用户仅说“推荐晚餐”，返回结果中**绝对不能出现清蒸鱼**。
2. **全排除时返回明确无候选状态**：
   - `meal_suggestions()` 若过滤后所有分类均无可用候选（`options == []`）或关键蛋白质/主食全部被排除导致无有效餐食组合时，不得返回 `status="ok"` + 空 `groups`，应返回 `status="no_valid_options"` 并给出清晰的缺失提示，同时在 `agent.py` 的 `tool_answer()` 中做对应中文说明。
3. **跨轮饮食计划工作流保留已确认过敏（`backend/app/coaching_workflow.py`）**：
   - 跨轮收集 `restrictions` 时，将过敏/忌口做增量并集合并而非整句覆盖。
   - 当用户后续轮说“口味清淡，没有其他忌口 / 没别的不吃”时，**必须保留第一轮已确认的过敏原（如“花生过敏”）**，不得用第二轮整句将其覆盖清除。

---

## 5. Story 5：修复知识编辑丢失核验状态（对应审查 K-05）

- 修改 `rag/retrieval.py` 中的 `save_document()`（及按需调整 `wiki.py`）：
  - **新增**文档时，默认 `verified=False`、`review_status="not_professionally_reviewed"`。
  - **编辑已有**文档时，若调用方未显式要求降级审核状态，应保留原文档的 `verified`、`review_status`、`source_checked_at`（与 `kind`），避免管理员仅修正错别字或补充媒体链接后，导致已对照原文的教学资料在教学问答 `is_teaching_source()` 中永久消失。

---

## 6. 必须执行的验证命令与输出要求

修改完成后，请在项目根目录 `E:\桌面\Personal agent\codex` 依次运行并确认全部通过：
1. `.venv\Scripts\python.exe -m pytest tests backend/tests rag/tests -q`（必须全绿，且包含你为 Story 1–5 新增的单元测试）
2. `.venv\Scripts\python.exe scripts\probe_boundaries.py`（检查并汇报此前失败的 T03–T10、A01、A02、D01、D02、W02 的最新 PASS/FAIL 对比；注意：不要修改真实用户 `runtime/state.sqlite3`）
3. `frontend` 目录执行 `npm test` 与 `npm run build`（必须全部通过）

最终回答请按以下结构输出简洁报告：
1. **修改文件清单**（文件路径 + 改动摘要）
2. **逐 Story 完成情况对照**（Story 1–5）
3. **验证命令与实际结果**（pytest 用例数、`probe_boundaries.py` 前后对比、`npm test` / `npm run build` 结果）
4. **遗留项或需审查官重点复核的风险点**
