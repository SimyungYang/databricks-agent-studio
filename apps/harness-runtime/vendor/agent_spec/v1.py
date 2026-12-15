"""Agent Spec v1 — the single source of truth for an agent definition (implementation plan 4.6).

The form, the copilot and the YAML tab all edit this model. JSON Schema for the UI comes from
``AgentSpec.model_json_schema()``. Object existence / permission checks (R12) live in the compiler.
"""

from __future__ import annotations

import hashlib
import json
from enum import Enum
from typing import Annotated, Any, Literal, Union

from agent_spec.workflow import Workflow
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

SLUG = r"^[a-z][a-z0-9-]{1,46}[a-z0-9]$"
# catalog.schema.leaf — leaf may contain hyphens (UC skills, model services)
UC3 = r"^[a-z0-9_]+\.[a-z0-9_]+\.[a-z0-9_-]+$"


class _M(BaseModel):
    model_config = ConfigDict(extra="forbid")


# ── metadata ─────────────────────────────────────────────
class DataClass(str, Enum):
    public = "public"
    internal = "internal"
    confidential = "confidential"
    restricted = "restricted"


class Scope(_M):
    """Business scope stated explicitly (regulatory requirement): what the agent does / must not do."""
    allowed: list[str] = []
    forbidden: list[str] = []


class CodeSource(_M):
    """Where the agent's code lives (code-authored · migrated agents) — shown on the build tab, never executed from here."""
    folder: Annotated[str, Field(min_length=1, max_length=500)]  # workspace folder · Git folder path
    kind: Literal["workspace", "git", "zip"] = "workspace"
    framework: Annotated[str, Field(max_length=60)] = ""  # original framework label (ADK · LangGraph · CrewAI …)
    entry: Annotated[str, Field(max_length=300)] = ""  # entry file / object (e.g. agent.py:root_agent)
    git_url: Annotated[str, Field(max_length=500)] | None = None


class Metadata(_M):
    name: Annotated[str, Field(pattern=SLUG)]
    display_name: str
    project: Annotated[str, Field(pattern=SLUG)]
    version: Annotated[str, Field(pattern=r"^\d+\.\d+\.\d+$")] = "0.1.0"
    template: str | None = None
    description: Annotated[str, Field(max_length=1024)] = ""
    owner_group: str
    data_class: DataClass = DataClass.internal
    external_facing: bool = False
    high_impact: bool = False
    language: Literal["ko", "en", "multi"] = "ko"
    tags: list[str] = []
    # hub card · chat examples of THIS agent (empty = template's); left out of the canonical JSON when empty
    example_questions: Annotated[list[Annotated[str, Field(max_length=200)]], Field(max_length=5)] = []
    scope: Scope = Scope()
    # how the agent is authored — nocode (builder form) · skill (short instructions + UC skills) · code (framework
    # project). Recorded on traces (agent_studio.authoring_mode); hub · permissions · evaluation ignore it.
    authoring_mode: Literal["nocode", "skill", "code"] = "nocode"
    # code location of a code-authored / migrated agent (T190C2) — left out of the canonical JSON when unset
    code_source: CodeSource | None = None


# ── runtime ─────────────────────────────────────────────
class RuntimeKind(str, Enum):
    shared_harness = "shared-harness"
    agent_runtime = "agent-runtime"
    genie_agent = "genie-agent"
    omnigent = "omnigent"
    job = "job"


class Framework(str, Enum):
    langgraph = "langgraph"
    openai_agents = "openai-agents"
    claude_code = "claude-code"
    codex = "codex"
    cursor = "cursor"
    pi = "pi"
    none = "none"


ALLOWED: dict[RuntimeKind, set[Framework]] = {
    RuntimeKind.shared_harness: {Framework.langgraph},
    RuntimeKind.agent_runtime: {Framework.langgraph, Framework.openai_agents},
    RuntimeKind.genie_agent: {Framework.none},
    RuntimeKind.omnigent: {Framework.claude_code, Framework.codex, Framework.cursor, Framework.pi},
    RuntimeKind.job: {Framework.langgraph, Framework.openai_agents},
}


