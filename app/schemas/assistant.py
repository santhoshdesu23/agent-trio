"""Pydantic validation schemas for Increment 4 Event-Aware AI Assistant."""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class AssistantMessageInput(BaseModel):
    """Validated user message sent to the event-aware AI assistant."""

    model_config = ConfigDict(str_strip_whitespace=True)

    message: str = Field(min_length=2, max_length=1000)

    @field_validator("message", mode="after")
    @classmethod
    def _clean_message(cls, value: str) -> str:
        cleaned = " ".join(value.split())
        if len(cleaned) < 2:
            raise ValueError("Please enter a question or request (at least 2 characters).")
        return cleaned


class AssistantProposedActionSchema(BaseModel):
    """Structured action proposal that requires explicit user confirmation before applying."""

    model_config = ConfigDict(extra="forbid")

    target_type: Literal["budget_item", "checklist_status", "schedule_item"]
    item_index: int = Field(ge=0, le=200)
    summary: str = Field(min_length=5, max_length=300)
    old_value: str = Field(min_length=1, max_length=200)
    proposed_value: str = Field(min_length=1, max_length=200)
    consequences: str = Field(min_length=5, max_length=500)
    budget_estimated_amount: float | None = Field(default=None, ge=0.0, le=100000000.0)
    checklist_status: Literal["todo", "done", "blocked"] | None = None
    schedule_start_offset_minutes: int | None = Field(default=None, ge=0, le=525600)
    schedule_duration_minutes: int | None = Field(default=None, ge=5, le=10080)


class AssistantStructuredOutput(BaseModel):
    """Strict structured JSON response from the event-aware AI assistant."""

    model_config = ConfigDict(extra="forbid")

    response_type: Literal["informational", "recommendation", "action_proposal"]
    answer: str = Field(min_length=5, max_length=3000)
    reasoning: str = Field(default="", max_length=1000)
    data_references: list[str] = Field(default_factory=list, max_length=15)
    assumptions: list[str] = Field(default_factory=list, max_length=10)
    unavailable_data_notes: list[str] = Field(default_factory=list, max_length=10)
    proposed_action: AssistantProposedActionSchema | None = None
