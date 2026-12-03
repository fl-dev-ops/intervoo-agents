"""Mock Interview adapter preserving the existing LiveKit behavior."""

from __future__ import annotations

import logging
from collections.abc import Mapping
from typing import Any

from infrastructure.prompt import build_prompt_context
from services.agent.unified import UnifiedAgent

from .factory import InterviewRuntimeError, RuntimeServices
from .models import InterviewType, ResolvedInterview

logger = logging.getLogger(__name__)

# Longest starter question accepted from room metadata.
STARTER_MAX_CHARS = 300


class MockInterviewRuntime:
    """Route the current prompt, tools, evaluator, and screen behavior unchanged."""

    content_tracing_enabled = True
    accepts_frontend_questions = True
    uses_mock_pipeline = True
    parallel_tool_calls_enabled = True

    def __init__(self, *, resolved: ResolvedInterview | None, profile: Any) -> None:
        if (
            resolved is not None
            and resolved.request.type is not InterviewType.MOCK_INTERVIEW
        ):
            raise InterviewRuntimeError("Mock adapter received a non-Mock interview")
        self.resolved = resolved
        self._profile = profile
        self.starter: str | None = None
        self.ama = False
        self.uses_editor_events = bool(profile.editor_events_enabled)
        if resolved is None or profile.id == "olga":
            self.prompt_url = profile.prompt_url
            self.initial_reply = profile.initial_reply
        else:
            self.prompt_url = resolved.definition.prompt_url
            self.initial_reply = resolved.definition.scripts["initial_reply"]

    async def prepare(self) -> None:
        return None

    def build_prompt_context(
        self, metadata: Mapping[str, object]
    ) -> dict[str, str]:
        starter = metadata.get("starter")
        if isinstance(starter, str) and starter.strip():
            self.starter = " ".join(starter.split())[:STARTER_MAX_CHARS]
        # "Ask me anything" and "Role play review" on the welcome page each ask for their own opening.
        self.ama = metadata.get("opener") == "ama"
        self.review = metadata.get("opener") == "review"
        return build_prompt_context(metadata)

    def build_tools(self, services: RuntimeServices) -> list[Any]:
        from app.tools import build_interview_tools, build_screen_tools

        tools: list[Any] = []
        if self._profile.editor_events_enabled:
            tools.extend(
                build_interview_tools(
                    ctx=services.ctx,
                    question_store=services.question_store,
                    participant_identity=services.participant_identity,
                    evidence_tracker=services.evidence_tracker,
                    evaluator_prompt=services.evaluator_prompt,
                    prompt_context=services.prompt_context,
                    userdata=services.userdata,
                    on_question_started=services.on_question_started,
                    on_plan_loaded=services.on_plan_loaded,
                )
            )
        if (
            services.screen_feedback is not None
            and services.screen_inspection_enabled
        ):
            tools.extend(build_screen_tools(services.screen_feedback))
        notes = getattr(self._profile, "notes", None)
        if notes:
            from tools.notes import build_notes_tools

            try:
                tools.extend(build_notes_tools(notes))
            except FileNotFoundError:
                # The twin still works without the notes if their file wasn't deployed.
                logger.warning("notes_missing name=%s", notes)
        return tools

    def build_agent(
        self,
        *,
        instructions: str,
        tools: list[Any],
        prompt_context: Mapping[str, str],
        participant_identity: str,
        room_name: str,
    ) -> UnifiedAgent:
        del prompt_context
        return UnifiedAgent(
            instructions=instructions,
            tools=tools,
            initial_reply=(
                self._profile.review_reply
                if self.review and getattr(self._profile, "review_reply", None)
                else self._profile.ama_reply
                if self.ama and getattr(self._profile, "ama_reply", None)
                else self.initial_reply
            ),
            starter=self.starter,
            starter_reply=getattr(self._profile, "starter_reply", None),
            formulas_to_chat=bool(getattr(self._profile, "formulas_to_chat", False)),
            turn_exceeded_instruction=(
                "The speaker has been talking for a while. Briefly acknowledge "
                "them and ask one focused question about their client's objection. "
                "Stay in your sales-coaching role."
                if self._profile.id in {"olga", "jameel"}
                else None
            ),
            participant_identity=participant_identity,
            room_name=room_name,
        )

    def on_conversation_item(self, item: object) -> None:
        del item

    def report(self) -> dict[str, object] | None:
        return None