class Runtime(_M):
    kind: RuntimeKind = RuntimeKind.shared_harness
    framework: Framework = Framework.langgraph
    deployment_name: str | None = Field(default=None, pattern=r"^[a-z][a-z0-9-]{0,16}$")
    instances: Annotated[int, Field(ge=1, le=5)] = 1
    shared_pool: Literal["play", "std", "strict"] | None = "std"


# ── model · instructions · skills ───────────────────────
class Model(_M):
    service: Annotated[str, Field(pattern=UC3)]
    # None = model default (some models, e.g. Claude 5.x reasoning, reject the parameter)
    temperature: float | None = Field(default=None, ge=0, le=2)
    max_tokens: Annotated[int, Field(ge=64, le=32000)] = 2048
    # model selection (engines · model owner, docs/impl-engines.md) — every call still goes through a Unity Gateway
    # model service. project_default = ``service`` (과제 모델 서비스) · fixed = ``endpoint`` (직접 선택) ·
    # auto_tier = cheapest allowed model of ``tier`` first, higher tier on failure. ``fallbacks`` = tried in order
    # when a call fails (429 · 5xx · no access) after the service's own Gateway fallbacks. Defaults are left out of
    # the canonical JSON (hash-neutral).
    mode: Literal["project_default", "fixed", "auto_tier"] = "project_default"
    endpoint: str | None = Field(default=None, pattern=UC3)
    fallbacks: Annotated[list[Annotated[str, Field(pattern=UC3)]], Field(max_length=5)] = []
    tier: Literal["fast", "balanced", "power"] | None = None


class Instructions(_M):
    prompt_ref: str | None = None  # prompts:/<catalog>.<schema>.<name>@production
    text: str | None = None  # draft body (registered in Prompt Registry on publish)
    variables: dict[str, str] = {}

    @model_validator(mode="after")
    def _one(self) -> Instructions:
        if not (self.prompt_ref or (self.text and self.text.strip())):
            raise ValueError("instructions.prompt_ref 또는 text 가 필요합니다")
        return self


class SkillRef(_M):
    ref: Annotated[str, Field(pattern=UC3)]
    version: str | None = None
    loading: Literal["progressive", "always"] = "progressive"

    @property
    def leaf(self) -> str:
        return self.ref.split(".")[-1]


class AutoDiscover(_M):
    """C 혼합 (사용자 확정 2026-12-10): pinned skills stay in ``spec.skills``; the rest is found at run time by the
    harness ``find_skills`` tool within this scope. The model cannot widen it."""
    enabled: bool = False
    scope: list[Literal["project", "standard"]] = ["project", "standard"]
    certified_only: bool = True
    risk_max: Literal["read", "write"] = "read"
    max_loads: Literal[1, 2, 3, 5] = 3


PINNED_SKILLS_SOFT_MAX = 8


# ── tools ───────────────────────────────────────────────
class _Tool(_M):
    id: Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]{1,40}$")]
    auth: Literal["user", "app"] = "user"
    risk: Literal["read", "write", "external"] = "read"
    approval: Literal["none", "ask"] = "none"
    description: str | None = None


class McpServiceTool(_Tool):
    kind: Literal["mcp_service"]
    service: str  # system.ai.genie_one_mcp | c.s.mcp_name
    include_tools: Annotated[list[str], Field(min_length=1)]  # allowlist — empty is an error


class GenieAgentTool(_Tool):
    kind: Literal["genie_agent"]
    space_id: str


class UcFunctionTool(_Tool):
    kind: Literal["uc_function"]
    function: Annotated[str, Field(pattern=UC3)]


class AppMcpTool(_Tool):
    kind: Literal["app_mcp"]
    app_name: str
    path: str = "/mcp"


class A2aTool(_Tool):
    kind: Literal["a2a"]
    agent: str  # hub://<agent_id> (another agent placed on the platform) | https://…/agent-card.json (2nd step)


class SandboxTool(_Tool):
    kind: Literal["sandbox"]


class OmnigentSessionTool(_Tool):
    """Managed Omnigent session (remote session API) — used only by ``harness.mode = passthrough``.
    The bundle is built from this spec: instructions → AGENTS.md, skills → skills/, harness → config.yaml."""
    kind: Literal["omnigent_session"]
    auth: Literal["user", "app"] = "app"  # remote session API needs all-apis → runtime SP (R03 exception)
    harness: Literal["claude-sdk", "codex", "cursor", "pi"] = "claude-sdk"
    timeout_s: Annotated[int, Field(ge=30, le=900)] = 300


