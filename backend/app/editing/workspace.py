from __future__ import annotations

from typing import Any


class WorkspaceMixin:
    def get_workspace(self, project_id: str, client_id: str) -> dict[str, Any]:
        return self.workspaces.get(project_id, client_id)

    def save_workspace(
        self, project_id: str, client_id: str, state: dict[str, Any]
    ) -> dict[str, Any]:
        return self.workspaces.save(project_id, client_id, state)