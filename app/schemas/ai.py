"""Pydantic validation schemas for Agent Trio Phase 3 AI outputs."""

from __future__ import annotations

import math
from decimal import Decimal, ROUND_HALF_UP
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


def _strip_required_text(value: object, field_label: str) -> str:
    if not isinstance(value, str):
        raise ValueError(f"{field_label} must be a string.")
    cleaned = value.strip()
    if not cleaned:
        raise ValueError(f"{field_label} cannot be empty.")
    return cleaned


def _clean_string_list(values: object, field_label: str) -> list[str]:
    if not isinstance(values, list):
        raise ValueError(f"{field_label} must be a list of strings.")
    cleaned_items: list[str] = []
    for item in values:
        if not isinstance(item, str):
            raise ValueError(f"All entries in {field_label} must be strings.")
        stripped = item.strip()
        if stripped:
            cleaned_items.append(stripped)
    return cleaned_items


class MastermindCategory(BaseModel):
    """Task category and planning emphasis defined by Mastermind."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=2, max_length=120)
    priority: Literal["critical", "high", "medium", "low"]
    description: str = Field(min_length=5, max_length=500)
    target_budget_share_percent: float = Field(ge=0.0, le=100.0)

    @field_validator("name", "description", mode="before")
    @classmethod
    def _clean_texts(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value


class MastermindDependency(BaseModel):
    """Dependency relationship identified by Mastermind."""

    model_config = ConfigDict(extra="forbid")

    task: str = Field(min_length=2, max_length=200)
    depends_on: str = Field(min_length=2, max_length=200)
    reason: str = Field(min_length=5, max_length=400)

    @field_validator("task", "depends_on", "reason", mode="before")
    @classmethod
    def _clean_texts(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value


class MastermindOutput(BaseModel):
    """Structured strategy output produced by Agent Trio 1 (Mastermind)."""

    model_config = ConfigDict(extra="forbid")

    event_analysis: str = Field(min_length=20, max_length=3000)
    planning_strategy: str = Field(min_length=20, max_length=3000)
    task_categories: list[MastermindCategory] = Field(min_length=1, max_length=25)
    dependencies: list[MastermindDependency] = Field(default_factory=list, max_length=50)
    assumptions: list[str] = Field(min_length=1, max_length=30)
    instructions_for_workhorse: list[str] = Field(min_length=1, max_length=30)

    @field_validator("event_analysis", "planning_strategy", mode="before")
    @classmethod
    def _clean_prose(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value

    @field_validator("assumptions", "instructions_for_workhorse", mode="before")
    @classmethod
    def _validate_lists(cls, value: object, info) -> list[str]:
        cleaned = _clean_string_list(value, info.field_name)
        if not cleaned:
            raise ValueError(f"{info.field_name} must contain at least one non-empty item.")
        return cleaned


class WorkhorseScheduleItem(BaseModel):
    """Individual schedule block drafted by Workhorse."""

    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=2, max_length=160)
    category: str = Field(min_length=2, max_length=100)
    start_offset_minutes: int = Field(ge=0, le=525600)
    duration_minutes: int = Field(ge=5, le=10080)
    assigned_role: str = Field(min_length=2, max_length=100)
    notes: str = Field(default="", max_length=500)

    @field_validator("title", "category", "assigned_role", "notes", mode="before")
    @classmethod
    def _clean_texts(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value


class WorkhorseBudgetItem(BaseModel):
    """Budget allocation estimate drafted by Workhorse (never a verified quote)."""

    model_config = ConfigDict(extra="forbid")

    category: str = Field(min_length=2, max_length=120)
    estimated_amount: float = Field(ge=0.0, le=100000000.0)
    price_source: Literal["ai_estimate"]
    rationale: str = Field(min_length=5, max_length=500)

    @field_validator("category", "rationale", mode="before")
    @classmethod
    def _clean_texts(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value

    @field_validator("estimated_amount")
    @classmethod
    def _validate_finite_amount(cls, value: float) -> float:
        if not math.isfinite(value):
            raise ValueError("estimated_amount must be a finite number.")
        return float(Decimal(str(value)).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP))


class WorkhorseChecklistTask(BaseModel):
    """Actionable preparation task drafted by Workhorse."""

    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=2, max_length=200)
    category: str = Field(min_length=2, max_length=100)
    priority: Literal["critical", "high", "medium", "low"]
    due_days_before_event: int = Field(ge=0, le=3650)
    assigned_role: str = Field(min_length=2, max_length=100)
    dependencies: list[str] = Field(default_factory=list, max_length=20)

    @field_validator("title", "category", "assigned_role", mode="before")
    @classmethod
    def _clean_texts(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value

    @field_validator("dependencies", mode="before")
    @classmethod
    def _clean_deps(cls, value: object) -> list[str]:
        if value is None:
            return []
        return _clean_string_list(value, "dependencies")


class WorkhorseResourceRequirement(BaseModel):
    """Physical, staffing, or vendor resource requirement identified by Workhorse."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=2, max_length=160)
    category: str = Field(min_length=2, max_length=100)
    quantity: int = Field(ge=1, le=1000000)
    unit: str = Field(min_length=1, max_length=60)
    notes: str = Field(default="", max_length=400)

    @field_validator("name", "category", "unit", "notes", mode="before")
    @classmethod
    def _clean_texts(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value


class WorkhorseOutput(BaseModel):
    """Structured execution plan produced by Agent Trio 2 (Workhorse)."""

    model_config = ConfigDict(extra="forbid")

    plan_summary: str = Field(min_length=20, max_length=3000)
    currency: str = Field(min_length=3, max_length=3)
    schedule_items: list[WorkhorseScheduleItem] = Field(min_length=1, max_length=100)
    budget_allocations: list[WorkhorseBudgetItem] = Field(min_length=1, max_length=50)
    checklist_tasks: list[WorkhorseChecklistTask] = Field(min_length=1, max_length=100)
    resource_requirements: list[WorkhorseResourceRequirement] = Field(min_length=1, max_length=60)
    planning_assumptions: list[str] = Field(min_length=1, max_length=30)

    @field_validator("plan_summary", mode="before")
    @classmethod
    def _clean_summary(cls, value: object) -> str:
        return _strip_required_text(value, "plan_summary")

    @field_validator("currency", mode="before")
    @classmethod
    def _normalize_currency(cls, value: object) -> str:
        text = _strip_required_text(value, "currency").upper()
        if len(text) != 3 or not text.isalpha():
            raise ValueError("currency must be a 3-letter ISO currency code.")
        return text

    @field_validator("planning_assumptions", mode="before")
    @classmethod
    def _validate_assumptions(cls, value: object) -> list[str]:
        cleaned = _clean_string_list(value, "planning_assumptions")
        if not cleaned:
            raise ValueError("planning_assumptions must contain at least one item.")
        return cleaned

    def compute_total_estimated_cost(self) -> Decimal:
        """Sum AI-estimated budget allocations deterministically using Decimal."""
        total = sum(
            (Decimal(str(item.estimated_amount)) for item in self.budget_allocations),
            Decimal("0.00"),
        )
        return total.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


class DevilsAdvocateIssue(BaseModel):
    """Specific flaw, inconsistency, or risk flagged by Devil's Advocate."""

    model_config = ConfigDict(extra="forbid")

    code: str = Field(min_length=2, max_length=60)
    category: Literal[
        "budget",
        "schedule",
        "capacity",
        "resources",
        "dependencies",
        "compliance",
        "contingency",
        "other",
    ]
    severity: Literal["critical", "high", "medium", "low"]
    title: str = Field(min_length=3, max_length=180)
    explanation: str = Field(min_length=10, max_length=1000)
    recommended_correction: str = Field(min_length=5, max_length=800)
    requires_correction: bool = Field(default=False)

    @field_validator("code", "title", "explanation", "recommended_correction", mode="before")
    @classmethod
    def _clean_texts(cls, value: object) -> object:
        return value.strip() if isinstance(value, str) else value


class DevilsAdvocateOutput(BaseModel):
    """Structured critical review produced by Agent Trio 3 (Devil's Advocate).

    Devil's Advocate must never declare a plan mathematically valid or verified
    because deterministic validation belongs to backend verification in Phase 4.
    """

    model_config = ConfigDict(extra="forbid")

    review_status: Literal["needs_revision", "ready_for_backend_validation"]
    backend_validation_required: Literal[True]
    overall_assessment: str = Field(min_length=20, max_length=3000)
    identified_issues: list[DevilsAdvocateIssue] = Field(default_factory=list, max_length=50)
    recommended_corrections: list[str] = Field(default_factory=list, max_length=50)
    non_blocking_suggestions: list[str] = Field(default_factory=list, max_length=30)
    unresolved_assumptions: list[str] = Field(default_factory=list, max_length=30)

    @field_validator("overall_assessment", mode="before")
    @classmethod
    def _clean_assessment(cls, value: object) -> str:
        return _strip_required_text(value, "overall_assessment")

    @field_validator(
        "recommended_corrections",
        "non_blocking_suggestions",
        "unresolved_assumptions",
        mode="before",
    )
    @classmethod
    def _clean_optional_lists(cls, value: object, info) -> list[str]:
        if value is None:
            return []
        return _clean_string_list(value, info.field_name)


__all__ = [
    "DevilsAdvocateIssue",
    "DevilsAdvocateOutput",
    "MastermindCategory",
    "MastermindDependency",
    "MastermindOutput",
    "WorkhorseBudgetItem",
    "WorkhorseChecklistTask",
    "WorkhorseOutput",
    "WorkhorseResourceRequirement",
    "WorkhorseScheduleItem",
]
