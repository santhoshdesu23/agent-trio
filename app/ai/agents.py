"""Specialized Agent Trio agent classes using dedicated Groq API key slots."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from app.ai.client import AIInvocationResult, GroqClient
from app.ai.prompts import (
    DEVILS_ADVOCATE_PROMPT_VERSION,
    DEVILS_ADVOCATE_SYSTEM_PROMPT,
    MASTERMIND_PROMPT_VERSION,
    MASTERMIND_SYSTEM_PROMPT,
    WORKHORSE_PROMPT_VERSION,
    WORKHORSE_SYSTEM_PROMPT,
    build_devils_advocate_payload,
    build_mastermind_payload,
    build_workhorse_payload,
)
from app.models.event import Event
from app.schemas.ai import DevilsAdvocateOutput, MastermindOutput, WorkhorseOutput


@dataclass(frozen=True)
class AgentDefinition:
    """Metadata describing an Agent Trio specialist."""

    role: str
    display_name: str
    execution_order: int
    api_key_slot: str
    prompt_version: str


MASTERMIND_AGENT = AgentDefinition(
    role="mastermind",
    display_name="Agent Trio 1 — Mastermind",
    execution_order=1,
    api_key_slot="GROQ_API_KEY_1",
    prompt_version=MASTERMIND_PROMPT_VERSION,
)

WORKHORSE_AGENT = AgentDefinition(
    role="workhorse",
    display_name="Agent Trio 2 — Workhorse",
    execution_order=2,
    api_key_slot="GROQ_API_KEY_2",
    prompt_version=WORKHORSE_PROMPT_VERSION,
)

DEVILS_ADVOCATE_AGENT = AgentDefinition(
    role="devils_advocate",
    display_name="Agent Trio 3 — Devil's Advocate",
    execution_order=3,
    api_key_slot="GROQ_API_KEY_3",
    prompt_version=DEVILS_ADVOCATE_PROMPT_VERSION,
)


class BaseAgent:
    """Shared base wrapper around GroqClient for a single Agent Trio role."""

    definition: AgentDefinition

    def __init__(
        self,
        client: GroqClient,
        api_key: str,
        *,
        max_completion_tokens: int | None = None,
    ) -> None:
        self.client = client
        self.api_key = api_key
        self.max_completion_tokens = max_completion_tokens


class MastermindAgent(BaseAgent):
    """Agent Trio 1: Analyzes event constraints and creates the planning strategy."""

    definition = MASTERMIND_AGENT

    def build_input(self, event: Event) -> dict[str, Any]:
        return build_mastermind_payload(event)

    def run(self, event: Event) -> tuple[dict[str, Any], AIInvocationResult[MastermindOutput]]:
        payload = self.build_input(event)
        result = self.client.generate_structured(
            api_key=self.api_key,
            api_key_slot=self.definition.api_key_slot,
            schema_name="mastermind_output",
            response_schema=MastermindOutput,
            system_prompt=MASTERMIND_SYSTEM_PROMPT,
            user_payload=payload,
            temperature=0.2,
            max_completion_tokens=self.max_completion_tokens,
        )
        return payload, result


class WorkhorseAgent(BaseAgent):
    """Agent Trio 2: Produces schedule, estimated budget, checklist, and resources."""

    definition = WORKHORSE_AGENT

    def build_input(
        self,
        event: Event,
        mastermind_output: MastermindOutput,
        *,
        correction_context: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        return build_workhorse_payload(
            event,
            mastermind_output,
            correction_context=correction_context,
        )

    def run(
        self,
        event: Event,
        mastermind_output: MastermindOutput,
        *,
        correction_context: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any], AIInvocationResult[WorkhorseOutput]]:
        payload = self.build_input(
            event,
            mastermind_output,
            correction_context=correction_context,
        )
        result = self.client.generate_structured(
            api_key=self.api_key,
            api_key_slot=self.definition.api_key_slot,
            schema_name="workhorse_output",
            response_schema=WorkhorseOutput,
            system_prompt=WORKHORSE_SYSTEM_PROMPT,
            user_payload=payload,
            temperature=0.2,
            max_completion_tokens=self.max_completion_tokens,
        )
        return payload, result


class DevilsAdvocateAgent(BaseAgent):
    """Agent Trio 3: Audits strategy and plan for flaws, risks, and assumptions."""

    definition = DEVILS_ADVOCATE_AGENT

    def build_input(
        self,
        event: Event,
        mastermind_output: MastermindOutput,
        workhorse_output: WorkhorseOutput,
        *,
        correction_attempt: int = 0,
        previous_issues: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        return build_devils_advocate_payload(
            event,
            mastermind_output,
            workhorse_output,
            correction_attempt=correction_attempt,
            previous_issues=previous_issues,
        )

    def run(
        self,
        event: Event,
        mastermind_output: MastermindOutput,
        workhorse_output: WorkhorseOutput,
        *,
        correction_attempt: int = 0,
        previous_issues: list[dict[str, Any]] | None = None,
    ) -> tuple[dict[str, Any], AIInvocationResult[DevilsAdvocateOutput]]:
        payload = self.build_input(
            event,
            mastermind_output,
            workhorse_output,
            correction_attempt=correction_attempt,
            previous_issues=previous_issues,
        )
        result = self.client.generate_structured(
            api_key=self.api_key,
            api_key_slot=self.definition.api_key_slot,
            schema_name="devils_advocate_output",
            response_schema=DevilsAdvocateOutput,
            system_prompt=DEVILS_ADVOCATE_SYSTEM_PROMPT,
            user_payload=payload,
            temperature=0.15,
            max_completion_tokens=self.max_completion_tokens,
        )
        return payload, result
