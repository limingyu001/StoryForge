"""Brief-first editing agent (agentic editor).

The director emits a :class:`StorylineBrief`; the editing agent iteratively
retrieves material and produces an :class:`EditProposal`. This package is kept
separate from the legacy plan/orchestration path so both can coexist until the
brief mode has been evaluated.

Importing the package has no side effects.
"""

from __future__ import annotations

__all__: list[str] = []