Tool = Annotated[
    Union[McpServiceTool, GenieAgentTool, UcFunctionTool, AppMcpTool, A2aTool, SandboxTool, OmnigentSessionTool],
    Field(discriminator="kind"),
]


# ── knowledge ───────────────────────────────────────────
class Retrieval(_M):
    mode: Literal["hybrid", "ann", "full_text"] = "hybrid"
    rerank: bool = False  # POC-15: hybrid by default, reranker is an opt-in chosen by evaluation score
    rerank_columns: list[str] = ["chunk_to_retrieve", "doc_title"]
    top_k: Annotated[int, Field(ge=1, le=50)] = 8
    candidates: Annotated[int, Field(ge=10, le=200)] = 50
    score_threshold: float | None = None
    static_filters: dict[str, list[str] | str] = {}
    query_rewrite: Literal["none", "rewrite", "hyde", "multi_query"] = "rewrite"
    multi_query_n: Annotated[int, Field(ge=2, le=5)] = 3
    synonyms_block: str | None = None
    expand: Literal["none", "neighbors", "parent_doc"] = "neighbors"
    expand_n: Annotated[int, Field(ge=0, le=3)] = 1
    max_chunks_per_doc: Annotated[int, Field(ge=1, le=10)] = 3
    # POC-15: code-like queries (e.g. HR-WK-010) rank 2–4th in every mode → exact doc_code filter first
    code_match: bool = True
    code_pattern: str = r"\b[A-Z]{2,}(?:-[A-Z0-9]{2,})+\b"
    recency_field: str | None = None
    recency_half_life_days: int | None = None
    # 섞는 비율 (의미 쪽 가중치 0~1) — engines that fuse with a fixed RRF (AI Search) ignore it (R24 lock).
    # None = engine default (0.5); left out of the canonical JSON when None (hash-neutral)
    semantic_weight: float | None = Field(default=None, ge=0, le=1)


class Answer(_M):
    citation: Literal["required", "optional"] = "required"
    no_evidence: Literal["say_unknown", "ask_clarify"] = "say_unknown"


class Acl(_M):
    mode: Literal["group_filter", "index_per_class", "genie_volume", "genie_search", "mcp_user",
                  "lakebase_rls"] = "group_filter"
    column: str = "allowed_groups"
    run_as: Literal["user", "app"] = "user"


KnowledgeEngineId = Literal["ai_search", "lakebase"]  # agent_spec.engines catalog — None = the block's default engine
MemoryEngineId = Literal["agent_memory", "lakebase"]


class KnowledgeRef(_M):
    block: str
    engine: KnowledgeEngineId | None = None  # None = block default (hash-neutral: left out of the canonical JSON)
    retrieval: Retrieval | None = None
    answer: Answer = Answer()
    acl: Acl | None = None


# ── memory · harness · policy · evaluation · channels ─────
class Memory(_M):
    session: bool = True
    long_term: Literal["off", "per_user", "per_team"] = "off"
    retention_days: Annotated[int, Field(ge=1, le=730)] = 90
    engine: MemoryEngineId | None = None  # None = agent_memory (hash-neutral)


class HarnessRef(_M):
    profile: str = "readonly@1"
    overrides: dict[str, Any] = {}
    # passthrough = no model in the loop: the single genie_agent tool answers directly (hub trace · feedback ·
    # cost flow kept, +0.8 s vs. calling Genie directly)
    mode: Literal["agent", "passthrough"] = "agent"


class Policy(_M):
    tier: str = "std"
    redact_traces: bool = False
    domestic_only: bool = False


class ScorerRef(_M):
    kind: Literal["builtin", "guidelines", "judge", "code"]
    name: str
    guidelines: str | None = None
    judge_ref: str | None = None
    sample_rate: Annotated[float, Field(ge=0, le=1)] = 0.0


class Evaluation(_M):
    dataset: str | None = Field(default=None, pattern=UC3)
    scorers: list[ScorerRef] = []
    gate: dict[str, float] = {}
    max_regressions: int = 0


