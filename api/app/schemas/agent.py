from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field, computed_field


class AgentSummary(BaseModel):
    agent_id: str
    total_calls: int
    successful: int
    failed: int
    total_cost: float
    avg_cost: float
    success_rate: float
    last_seen: datetime | None = None


class RecentRun(BaseModel):
    trace_id: str
    status: str
    cost_usd: float
    duration_ms: float | None
    error_message: str | None
    timestamp: datetime
    model: str | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    step_count: int | None = None
    tool_calls: int | None = None
    loop_count: int | None = None
    cache_read_tokens: int | None = None
    cache_write_tokens: int | None = None
    llm_calls: int | None = None
    environment: str | None = None
    version: str | None = None
    steps: list[Any] | None = None

    @computed_field  # type: ignore[prop-decorator]  # mypy cannot type @property under @computed_field
    @property
    def price_status(self) -> str:
        from app.core.pricing import price_status

        return price_status(self.model)

    @computed_field  # type: ignore[prop-decorator]  # mypy cannot type @property under @computed_field
    @property
    def price_basis(self) -> str | None:
        from app.core.pricing import price_basis

        return price_basis(self.model)


class CostByDay(BaseModel):
    date: str
    cost: float
    calls: int


class ErrorSummary(BaseModel):
    error_message: str
    count: int


class CostByModel(BaseModel):
    model: str
    cost_usd: float
    calls: int
    input_tokens: int
    output_tokens: int


class LatencyPercentiles(BaseModel):
    p50: float | None = None
    p95: float | None = None
    p99: float | None = None
    avg: float | None = None


class AgentDetail(BaseModel):
    agent_id: str
    total_calls: int
    successful: int
    failed: int
    total_cost: float
    avg_cost: float
    success_rate: float
    last_seen: datetime | None = None
    latency: LatencyPercentiles = LatencyPercentiles()
    avg_duration_ms: float | None = None
    cost_by_day: list[CostByDay] = []
    cost_by_model: list[CostByModel] = []
    mttr_ms: float | None = None
    loop_count: int = 0
    total_input_tokens: int = 0
    total_output_tokens: int = 0
    total_cache_read_tokens: int = 0
    total_cache_write_tokens: int = 0
    total_llm_calls: int = 0
    total_tool_calls: int = 0
    total_tool_errors: int = 0
    total_subagents_spawned: int = 0
    total_compactions: int = 0
    total_resets: int = 0
    top_tools: list[str] = []
    recent_runs: list[RecentRun] = []
    top_errors: list[ErrorSummary] = []


class RecommendationAction(BaseModel):
    label: str
    # an in-app path, or an https docs link
    to: str = ""
    # True when the button changes something itself: POST /v1/recommendations/{id}/apply.
    apply: bool = False


class Recommendation(BaseModel):
    id: str | None = None
    type: str
    # Reliability | Cost | Speed | Safety | Setup
    area: str = ""
    subject: str = ""
    # high | medium | low
    priority: str = "medium"
    # open | in_progress | snoozed | dismissed | done
    status: str = "open"
    title: str
    # The key fact, one sentence. This is what a card shows under the title.
    summary: str = ""
    why: str = ""
    # The measured facts the advice rests on, one short line each. Never estimates.
    evidence: list[str] = []
    steps: list[str] = []
    fix: str = ""
    clears_when: str = ""
    action: RecommendationAction | None = None
    estimated_savings_usd: float = 0.0
    agent_id: str | None = None
    created_at: datetime | None = None
    first_seen_at: datetime | None = None
    resolved_at: datetime | None = None
    snoozed_until: datetime | None = None
    fixed_note: str | None = None


class AlertRule(BaseModel):
    id: str | None = None
    agent_id: str | None = None
    name: str
    # error_rate | cost_usd | duration_ms | loop_count
    metric: str
    # gt | lt | gte | lte
    operator: str
    threshold: float
    window_minutes: int = 60
    notify_email: bool = True
    enabled: bool = True


class AlertRuleCreate(BaseModel):
    agent_id: str | None = None
    name: str = Field(max_length=100)
    metric: str
    operator: str
    threshold: float
    window_minutes: int = Field(default=60, ge=5, le=10080)
    # Accepted for older clients and ignored: a firing rule notifies every enabled notification
    # channel of the organization, and no email is ever sent.
    notify_email: bool = False


class AlertRulePatch(BaseModel):
    name: str | None = Field(default=None, max_length=100)
    threshold: float | None = None
    window_minutes: int | None = Field(default=None, ge=5, le=10080)
    notify_email: bool | None = None
    enabled: bool | None = None
