"""Offline editing-agent stub.

It never writes to the editing project. ``apply`` returns ``unsupported`` so the
UI can say "剪辑 Agent 尚未接入" instead of pretending a change happened.
"""

from __future__ import annotations

from app.agents.director.revision_contracts import DirectorArtifact, artifact_id
from app.agents.editor.contracts import (
    ApplyReport,
    DryRunResult,
    EditingAgentCapabilities,
    ShotListDiff,
)


class StubEditingAgent:
    def capabilities(self) -> EditingAgentCapabilities:
        return EditingAgentCapabilities.default()

    def dry_run(
        self,
        artifact: DirectorArtifact,
        *,
        editing_revision: int,
    ) -> DryRunResult:
        if artifact.kind == "detail_edit":
            return DryRunResult(
                artifact_id=artifact_id(artifact),
                shot_list_changed=False,
                estimated_changes=[
                    {
                        "kind": "detail_edit",
                        "targets": len(artifact.targets),
                    }
                ],
                warnings=["剪辑 Agent 尚未接入，以下只是指令预览"],
            )
        return DryRunResult(
            artifact_id=artifact_id(artifact),
            shot_list_changed=True,
            shot_list_diff=ShotListDiff(
                added=list(artifact.affected_shot_keys),
            ),
            estimated_changes=[
                {
                    "kind": "storyboard_revision",
                    "affected_shot_keys": artifact.affected_shot_keys,
                }
            ],
            warnings=["剪辑 Agent 尚未接入，以下只是镜头列表预览"],
        )

    def apply(
        self,
        artifact: DirectorArtifact,
        *,
        editing_revision: int,
    ) -> ApplyReport:
        return ApplyReport(
            artifact_id=artifact_id(artifact),
            status="unsupported",
            base_revision=editing_revision,
            new_revision=editing_revision,
            interpreted_as="剪辑 Agent 尚未接入，指令已生成但未执行",
            shot_list_changed=False,
            warnings=["剪辑 Agent 尚未接入，工程文件未修改"],
        )