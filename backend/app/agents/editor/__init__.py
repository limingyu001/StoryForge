"""Editing agent boundary.

The editing agent consumes structured artifacts from the director. It is not
implemented yet; this package defines the contract the director codes against
so the conversation layer can be built and tested with a stub.
"""

from app.agents.editor.contracts import (
    ApplyReport,
    ApplyRequest,
    AppliedOperation,
    Deviation,
    DryRunResult,
    EditingAgentCapabilities,
    ShotListDiff,
)

# ``port`` and ``stub`` deliberately are not imported here: ``port`` imports
# director revision contracts, and importing it from this package initializer
# would create a cycle while the directory package is first loaded.
__all__ = [
    "ApplyReport",
    "ApplyRequest",
    "AppliedOperation",
    "Deviation",
    "DryRunResult",
    "EditingAgentCapabilities",
    "ShotListDiff",
]