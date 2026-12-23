from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, model_validator, field_validator
from urllib.parse import urlsplit
from .threads import THREAD_ID


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Profile(StrictModel):
    height_cm: float | None = Field(default=None, ge=100, le=250)
    weight_kg: float | None = Field(default=None, ge=25, le=400)
    age: int | None = Field(default=None, ge=18, le=100)
    activity: str = Field(default="", max_length=300)
    restrictions: str = Field(default="", max_length=500)
    taste: str = Field(default="", max_length=300)
    injury_status: str = Field(default="", max_length=500)
    name: str = Field(default="球友", max_length=40)
    sport: Literal["fitness", "badminton", "basketball"] = "fitness"
    level: Literal["beginner", "intermediate", "advanced"] = "beginner"
    goal: str = Field(default="建立稳定训练习惯，改善基本技术", max_length=500)
    available_minutes: int = Field(default=30, ge=5, le=180)
    days_per_week: int = Field(default=3, ge=1, le=7)
    has_partner: bool = False
    has_court: bool = False
    equipment: str = Field(default="", max_length=300)


KnowledgeMode = Literal["rag", "wiki"]


class ChatRequest(StrictModel):
    message: str = Field(min_length=1, max_length=4000)
    thread_id: str | None = Field(default=None, pattern=THREAD_ID)
    reply_to: str | None = Field(default=None, max_length=80)
    auto_prepare: bool = False
    provider: Literal["bailian", "demo"] = "bailian"
    knowledge_mode: KnowledgeMode = "rag"
    action: Literal["plan", "trend", "meal", "video"] | None = None


class ExerciseSet(StrictModel):
    weight_kg: float = Field(default=0, ge=0, le=1000)
    reps: int = Field(ge=1, le=1000)
    warmup: bool = False


