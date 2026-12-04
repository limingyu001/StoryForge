"""Director agent: index -> detailed, shot-level editing script.

Public surface (everything else is internal):

* ``DirectorInput`` / ``DirectorPlan`` - the IN/OUT wire contracts
* ``DirectorOrchestrator`` / ``run_director_job`` / ``RunResult`` - execution
* ``validate_plan`` / ``build_fallback_plan`` - deterministic helpers
* ``DirectorState`` / ``DirectorEvent`` - state machine vocabulary
"""

from app.agents.director.contracts import (
    INPUT_SCHEMA_VERSION,
    PLAN_SCHEMA_VERSION,
    DirectorInput,
    DirectorPlan,
)
from app.agents.director.errors import DirectorJobError, ValidationReport
from app.agents.director.fallback import build_fallback_plan
from app.agents.director.orchestrator import (
    DirectorOrchestrator,
    RunResult,
    compute_input_hash,
    run_director_job,
)
from app.agents.director.states import DirectorEvent, DirectorState
from app.agents.director.validator import validate_plan

__all__ = [
    "INPUT_SCHEMA_VERSION",
    "PLAN_SCHEMA_VERSION",
    "DirectorInput",
    "DirectorPlan",
    "DirectorJobError",
    "ValidationReport",
    "build_fallback_plan",
    "DirectorOrchestrator",
    "RunResult",
    "compute_input_hash",
    "run_director_job",
    "DirectorState",
    "DirectorEvent",
    "validate_plan",
]
