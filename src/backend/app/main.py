import json
import logging
import os
from urllib.parse import urlsplit

from fastapi import FastAPI, HTTPException, Request, Depends, Response, UploadFile, File, Form, Query
from pydantic import BaseModel, Field, ValidationError
from starlette.concurrency import run_in_threadpool
from typing import Literal
from collections import defaultdict, deque
from threading import Lock
import time
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from .streaming import events
from .threads import PAGE
from fastapi.staticfiles import StaticFiles

from project_paths import REPORTS, RUNS, SRC
from .agent import AgentRunError, run_chat
from .providers import model_budget
from .interactions import Selection, adjust_draft, adjustment, compact_answer, describe, resolve
from .evaluation import BatchRequest, compare_queries, dataset, run_batch
from .models import ChatRequest, ConfirmRequest, Profile, SessionRequest, AuthRequest, RegisterRequest, EquipmentRequest, EvaluationRequest, ToolConfirmation, KnowledgeMode, StrictModel
from .mcp_client import execute_confirmed_record
from .store import Conflict, InvalidInvite, Store
from .tracing import redact, trace
from .images import MAX_IMAGE_BYTES, IMAGE_CONTENT_TYPES, prepare_image
from .presentation import readable_references, user_evidence, user_plan
from .models import RegressionPromotionRequest
from .regression import fixture_from_run, reviewed_case

app = FastAPI(title="循练 · 本地运动 Agent", version="0.1.0")
app.add_middleware(CORSMiddleware, allow_origins=["http://127.0.0.1:5173", "http://localhost:5173", "http://127.0.0.1:8000", "http://localhost:8000"], allow_methods=["GET", "POST", "PUT", "DELETE"], allow_credentials=True, allow_headers=["Content-Type"])


@app.middleware("http")
async def local_origin_guard(request: Request, call_next):
    # Loopback binding alone does not prevent a browser on an unrelated origin posting data.
    origin = request.headers.get("origin")
    try:
        parsed = urlsplit(origin) if origin else None
    except ValueError:
        return JSONResponse(status_code=403, content={"detail": "请求来源无效。"})
    same_local_origin = parsed and parsed.scheme == "http" and parsed.hostname in {"127.0.0.1", "localhost"} and parsed.netloc == request.headers.get("host")
    dev_origin = origin in {"http://127.0.0.1:5173", "http://localhost:5173"}
    allowed_origins = {item.strip().rstrip("/") for item in os.getenv("SPORT_AGENT_WEB_ORIGIN", "").split(",") if item.strip()}
    deployed_origin = parsed and origin in allowed_origins and parsed.netloc == request.headers.get("host")
    if origin and not (same_local_origin or dev_origin or deployed_origin):
        return JSONResponse(status_code=403, content={"detail": "本地原型仅接受本地页面请求。"})
    # Drop excess traffic before parsing even an invalid login or registration body.
    if request.method == "POST" and request.url.path.rstrip("/") in {
        "/api/auth/login", "/api/auth/register", "/api/auth/mobile/login",
        "/api/auth/mobile/pairing", "/api/auth/mobile/exchange",
    }:
        try:
            rate_limit(_auth_attempts, client_ip(request), _int_env("SPORT_AGENT_AUTH_RPM", 30, 1),
                       "登录或注册请求过于频繁，请稍后重试")
        except HTTPException as exc:
            return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail}, headers=exc.headers)
    return await call_next(request)


COOKIE="courtwise_session"
_auth_attempts=defaultdict(deque)
_chat_attempts=defaultdict(deque)
_rate_lock = Lock()


def store():
    return Store()


def mobile_token(request: Request):
    header = request.headers.get("authorization", "")
    return header[7:] if header.startswith("Bearer ") else None


def optional_user(request: Request):
    if request.headers.get("authorization"):
        return store().mobile_session_user(mobile_token(request))
    return store().session_user(request.cookies.get(COOKIE))


def current_user(request: Request):
    user=optional_user(request)
    if not user:
        raise HTTPException(401,"请先登录")
    return user


def user_store(user=Depends(current_user)):
    return Store(user_id=user["id"])


def admin_user(request: Request, user=Depends(current_user)):
    if user["role"] != "admin" or request.headers.get("authorization"):
        raise HTTPException(403,"需要管理员权限")
    return user