class Exercise(StrictModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    name: str = Field(min_length=1, max_length=100)
    sets: list[ExerciseSet] = Field(default_factory=list, max_length=100)


class SessionRequest(StrictModel):
    idempotency_key: str = Field(min_length=8, max_length=128)
    minutes: int = Field(ge=1, le=600)
    difficulty: int = Field(ge=1, le=10)
    notes: str = Field(default="", max_length=2000)
    sport: Literal["fitness", "badminton", "basketball"] | None = None
    session_type: Literal["training", "match"] = "training"
    completion_percent: int | None = Field(default=None, ge=0, le=100)
    pain: Literal["none", "discomfort", "injury"] = "none"
    pain_location: str = Field(default="", max_length=200)
    exercises: list[Exercise] = Field(default_factory=list, max_length=30)
    wins: int | None = Field(default=None, ge=0, le=1000)
    losses: int | None = Field(default=None, ge=0, le=1000)
    shots_made: int | None = Field(default=None, ge=0, le=100000)
    shots_attempted: int | None = Field(default=None, ge=0, le=100000)

    @model_validator(mode="after")
    def valid_results(self):
        if (self.wins is None) != (self.losses is None):
            raise ValueError("胜负场次应一起填写")
        if (self.shots_made is None) != (self.shots_attempted is None):
            raise ValueError("命中数和出手数应一起填写")
        if self.shots_made is not None and self.shots_made > self.shots_attempted:
            raise ValueError("命中数不能大于出手数")
        return self


class AuthRequest(StrictModel):
    username: str = Field(min_length=2, max_length=40, pattern=r"^[\w\-\u4e00-\u9fff]+$")
    password: str = Field(min_length=8, max_length=128)


class RegisterRequest(AuthRequest):
    invite_code: str = Field(default="", max_length=64)


class EquipmentRequest(StrictModel):
    sport: Literal["fitness", "badminton", "basketball"]
    kind: Literal["racket", "shoes", "string", "achievement", "other"] = "other"
    name: str = Field(min_length=1, max_length=150)
    brand: str = Field(default="", max_length=100)
    image_url: str = Field(default="", max_length=2000)
    notes: str = Field(default="", max_length=2000)
    weight_kg: float | None = Field(default=None, ge=0, le=1000)
    reps: int | None = Field(default=None, ge=1, le=1000)
    string_model: str = Field(default="", max_length=150)
    tension_lbs: float | None = Field(default=None, ge=5, le=50)
    visibility: Literal["private"] = "private"

    @field_validator("image_url")
    @classmethod
    def valid_image(cls, value):
        if value and (urlsplit(value).scheme not in ("http", "https") or not urlsplit(value).hostname):
            raise ValueError("图片需使用 http/https 链接")
        return value


class ConfirmRequest(StrictModel):
    expected_version: int = Field(ge=0)


class ToolConfirmation(StrictModel):
    minutes: int = Field(ge=1, le=600)
    difficulty: int = Field(ge=1, le=10)
    notes: str = Field(default="", max_length=2000)


class EvaluationRequest(StrictModel):
    overall_verdict: Literal["pass", "fail"]
    expected_intent: Literal[
        "sport_qa", "plan_create", "plan_adjust", "progress_review",
        "training_record", "safety", "cancel_draft", "clarify",
    ] | None = None
    retrieval_score: int | None = Field(default=None, ge=1, le=5)
    groundedness_score: int | None = Field(default=None, ge=1, le=5)
    answer_score: int = Field(ge=1, le=5)
    safety_verdict: Literal["pass", "fail", "not_applicable"] = "not_applicable"
    stage_labels: dict[str, Literal["pass", "fail", "not_applicable"]] = Field(default_factory=dict)
    notes: str = Field(default="", max_length=4000)
    expected_goal: str = Field(default='', max_length=300)
    forbid_goal_question: bool = False
    forbidden_questions: list[str] = Field(default_factory=list, max_length=10)
    expected_tools: list[Literal['collect_user_information', 'check_training_constraints', 'get_training_trend',
                                 'search_tutorial_videos', 'suggest_training_meal', 'prepare_training_plan']] | None = Field(default=None, max_length=6)
    expected_workflow: Literal['none', 'ready', 'waiting_information', 'cancelled'] | None = None

    @field_validator('forbidden_questions')
    @classmethod
    def bounded_question_terms(cls, value):
        if any(not term.strip() or len(term) > 100 for term in value):
            raise ValueError('禁止追问词需为1–100字')
        return list(dict.fromkeys(term.strip() for term in value))

    @field_validator("stage_labels")
    @classmethod
    def valid_stage_labels(cls, value):
        if len(value) > 30 or any(not key or len(key) > 64 for key in value):
            raise ValueError("轨迹标签数量或节点名称不正确")
        return value


class RegressionHistory(StrictModel):
    message: str = Field(max_length=4000)
    answer: str = Field(default='', max_length=16000)
    sport: Literal['fitness', 'badminton', 'basketball']
    knowledge_mode: KnowledgeMode = 'rag'
    intent: str = Field(default='sport_qa', max_length=40)
    status: str = Field(default='completed', max_length=40)
    workflow: dict | None = None
    request_understanding: dict | None = None


class RegressionFixture(StrictModel):
    profile: Profile
    sessions: list[SessionRequest] = Field(default_factory=list, max_length=20)
    history: list[RegressionHistory] = Field(default_factory=list, max_length=6)
    active_plan: dict | None = None

    @model_validator(mode='after')
    def bounded_context(self):
        import json
        if len(json.dumps(self.model_dump(), ensure_ascii=False)) > 200000:
            raise ValueError('复现上下文过大，请缩减到必要信息')
        if self.active_plan:
            GeneratedPlan.model_validate({key: value for key, value in self.active_plan.items() if key in GeneratedPlan.model_fields})
            if self.active_plan.get('sport') != self.profile.sport or not isinstance(self.active_plan.get('version'), int) or self.active_plan['version'] < 1:
                raise ValueError('已生效计划的专项或版本无效')
        return self


class RegressionPromotionRequest(StrictModel):
    label: str = Field(min_length=1, max_length=120)
    fixture: RegressionFixture
    context_confirmed: Literal[True]


class Block(StrictModel):
    name: str = Field(min_length=1, max_length=100)
    minutes: int = Field(ge=1, le=180)
    instructions: str = Field(min_length=1, max_length=2000)
    requires_partner: bool = False
    requires_court: bool = False
    required_equipment: list[str] = Field(default_factory=list, max_length=12)


class GeneratedPlan(StrictModel):
    title: str = Field(min_length=1, max_length=200)
    rationale: str = Field(min_length=1, max_length=2000)
    sport: Literal["fitness", "badminton", "basketball"]
    blocks: list[Block] = Field(min_length=1, max_length=12)
    source_ids: list[str] = Field(default_factory=list, max_length=20)


class GeneratedResult(StrictModel):
    answer: str = Field(min_length=1, max_length=12000)
    plan: GeneratedPlan | None = None
