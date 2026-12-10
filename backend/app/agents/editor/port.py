"""The port the director uses to hand artifacts to the editing agent."""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from app.agents.director.revision_contracts import DirectorArtifact
from app.agents.editor.brief.contracts import EditProposal, StorylineBrief
from app.agents.editor.contracts import (
    ApplyReport,
    DryRunResult,
    EditingAgentCapabilities,
)


@runtime_checkable
class EditingAgentPort(Protocol):
    def capabilities(self) -> EditingAgentCapabilities: ...

    def dry_run(
        self,
        artifact: DirectorArtifact,
        *,
        editing_revision: int,
    ) -> DryRunResult: ...

    def apply(
        self,
        artifact: DirectorArtifact,
        *,
        editing_revision: int,
    ) -> ApplyReport: ...

    # Brief mode (Phase 5). Implementations may return an ``ok=False``
    # response with an explicit error instead of raising.
    def propose_brief(
        self, brief: StorylineBrief, *, progress=None
    ) -> dict: ...

    def apply_brief(
        self,
        proposal: EditProposal,
        *,
        brief: StorylineBrief | None = None,
    ) -> dict: ...