from __future__ import annotations

from app.editing.assets import AssetMixin
from app.editing.binding import BindingMixin
from app.editing.core import EditingCore, LoadedDocument, MutationResult
from app.editing.drafts import DraftMixin
from app.editing.fonts import FontMixin
from app.editing.plan_apply import PlanApplyMixin
from app.editing.storyboard import StoryboardMixin
from app.editing.subtitles import SubtitleMixin
from app.editing.timeline import TimelineMixin
from app.editing.tracks import TrackMixin
from app.editing.transactions import TransactionMixin
from app.editing.undo import UndoMixin
from app.editing.versions import VersionMixin
from app.editing.workspace import WorkspaceMixin


class EditingService(
    AssetMixin,
    BindingMixin,
    DraftMixin,
    FontMixin,
    StoryboardMixin,
    SubtitleMixin,
    VersionMixin,
    WorkspaceMixin,
    UndoMixin,
    TrackMixin,
    TransactionMixin,
    PlanApplyMixin,
    TimelineMixin,
    EditingCore,
):
    """Facade combining document mechanics and all P1 editing domains."""


__all__ = ["EditingService", "LoadedDocument", "MutationResult"]