def public_run(run):
    result = {k:v for k,v in run.items() if k not in ("trace","provider_attempts","trace_meta", "context_snapshot", "links", "other_results")}
    evidence = user_evidence(run.get("evidence", []))
    result.update(answer=readable_references(run.get("answer", ""), evidence), evidence=evidence)
    if editor := adjustment(run):
        result["adjustment"] = editor
    if interaction := describe(run):
        result["interaction"] = interaction
        result["other_answer"] = readable_references(compact_answer(run), evidence)
    if (run.get("tool_action") or {}).get("status") == "pending" and "other_results" in run:
        other = compact_answer({**run, "answer": run["other_results"]})
        result["card_answer"] = readable_references(other, evidence)
    if run.get("proposal_answer"):
        result["proposal_answer"] = readable_references(run["proposal_answer"], evidence)
    result["draft_plan"] = user_plan(run.get("draft_plan"), evidence)
    if rule_run := run.get("links", {}).get("rule"):
        result["pending_rule"] = rule_run
    return result


def scoped_state(db, full=False, *, runs=None):
    result=db.state(runs=runs)
    if not full:
        result["runs"]=[public_run(r) for r in result["runs"]]
        result["active_plan"]=user_plan(result.get("active_plan"))
    return result


def client_ip(request: Request) -> str:
    host = request.client.host if request.client else "local"
    if host in {"127.0.0.1", "::1"}:
        real = request.headers.get("x-real-ip", "").strip()
        forwarded = request.headers.get("x-forwarded-for", "").split(",", 1)[0].strip()
        return real or forwarded or host
    return host


def _int_env(name: str, default: int, minimum: int = 0) -> int:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    try:
        return max(minimum, int(raw.strip()))
    except ValueError:
        logging.getLogger(__name__).warning("Invalid integer env %s=%r; using default %s", name, raw, default)
        return default


def rate_limit(buckets, key, limit, detail):
    with _rate_lock:
        now = time.monotonic()
        if len(buckets) > 256:
            stale = [k for k, q in buckets.items() if not q or q[-1] <= now - 60]
            for k in stale:
                del buckets[k]
        queue = buckets[key]
        while queue and queue[0] <= now - 60:
            queue.popleft()
        if len(queue) >= limit:
            raise HTTPException(429, detail, headers={"Retry-After": "60"})
        queue.append(now)


def auth_limit(request, username=None):
    ip = client_ip(request)
    detail = "登录或注册请求过于频繁，请稍后重试"
    db = store()
    if not db.allow_auth("auth/" + ip, _int_env("SPORT_AGENT_AUTH_RPM", 30, 1)):
        raise HTTPException(429, detail, headers={"Retry-After": "60"})
    if request.url.path.endswith("/register"):
        if not db.allow_auth("register/" + ip, _int_env("SPORT_AGENT_REGISTER_RPM", 10, 1)):
            raise HTTPException(429, "注册请求过于频繁，请稍后重试", headers={"Retry-After": "60"})
    elif username is not None:
        # Keep identical public responses for known and unknown login names.
        if not db.allow_auth("login/" + username.strip().casefold(), _int_env("SPORT_AGENT_LOGIN_RPM", 10, 1)):
            raise HTTPException(401, "此账号尝试过于频繁，请一分钟后重试", headers={"Retry-After": "60"})
    return db


def invite_settings():
    return (os.getenv("SPORT_AGENT_INVITE_ONLY", "").strip().lower() in {"1", "true", "yes"},
            os.getenv("SPORT_AGENT_INVITE_CODE", ""))


def login_cookie(response, db, user, request):
    response.set_cookie(COOKIE,db.issue_session(user["id"]),httponly=True,samesite="strict",secure=request.url.scheme=="https",max_age=7*86400,path="/")
    return {"user":user}


@app.get("/api/auth/me")
def me(request: Request):
    db=store()
    bootstrap = not db.has_users()
    return {"user": optional_user(request), "registration_open": True, "bootstrap_admin": bootstrap,
            "invite_required": not bootstrap and any(invite_settings())}


