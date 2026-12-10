"""Tool registry for the editing agent.

Importing this package registers the v1 tool set. Tool modules must not import
``executor`` at module import time; the executor imports the registry from here.
"""

from __future__ import annotations

from app.agents.editor.tools.common import ToolRegistry

default_registry = ToolRegistry()

from app.agents.editor.tools import context as _context  # noqa: E402
from app.agents.editor.tools import edit as _edit  # noqa: E402
from app.agents.editor.tools import plan as _plan  # noqa: E402
from app.agents.editor.tools import retrieval as _retrieval  # noqa: E402
from app.agents.editor.tools import verify as _verify  # noqa: E402

_context.register(default_registry)
_plan.register(default_registry)
_verify.register(default_registry)
_edit.register(default_registry)
_retrieval.register(default_registry)

__all__ = ["default_registry"]