Channel = Literal["hub-chat", "api", "a2a", "mcp", "job", "teams", "slack", "genie-one"]


class Schedule(_M):
    cron: str
    timezone: str = "Asia/Seoul"
    input_template: str


# ── top level ───────────────────────────────────────────
class Spec(_M):
    runtime: Runtime = Runtime()
    model: Model
    instructions: Instructions
    skills: list[SkillRef] = []  # = skills.pinned (ui-plan-v2 6.3) — kept as a list for backward compatibility
    skills_auto_discover: AutoDiscover | None = None  # = skills.auto_discover; None = off (hash-neutral)
    tools: list[Tool] = []
    knowledge: list[KnowledgeRef] = []
    memory: Memory = Memory()
    harness: HarnessRef = HarnessRef()
    policy: Policy = Policy()
    evaluation: Evaluation = Evaluation()
    channels: list[Channel] = ["hub-chat"]
    schedule: Schedule | None = None
    workflow: Workflow | None = None  # 멀티 에이전트 흐름 (agent_spec.workflow); None = 단일 에이전트 (hash-neutral)

    @model_validator(mode="before")
    @classmethod
    def _skills_object(cls, data: Any) -> Any:
        """Accept ``skills: {pinned: [...], auto_discover: {...}}`` (ui-plan-v2 6.3) as well as the list form."""
        if isinstance(data, dict) and isinstance(data.get("skills"), dict):
            d = dict(data)
            sk = d.pop("skills")
            d["skills"] = [p if isinstance(p, dict) else {"ref": p} for p in sk.get("pinned") or []]
            if sk.get("auto_discover") is not None:
                d["skills_auto_discover"] = sk["auto_discover"]
            return d
        return data


PASSTHROUGH_KINDS = ("genie_agent", "omnigent_session")