@app.post("/api/auth/register")
def register(body: RegisterRequest,request: Request,response: Response):
    db = auth_limit(request)
    invite_only, static_invite = invite_settings()
    try:
        user=db.register(body.username, body.password, invite_code=body.invite_code,
                         invite_only=invite_only, static_invite=static_invite)
    except InvalidInvite as exc:
        raise HTTPException(403,str(exc)) from exc
    except Conflict as exc:
        raise HTTPException(409,str(exc)) from exc
    return login_cookie(response,db,user,request)


@app.post("/api/auth/login")
def login(body: AuthRequest,request: Request,response: Response):
    db = auth_limit(request, body.username)
    user=db.authenticate(body.username,body.password)
    if not user:
        raise HTTPException(401,"用户名或密码不正确")
    return login_cookie(response,db,user,request)


@app.post("/api/auth/logout")
def logout(request: Request,response: Response):
    if request.headers.get("authorization"):
        store().logout_mobile(mobile_token(request))
    else:
        store().logout(request.cookies.get(COOKIE))
        response.delete_cookie(COOKIE,path="/")
    return {"ok":True}


@app.post("/api/auth/mobile/login")
def mobile_login(body: AuthRequest, request: Request, response: Response):
    db = auth_limit(request, body.username)
    user = db.authenticate(body.username, body.password)
    if not user:
        raise HTTPException(401, "用户名或密码不正确")
    response.headers["Cache-Control"] = "no-store"
    return db.issue_mobile_session(user["id"])


class MobilePairingRequest(StrictModel):
    code: str = Field(pattern=r"^[0-9A-Fa-f]{16}$")


@app.post("/api/auth/mobile/pairing")
def create_pairing(request: Request, response: Response, db=Depends(user_store)):
    if request.headers.get("authorization"):
        raise HTTPException(403, "请在已登录的网页端生成连接码")
    auth_limit(request)
    response.headers["Cache-Control"] = "no-store"
    return db.create_mobile_pairing()


@app.post("/api/auth/mobile/exchange")
def exchange_pairing(body: MobilePairingRequest, request: Request, response: Response):
    auth_limit(request)
    result = store().exchange_mobile_pairing(body.code)
    if not result:
        raise HTTPException(401, "连接码无效或已过期，请在网页重新生成")
    response.headers["Cache-Control"] = "no-store"
    return result


@app.post("/api/auth/mobile/revoke")
def revoke_mobile(request: Request, db=Depends(user_store)):
    if request.headers.get("authorization"):
        raise HTTPException(403, "请在网页端管理设备授权")
    db.revoke_mobile_sessions()
    return {"ok": True}


@app.get("/api/health")
def health():
    return {"status":"ok","storage":"sqlite-multiuser","provider":"bailian"}


@app.get("/api/state")
def state(db=Depends(user_store), user=Depends(current_user), *, thread_id: str | None = None,
          knowledge_mode: KnowledgeMode = "rag"):
    sport = db.profile()["sport"]
    if thread_id is None:
        # Clients predating multiple conversations must never get a merged transcript.
        return dict(scoped_state(db, runs=db.legacy_history()), user=user)
    threads = db.thread_list(sport, knowledge_mode)
    if thread_id == "latest":
        thread_id = threads[0]["id"] if threads else "new"
    try:
        db = db.in_thread(thread_id)
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    runs = db.chat_history(sport, knowledge_mode, PAGE+1)
    return dict(scoped_state(db, runs=runs[:PAGE]), user=user, threads=threads,
                thread_id=db.thread_id, has_older=len(runs) > PAGE)


@app.get("/api/threads/{identifier}/messages")
def older_messages(identifier: str, before: str = Query(max_length=80),
                   knowledge_mode: KnowledgeMode = "rag", db=Depends(user_store)):
    try:
        rows = db.in_thread(identifier).chat_history(db.profile()["sport"], knowledge_mode, PAGE+1, before)
    except (KeyError, ValueError) as exc:
        raise HTTPException(404, "找不到这段对话。") from exc
    return {"runs": [public_run(r) for r in rows[:PAGE]], "has_older": len(rows) > PAGE}


class RenameThread(StrictModel):
    title: str = Field(min_length=1, max_length=60)
    knowledge_mode: KnowledgeMode = "rag"


@app.patch("/api/threads/{identifier}")
def rename_thread(identifier: str, body: RenameThread, db=Depends(user_store)):
    try:
        return {"title": db.rename_thread(identifier, db.profile()["sport"], body.knowledge_mode, body.title)}
    except KeyError as exc:
        raise HTTPException(404, "找不到这段对话。") from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@app.put("/api/profile")
