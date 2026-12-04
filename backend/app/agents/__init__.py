"""Agent packages for the StoryForge editing pipeline.

Each agent owns one contract boundary only:

* material understanding -> index
* director (this package's ``director``) -> director_plan.json
* editor -> rendered media

Agents never reach into each other's storage paths or private data structures.
"""

from app.agents import director  # noqa: F401

__all__ = ["director"]