class AgentSpec(_M):
    api_version: Literal["agentstudio/v1"] = "agentstudio/v1"
    kind: Literal["Agent"] = "Agent"
    metadata: Metadata
    spec: Spec

    @model_validator(mode="after")
    def _rules(self) -> AgentSpec:
        s, m = self.spec, self.metadata
        if s.runtime.framework not in ALLOWED[s.runtime.kind]:  # R01
            raise ValueError(
                f"R01 {s.runtime.kind.value} 런타임은 {s.runtime.framework.value} 프레임워크를 쓸 수 없습니다")
        if s.runtime.kind == RuntimeKind.agent_runtime and not s.runtime.deployment_name:  # R02
            raise ValueError("R02 전용 앱은 deployment_name(17자 이하)이 필요합니다")
        if s.runtime.kind == RuntimeKind.shared_harness:  # R03
            # omnigent_session is the one exception (user decision 2026-12-10): the remote session API needs an
            # all-apis token, which a forwarded user token never has → the runtime SP opens the session. The session
            # gets only the bundle (instructions + skill files); R20 keeps data · user tools off that path and the
            # hub user is recorded on the trace and in the audit log.
            # uc_function with auth=user is served through the managed UC functions MCP endpoint with the caller's
            # token (UC EXECUTE governs) — allowed on the shared runtime (2026-12-10, native-first).
            bad = [t.id for t in s.tools if (t.auth == "app" and t.kind != "omnigent_session")
                   or t.kind == "app_mcp"]
            if bad:
                raise ValueError(f"R03 공용 런타임은 사용자 권한 도구만 됩니다 — 전용 앱 필요: {bad}")
        user_tools = any(t.auth == "user" for t in s.tools)
        if user_tools and "job" in s.channels:  # R04 (error part)
            raise ValueError("R04 사용자 권한 도구가 있으면 job 채널을 쓸 수 없습니다")
        if len(s.tools) > 50:  # R07 (error part)
            raise ValueError("R07 도구는 50개를 넘을 수 없습니다")
        if (s.memory.long_term != "off" and s.runtime.kind == RuntimeKind.shared_harness
                and m.data_class not in (DataClass.public, DataClass.internal)):  # R11
            raise ValueError("R11 이 등급의 장기 기억은 전용 앱에서만 됩니다")
        from agent_spec.profiles import check_overrides

        problems = check_overrides(s.harness.profile, s.harness.overrides)  # R15
        if problems:
            raise ValueError(problems[0])
        ad = s.skills_auto_discover
        if ad is not None and ad.enabled and (s.runtime.kind != RuntimeKind.shared_harness or s.harness.mode == "passthrough"):  # R22
            raise ValueError("R22 스킬 자동 찾기는 공용 실행 서버의 일반(도구 사용) 에이전트에서만 켤 수 있습니다")
        if s.workflow is not None:  # R27 — multi-agent flow structure (agent_spec.workflow.check, error level only)
            from agent_spec.workflow import check, errors_of

            errs = errors_of(check(s.workflow))
            if errs:
                raise ValueError(f"R27 흐름 구조 오류: {errs[0].get('message', '')}")
        if s.harness.mode == "passthrough":  # R16
            if len(s.tools) != 1 or s.tools[0].kind not in PASSTHROUGH_KINDS:
                raise ValueError("R16 통과형(passthrough)은 genie_agent 또는 omnigent_session 도구 정확히 1개만 쓸 수 있습니다")
        for t in s.tools:
            if t.kind == "omnigent_session":
                if s.harness.mode != "passthrough":  # R18
                    raise ValueError(f"R18 {t.id}: omnigent_session 도구는 통과형(passthrough)에서만 씁니다")
                if s.knowledge or s.memory.long_term != "off":  # R20 — no data on the runtime-SP session path
                    raise ValueError(f"R20 {t.id}: 코딩 에이전트 세션에는 데이터 연결 · 장기 기억을 붙일 수 없습니다")
                if t.harness != "claude-sdk":  # R19 (1st release: claude-sdk only — Codex unverified, see authoring modes)
                    raise ValueError(f"R19 {t.id}: Omnigent 하네스는 지금 claude-sdk 만 허용합니다")
        for t in s.tools:
            if t.kind == "a2a" and not (t.agent.startswith("hub://") or t.agent.startswith("https://")):  # R17
                raise ValueError(f"R17 하위 에이전트 {t.id} 는 hub://<에이전트 ID> 형식이어야 합니다")
        if s.model.mode == "fixed" and not s.model.endpoint:  # R27
            raise ValueError("R27 직접 선택(fixed) 모드는 model.endpoint(모델 서비스 이름)가 필요합니다")
        if s.model.mode == "auto_tier" and not s.model.tier:  # R27
            raise ValueError("R27 자동 등급(auto_tier) 모드는 model.tier(fast · balanced · power)가 필요합니다")
        if len(set(s.model.fallbacks)) != len(s.model.fallbacks):  # R27
            raise ValueError("R27 대체 모델(model.fallbacks)에 같은 모델이 두 번 있습니다")
        for t in s.tools:  # R06
            if t.risk != "read" and t.approval != "ask":
                if m.external_facing:
                    raise ValueError(f"R06 대외 서비스는 {t.id} 도구에 승인이 필요합니다")
                t.approval = "ask"
        return self

    def warnings(self) -> list[dict[str, str]]:
        """Non-blocking findings — shown as yellow badges in the builder."""
        s = self.spec
        out: list[dict[str, str]] = []
        user_tools = [t.id for t in s.tools if t.auth == "user"]
        risky = [c for c in s.channels if c in ("api", "a2a", "mcp")]
        if user_tools and risky:
            out.append({"rule": "R04", "message": f"사용자 권한 도구 {user_tools} 는 {risky} 채널에서 동작하지 않을 수 있습니다"})
        genie = [t.id for t in s.tools if t.kind == "genie_agent"]
        if genie and any(c in ("job", "a2a") for c in s.channels):
            out.append({"rule": "R05", "message": f"Genie Agent 도구 {genie} 는 서비스 주체 경로에서 쓸 수 없습니다"})
        if len(s.tools) > 30:
            out.append({"rule": "R07", "message": f"도구가 {len(s.tools)}개입니다 (30개 초과 권장 안 함)"})
        from agent_spec.engines import unsupported_settings  # R24 — engine capability vs. chosen settings

        for i, k in enumerate(s.knowledge):
            ignored = unsupported_settings(k.engine or "ai_search", k.retrieval.model_dump() if k.retrieval else None)
            if ignored:
                out.append({"rule": "R24", "message": f"지식 {k.block} — 이 엔진이 지원하지 않아 무시되는 설정: {', '.join(ignored)}",
                            "loc": f"spec.knowledge.{i}.retrieval"})
        if len(s.skills) > PINNED_SKILLS_SOFT_MAX:
            out.append({"rule": "R21", "message": f"고정 스킬이 {len(s.skills)}개입니다 — {PINNED_SKILLS_SOFT_MAX}개 이하를 권장하고, "
                        "나머지는 자동 찾기로 두세요"})
        if s.workflow is not None:  # R27 warnings (W05 · W07 …)
            from agent_spec.workflow import check

            for w in check(s.workflow):
                if w.get("level") == "warn":
                    out.append({"rule": "R27", "message": f"흐름: {w.get('message', '')}"})
        if s.runtime.kind == RuntimeKind.genie_agent and (s.tools or s.skills):
            out.append({"rule": "R14", "message": "genie-agent 런타임에서는 도구 · 스킬이 지시문으로만 합쳐집니다"})
        return out

    def dump(self) -> dict[str, Any]:
        """JSON form; an unset ``skills_auto_discover`` is left out so older specs keep their hash."""
        d = self.model_dump(mode="json")
        if d["spec"].get("skills_auto_discover") is None:
            d["spec"].pop("skills_auto_discover", None)
        if not d["metadata"].get("example_questions"):
            d["metadata"].pop("example_questions", None)
        if d["metadata"].get("code_source") is None:
            d["metadata"].pop("code_source", None)
        if d["spec"].get("workflow") is None:
            d["spec"].pop("workflow", None)
        else:  # designer fields (T190J) at their defaults are left out — same bytes as before they existed
            from agent_spec.workflow import strip_new_defaults

            strip_new_defaults(d["spec"]["workflow"])
        for k in d["spec"].get("knowledge") or []:  # engine fields: unset → left out (older specs keep their hash)
            if k.get("engine") is None:
                k.pop("engine", None)
            if isinstance(k.get("retrieval"), dict) and k["retrieval"].get("semantic_weight") is None:
                k["retrieval"].pop("semantic_weight", None)
        if d["spec"].get("memory", {}).get("engine") is None:
            d["spec"].get("memory", {}).pop("engine", None)
        mdl = d["spec"]["model"]
        for key, default in (("mode", "project_default"), ("endpoint", None), ("fallbacks", []), ("tier", None)):
            if mdl.get(key) == default:
                mdl.pop(key, None)
        return d

    def canonical_json(self) -> str:
        return json.dumps(self.dump(), sort_keys=True, ensure_ascii=False, separators=(",", ":"))

    def spec_hash(self) -> str:
        return hashlib.sha256(self.canonical_json().encode("utf-8")).hexdigest()