def update_profile(profile: Profile,db=Depends(user_store)):
    return db.save_profile(profile.model_dump())


class SportSelection(BaseModel):
    sport: Literal["fitness","badminton","basketball"]


@app.put("/api/profile/sport")
def select_sport(body: SportSelection,db=Depends(user_store)):
    return db.select_sport(body.sport)


async def check_chat(request, db, user, *, follow_up=False):
    if not request.message.strip():
        raise HTTPException(422,"请输入问题。")
    rpm = _int_env("SPORT_AGENT_CHAT_RPM", 12, minimum=1)
    rate_limit(_chat_attempts, user["id"], rpm, "对话请求过于频繁，请稍后再试")
    if request.provider == "bailian" and not await run_in_threadpool(db.model_budget, *model_limits(), reserve=False):
        raise HTTPException(429, "今日 AI 调用额度已用完，请明天再试。")
    if request.provider == "bailian" and user["role"] != "admin" and not follow_up:
        limit = _int_env("SPORT_AGENT_DAILY_CHAT_LIMIT", 50, minimum=0)
        if not await run_in_threadpool(db.reserve_daily_chat, limit):
            raise HTTPException(429, "今日 AI 对话次数已达上限，请明天再试")


@app.post("/api/chat")
async def chat(request: ChatRequest, db=Depends(user_store), user=Depends(current_user)):
    await check_chat(request, db, user)
    try:
        return await execute_chat(request, db)
    except AgentRunError as exc:
        return JSONResponse(status_code=exc.status_code,content={"detail":exc.public_message,"run_id":exc.run_id})


@app.post("/api/chat/stream")
async def stream_chat(request: ChatRequest, db=Depends(user_store), user=Depends(current_user)):
    await check_chat(request, db, user)

    async def produce(queue):
        try:
            run = await execute_chat(request, db)
            queue.put_nowait(("done", run))
        except HTTPException as error:
            queue.put_nowait(("error", {"detail": error.detail, "status": error.status_code}))
        except AgentRunError as error:
            queue.put_nowait(("error", {"detail": error.public_message, "status": error.status_code,
                                        "run_id": error.run_id}))

    return StreamingResponse(events(produce), media_type="text/event-stream",
                             headers={"Cache-Control": "no-store, no-transform", "X-Accel-Buffering": "no"})


def model_limits():
    return (_int_env("SPORT_AGENT_USER_MODEL_CALLS", 150, 1),
            _int_env("SPORT_AGENT_SITE_MODEL_CALLS", 1000, 1))


async def execute_chat(request, db):
    try:
        if request.thread_id is not None:
            db = db.in_thread(request.thread_id)
        options = {"action": request.action}
        if request.auto_prepare:
            options["auto_prepare"] = True
        if request.reply_to is not None:
            options["reply_to"] = request.reply_to
        with model_budget(db, *model_limits()):
            return public_run(await run_chat(db, request.message.strip(), request.provider, request.knowledge_mode, **options))
    except AgentRunError:
        raise
    except ValueError as exc:
        raise HTTPException(422,str(exc)) from exc
    except Exception as exc:
        logging.getLogger(__name__).error("Chat run failed: %s",type(exc).__name__)
        raise HTTPException(502,"运行失败，请检查模型配置和本地工具服务；没有回退到演示模式。") from exc


@app.post("/api/chat/{run_id}/select")
async def select_chat(run_id: str, body: Selection, db=Depends(user_store), user=Depends(current_user)):
    try:
        parent = db.run(run_id)
        if parent and parent.get("thread_id"):
            db = db.in_thread(parent["thread_id"])
        with db.claim_selection(run_id, body.knowledge_mode) as source:
            if body.adjust:
                draft = source.get("draft_plan")
                if body.quick or not draft or not db.is_pending_draft(draft["id"], source["sport"]):
                    raise Conflict("这份草稿已失效，请查看最新结果。")
                message, action, selected = adjust_draft(source, body.values, db.profile())
            else:
                message, action, selected = resolve(source, body.values, db.profile(), quick=body.quick)
            request = ChatRequest(message=message, provider=source["provider"],
                                  knowledge_mode=body.knowledge_mode, action=action)
            # One initial chat credit. Actual model calls are always metered.
            if not (selected or {}).get("rule_choice"):
                await check_chat(request, db, user, follow_up=True)
            with model_budget(db, *model_limits()):
                run = await run_chat(db, message, request.provider, request.knowledge_mode,
                                     action=action, selection=selected, continuation=source,
                                     auto_prepare=source.get("auto_prepare", False))
            return public_run(run)
    except Conflict as exc:
        raise HTTPException(409, str(exc)) from exc
    except AgentRunError as exc:
        raise HTTPException(exc.status_code, exc.public_message) from exc
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc


@app.post("/api/chat/{run_id}/tool/confirm")
async def confirm_chat_tool(run_id: str, body: ToolConfirmation, db=Depends(user_store)):
    run = db.run(run_id)
    if not run:
        raise HTTPException(404, "找不到该操作。")
    if not run.get("tool_action"):
        raise HTTPException(409, "该对话没有待确认的训练记录。")
    started = time.perf_counter()
    try:
        result = await execute_confirmed_record(str(db.path), db.user_id, run_id, body.model_dump())
    except Exception as exc:
        logging.getLogger(__name__).warning("Training tool delivery failed: %s", type(exc).__name__)
        pending = next((step for step in run.get("trace", []) if step["node"] == "tool_interrupt"), {})
        db.append_run_trace(run_id, trace("tool_delivery", started, "未收到 MCP 写入结果",
                           status="timeout" if isinstance(exc, TimeoutError) else "error",
                           parent_span_id=pending.get("span_id"),
                           input={"tool": "record_training_session"}, output={"error_type": type(exc).__name__}))
        raise HTTPException(502, "暂未收到工具结果，请刷新检查状态，或用相同内容重试。") from exc
    if "run" not in result:
        raise HTTPException(result["status"], result["detail"])
    return public_run(result["run"])


@app.post("/api/chat/{run_id}/tool/cancel")
def cancel_chat_tool(run_id: str, db=Depends(user_store)):
    try:
        return public_run(db.resolve_training_tool(run_id, "cancel"))
    except KeyError as exc:
        raise HTTPException(404, "找不到该操作。") from exc
    except Conflict as exc:
        raise HTTPException(409, str(exc)) from exc


@app.post("/api/plans/{plan_id}/confirm")
def confirm(plan_id: str,request: ConfirmRequest,db=Depends(user_store)):
    try:
        return db.confirm(plan_id,request.expected_version)
    except KeyError as exc:
        raise HTTPException(404,"找不到该计划草稿") from exc
    except Conflict as exc:
        raise HTTPException(409,str(exc)) from exc


