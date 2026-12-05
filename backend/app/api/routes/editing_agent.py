"""Editing-agent capability/preview/apply endpoints.

The real editing agent will replace the stub behind ``get_editing_agent``; the
director conversation service uses the same port in-process.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends

from app.agents.director.revision_contracts import parse_artifact
from app.agents.editor.contracts import (
    ApplyReport,
    DryRunResult,
    EditingAgentCapabilities,
)
from app.agents.editor.port import EditingAgentPort
from app.api.deps import get_editing_agent
from app.schemas.director_conversation import (
    EditingAgentApplyRequest,
    EditingAgentDryRunRequest,
)

router = APIRouter(
    prefix="/projects/{project_id}/editing/agent",
    tags=["editing-agent"],
)


@router.get("/capabilities", response_model=EditingAgentCapabilities)
def capabilities(
    project_id: str,
    agent: EditingAgentPort = Depends(get_editing_agent),
) -> EditingAgentCapabilities:
    return agent.capabilities()


@router.post("/artifacts/dry-run", response_model=DryRunResult)
def dry_run(
    project_id: str,
    payload: EditingAgentDryRunRequest,
    agent: EditingAgentPort = Depends(get_editing_agent),
) -> DryRunResult:
    artifact = parse_artifact(payload.artifact)
    return agent.dry_run(
        artifact, editing_revision=payload.editing_revision
    )


@router.post("/artifacts/apply", response_model=ApplyReport)
def apply_artifact(
    project_id: str,
    payload: EditingAgentApplyRequest,
    agent: EditingAgentPort = Depends(get_editing_agent),
) -> ApplyReport:
    artifact = parse_artifact(payload.artifact)
    return agent.apply(artifact, editing_revision=payload.editing_revision)