class SpecIssue(BaseModel):
    rule: str  # R01 … or "SCHEMA"
    message: str
    loc: str = ""


class ValidationResult(BaseModel):
    ok: bool
    errors: list[SpecIssue] = []
    warnings: list[SpecIssue] = []
    spec_hash: str | None = None
    spec: dict[str, Any] | None = None


def _rule_of(msg: str) -> str:
    for token in msg.replace("Value error, ", "").split():
        if len(token) == 3 and token[0] == "R" and token[1:].isdigit():
            return token
        break
    return "SCHEMA"


def validate_spec(data: dict[str, Any]) -> ValidationResult:
    """Validate raw spec data; never raises — returns structured errors for the UI/API."""
    try:
        spec = AgentSpec.model_validate(data)
    except ValidationError as e:
        errors = []
        for err in e.errors():
            msg = str(err.get("msg", ""))
            errors.append(SpecIssue(rule=_rule_of(msg.replace("Value error, ", "")),
                                    message=msg.replace("Value error, ", ""),
                                    loc=".".join(str(p) for p in err.get("loc", ()))))
        return ValidationResult(ok=False, errors=errors)
    return ValidationResult(
        ok=True,
        warnings=[SpecIssue(**w) for w in spec.warnings()],
        spec_hash=spec.spec_hash(),
        spec=spec.dump(),
    )


def json_schema() -> dict[str, Any]:
    return AgentSpec.model_json_schema()