@app.post("/api/sessions")
def record(request: SessionRequest,db=Depends(user_store)):
    try:
        return db.record_session(request)
    except Conflict as exc:
        raise HTTPException(409,str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(422,str(exc)) from exc


@app.get("/api/growth")
def growth(db=Depends(user_store)):
    return db.growth()


@app.get("/api/runs/{run_id}")
def get_run(run_id: str,db=Depends(user_store)):
    result=db.run(run_id)
    if result is None:
        raise HTTPException(404,"找不到该执行记录")
    return public_run(result)


@app.get("/api/equipment")
def equipment(db=Depends(user_store)):
    return db.equipment()


@app.post("/api/equipment")
def add_equipment(body: EquipmentRequest,db=Depends(user_store)):
    return db.save_equipment(body.model_dump())


@app.post("/api/equipment/upload")
async def upload_equipment(data: str=Form(...), file: UploadFile=File(...), db=Depends(user_store)):
    try:
        try:
            body = EquipmentRequest.model_validate_json(data)
        except ValidationError:
            raise HTTPException(422,"装备信息格式不正确，请检查名称和其他字段。") from None
        if file.content_type not in IMAGE_CONTENT_TYPES:
            raise HTTPException(415,"请选择 JPG、PNG 或 WebP 图片。")
        raw = await file.read(MAX_IMAGE_BYTES + 1)
        if len(raw) > MAX_IMAGE_BYTES:
            raise HTTPException(413,"图片不能超过5MB，请压缩后再上传。")
        try:
            image = await run_in_threadpool(prepare_image,raw)
        except ValueError as exc:
            raise HTTPException(422,str(exc)) from exc
        return db.save_equipment(body.model_dump(),image=image)
    finally:
        await file.close()


@app.get("/api/equipment-images/{image_id}")
def equipment_image(image_id: str, db=Depends(user_store)):
    image = db.equipment_image(image_id)
    if image is None:
        raise HTTPException(404,"图片不存在。")
    return Response(image[0],media_type=image[1],headers={"Cache-Control":"private, no-store", "X-Content-Type-Options":"nosniff"})


@app.delete("/api/equipment/{item_id}")
def remove_equipment(item_id: str,db=Depends(user_store)):
    try:
        db.delete_equipment(item_id)
    except KeyError as exc:
        raise HTTPException(404,"找不到该展示条目") from exc
    return {"ok":True}


@app.get("/api/knowledge")
def knowledge(mode: KnowledgeMode="rag", user=Depends(current_user)):
    if mode == "wiki":
        from wiki import knowledge_summary
        return knowledge_summary()
    from rag import knowledge_summary
    return knowledge_summary()


@app.get("/api/knowledge/{document_id}")
def document(document_id: str, mode: KnowledgeMode="rag", revision: int|None=None, user=Depends(current_user)):
    if mode == "wiki":
        from wiki import knowledge_document
        result = knowledge_document(document_id, revision)
    else:
        from rag import knowledge_document
        result = knowledge_document(document_id)
    if result is None:
        raise HTTPException(404,"资料不存在")
    return result


@app.get("/api/admin/users")
def admin_users(user=Depends(admin_user)):
    return store().users()


class InviteRequest(StrictModel):
    label: str = Field(default="", max_length=60)
    max_uses: int = Field(default=1, ge=1, le=100, strict=True)
    expires_days: int | None = Field(default=7, ge=1, le=365, strict=True)


@app.get("/api/admin/invites")
def admin_invites(response: Response, user=Depends(admin_user)):
    response.headers["Cache-Control"] = "no-store"
    return store().invites()


@app.post("/api/admin/invites", status_code=201)
def admin_create_invite(body: InviteRequest, response: Response, user=Depends(admin_user)):
    response.headers["Cache-Control"] = "no-store"
    return store().create_invite(**body.model_dump(), created_by=user["id"])


@app.delete("/api/admin/invites/{code}")
def admin_revoke_invite(code: str, user=Depends(admin_user)):
    if not store().revoke_invite(code):
        raise HTTPException(404, "邀请码不存在")
    return {"ok": True}


@app.get("/api/admin/users/{user_id}/state")
def admin_state(user_id: str,user=Depends(admin_user)):
    if not any(u["id"]==user_id for u in store().users()):
        raise HTTPException(404,"用户不存在")
    return scoped_state(Store(user_id=user_id),full=True)


@app.get("/api/admin/runs")
def admin_runs(user_id: str|None=None,user=Depends(admin_user)):
    if user_id:
        return Store(user_id=user_id).runs()
    users=store().users()
    runs=[dict(r,user_id=u["id"],username=u["username"]) for u in users for r in Store(user_id=u["id"]).runs()]
    return sorted(runs,key=lambda r:r.get("created_at",""),reverse=True)[:200]


@app.get("/api/admin/metrics")
def admin_metrics(days: int = Query(7, ge=1, le=90), user=Depends(admin_user)):
    return store().metrics(days)


@app.get("/api/admin/evaluation-cases")
def admin_evaluation_cases(user=Depends(admin_user)):
    source = dataset()
    return {"version": source["version"],
            "cases": [{key: case[key] for key in ('id', 'label', 'question', 'source')} for case in source['cases']]}


@app.get('/api/admin/regression-cases')
def admin_regression_cases(user=Depends(admin_user)):
    return store().regression_cases()


@app.get('/api/admin/regression-fixture/{run_id}')
def admin_regression_fixture(run_id: str, user=Depends(admin_user)):
    run = store().evaluation_source(run_id)
    if not run:
        raise HTTPException(404, '找不到原始运行')
    return fixture_from_run(run)


@app.post('/api/admin/regression-cases/{run_id}', status_code=201)
def admin_promote_regression(run_id: str, body: RegressionPromotionRequest, user=Depends(admin_user)):
    run = store().evaluation_source(run_id)
    if not run:
        raise HTTPException(404, '找不到原始运行')
    review = next((item for item in store().evaluations() if item['run_id'] == run_id), None)
    try:
        case = reviewed_case(run, review, body)
    except ValueError as error:
        raise HTTPException(409, str(error)) from error
    return store().save_regression_case(case)


@app.delete('/api/admin/regression-cases/{case_id}')
def admin_archive_regression(case_id: str, user=Depends(admin_user)):
    try:
        store().archive_regression_case(case_id)
    except KeyError as error:
        raise HTTPException(404, '找不到该回归用例') from error
    return {'ok': True}


@app.get("/api/admin/evaluation-batches")
def admin_evaluation_batches(user=Depends(admin_user)):
    return store().evaluation_batches()


@app.get("/api/admin/evaluation-batches/{batch_id}")
def admin_evaluation_batch(batch_id: str, user=Depends(admin_user)):
    report = store().evaluation_batch(batch_id)
    if report is None:
        raise HTTPException(404, "找不到该题集评测")
    return report


@app.post("/api/admin/evaluation-batches", status_code=201)
async def admin_run_evaluation(body: BatchRequest, user=Depends(admin_user)):
    try:
        with model_budget(Store(user_id=user["id"]), *model_limits()):
            report = await run_batch(body)
    except KeyError as exc:
        if exc.args == (body.case_id,):
            raise HTTPException(404, "找不到该评测题") from exc
        raise
    except ValueError as exc:
        raise HTTPException(409, str(exc)) from exc
    await run_in_threadpool(store().save_evaluation_batch, report)
    return report


class RewriteComparison(BaseModel):
    original: str = Field(min_length=1, max_length=4000)
    rewritten: str = Field(min_length=1, max_length=4000)
    sport: Literal["fitness", "badminton", "basketball"]
    knowledge_mode: KnowledgeMode


@app.post("/api/admin/compare-rewrite")
def admin_compare_rewrite(body: RewriteComparison, user=Depends(admin_user)):
    return redact(compare_queries(body.original, body.rewritten, body.sport, body.knowledge_mode))


@app.get("/api/admin/evaluations")
def admin_evaluations(user=Depends(admin_user)):
    return store().evaluations()


@app.get("/api/admin/intent-benchmark")
def admin_intent_benchmark(user=Depends(admin_user)):
    name = "intent-evaluation-live-v4.json"
    path = RUNS / name
    if not path.is_file():
        path = REPORTS / name
    try:
        report = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return {key: report[key] for key in ("case_count", "primary_accuracy", "macro_f1", "safety_recall",
                                           "stage_status_counts", "per_intent", "confusion", "failures")
            if key in report}


@app.put("/api/admin/evaluations/{run_id}")
def save_admin_evaluation(run_id: str, body: EvaluationRequest, user=Depends(admin_user)):
    try:
        return store().save_evaluation(run_id, user["id"], body.model_dump())
    except KeyError as exc:
        raise HTTPException(404, "找不到该执行记录") from exc


@app.get("/api/admin/knowledge")
def admin_knowledge(mode: KnowledgeMode="rag", user=Depends(admin_user)):
    return knowledge(mode, user)


@app.put("/api/admin/knowledge/{document_id}")
def edit_knowledge(document_id: str, body: dict, mode: KnowledgeMode="rag", user=Depends(admin_user)):
    if mode == "wiki":
        from wiki import save_document
    else:
        from rag import save_document
    if body.get("id",document_id) != document_id:
        raise HTTPException(422,"资料 ID 不匹配")
    try:
        return save_document(dict(body,id=document_id))
    except ValueError as exc:
        raise HTTPException(422,str(exc)) from exc


@app.get("/api/admin/models")
def admin_models(user=Depends(admin_user)):
    from .providers import bailian_status
    return bailian_status()


dist = SRC / "frontend" / "dist"
if (dist / "assets").exists():
    app.mount("/assets", StaticFiles(directory=dist / "assets"), name="assets")


@app.get("/{path:path}", include_in_schema=False)
def frontend(path: str):
    if path == "api" or path.startswith("api/"):
        raise HTTPException(404, "接口不存在。")
    if not (dist / "index.html").exists():
        raise HTTPException(404, "前端尚未构建，请先运行启动脚本。")
    return FileResponse(dist / "index.html")
