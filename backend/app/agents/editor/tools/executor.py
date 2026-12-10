"""In-process tool executor for the editing agent."""

from __future__ import annotations

from typing import Any

from pydantic import ValidationError

from app.agents.editor.tools import default_registry
from app.agents.editor.tools.common import (
    ToolContext,
    ToolRegistry,
    ToolResponse,
    error_from_exception,
    error_response,
    ok_response,
)


class ToolExecutor:
    def __init__(
        self,
        *,
        db,
        project,
        editing_service,
        render_service=None,
        session_id: str | None = None,
        retrieval_service=None,
        asset_catalog=None,
        asset_importer=None,
        registry: ToolRegistry | None = None,
    ) -> None:
        self.db = db
        self.project = project
        self.editing_service = editing_service
        self.render_service = render_service
        self.session_id = session_id
        self.retrieval_service = retrieval_service
        self.asset_catalog = asset_catalog
        self.asset_importer = asset_importer
        self.registry = registry or default_registry

    def schemas(self) -> list[dict[str, Any]]:
        return self.registry.llm_schemas()

    def execute(self, name: str, args: dict[str, Any] | None = None) -> dict[str, Any]:
        spec = self.registry.get(name)
        if spec is None:
            return _dump(
                error_response(
                    name,
                    code="TOOL_NOT_FOUND",
                    message=f"未知工具：{name}",
                )
            )

        try:
            payload = spec.input_model.model_validate(args or {})
        except ValidationError as exc:
            issues = []
            for error in exc.errors():
                location = ".".join(str(part) for part in error.get("loc", ()))
                message = str(error.get("msg", "参数错误"))
                issues.append(f"{location}: {message}" if location else message)
            return _dump(
                error_response(
                    name,
                    code="INVALID_ARGUMENTS",
                    message="工具参数校验失败",
                    issues=issues,
                )
            )

        context = ToolContext(
            db=self.db,
            project=self.project,
            editing_service=self.editing_service,
            render_service=self.render_service,
            session_id=self.session_id,
            retrieval_service=self.retrieval_service,
            asset_catalog=self.asset_catalog,
            asset_importer=self.asset_importer,
        )
        try:
            if spec.read_only:
                result = spec.handler(context, payload)
            else:
                with self.editing_service.write_as("agent"):
                    result = spec.handler(context, payload)
        except Exception as exc:  # noqa: BLE001 - tool boundary
            return _dump(error_from_exception(name, exc))
        return _dump(ok_response(name, result))


def _dump(response: ToolResponse) -> dict[str, Any]:
    return response.model_dump(mode="json", exclude_none=True)