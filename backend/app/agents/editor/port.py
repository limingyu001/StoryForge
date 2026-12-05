"""The port the director uses to hand artifacts to the editing agent."""

from __future__ import annotations

from typing import Protocol, runtime_checkable

from app.agents.director.revision_contracts import DirectorArtifact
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