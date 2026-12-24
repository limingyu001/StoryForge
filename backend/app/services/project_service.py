import logging

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.core.exceptions import ProjectNotFoundError
from app.models.analysis import AnalysisChunk, AnalysisDocument, AnalysisRun
from app.models.media_file import MediaFile
from app.models.project import Project, ProjectStatus, generate_project_id
from app.schemas.project import ProjectAnalysisBrief, ProjectCreate, ProjectRead
from app.storage.local import LocalStorageService
from app.services.vector_cache import invalidate_project

logger = logging.getLogger(__name__)


class ProjectService:
    def __init__(
        self, storage: LocalStorageService, analysis_service=None
    ) -> None:
        self.storage = storage
        # Optional so storage-only callers (tests, tools) still work; the API
        # wires the shared AnalysisService in to preserve reusable results.
        self.analysis_service = analysis_service

    def list_projects(self, db: Session) -> list[Project]:
        statement = select(Project).order_by(Project.updated_at.desc(), Project.created_at.desc())
        return list(db.scalars(statement).all())

    def get_project(self, db: Session, project_id: str) -> Project:
        project = db.get(Project, project_id)
        if project is None:
            raise ProjectNotFoundError(project_id)
        return project

    def list_project_views(self, db: Session) -> list[ProjectRead]:
        """List projects with the lightweight analysis brief used by the story wall."""
        return self._project_views(db, self.list_projects(db))

    def get_project_view(self, db: Session, project_id: str) -> ProjectRead:
        return self._project_views(db, [self.get_project(db, project_id)])[0]

    def _project_views(
        self, db: Session, projects: list[Project]
    ) -> list[ProjectRead]:
        briefs = self._analysis_briefs(db, [project.id for project in projects])
        return [
            ProjectRead.model_validate(project).model_copy(
                update={"analysis": briefs.get(project.id)}
            )
            for project in projects
        ]

    def _analysis_briefs(
        self, db: Session, project_ids: list[str]
    ) -> dict[str, ProjectAnalysisBrief]:
        """Collect one active analysis brief per project in two bounded queries.

        ``Project.media_files`` is already selected with the project list.  A
        project can have one active run per video, so we count those runs but
        only load the overall document of the newest one.  This keeps the
        home-page request small even when a project contains dozens of clips.
        """
        if not project_ids:
            return {}

        runs = list(
            db.scalars(
                select(AnalysisRun)
                .where(
                    AnalysisRun.project_id.in_(project_ids),
                    AnalysisRun.is_active.is_(True),
                )
                .order_by(
                    AnalysisRun.project_id.asc(),
                    AnalysisRun.updated_at.desc(),
                    AnalysisRun.created_at.desc(),
                    AnalysisRun.id.desc(),
                )
            ).all()
        )
        if not runs:
            return {}

        run_counts: dict[str, int] = {}
        latest_run_ids: dict[str, str] = {}
        for run in runs:
            run_counts[run.project_id] = run_counts.get(run.project_id, 0) + 1
            latest_run_ids.setdefault(run.project_id, run.id)

        documents = list(
            db.scalars(
                select(AnalysisDocument).where(
                    AnalysisDocument.run_id.in_(latest_run_ids.values()),
                    AnalysisDocument.kind == "overall",
                )
            ).all()
        )
        payloads = {document.run_id: document.payload for document in documents}

        briefs: dict[str, ProjectAnalysisBrief] = {}
        for project_id in project_ids:
            run_id = latest_run_ids.get(project_id)
            if run_id is None:
                continue
            briefs[project_id] = self._analysis_brief(
                run_counts.get(project_id, 0), payloads.get(run_id)
            )
        return briefs

    @staticmethod
    def _analysis_brief(
        analyzed_media_count: int, payload: object
    ) -> ProjectAnalysisBrief:
        if not isinstance(payload, dict):
            return ProjectAnalysisBrief(analyzed_media_count=analyzed_media_count)

        raw_overall = payload.get("overall")
        overall = raw_overall if isinstance(raw_overall, dict) else {}
        raw_stats = payload.get("stats")
        stats = raw_stats if isinstance(raw_stats, dict) else {}
        return ProjectAnalysisBrief(
            title=ProjectService._text(overall.get("title")),
            one_line_summary=ProjectService._text(overall.get("one_line_summary")),
            content_type=ProjectService._text(overall.get("content_type")),
            keywords=ProjectService._text_list(overall.get("keywords")),
            tone=ProjectService._text_list(overall.get("tone")),
            scene_count=ProjectService._integer(stats.get("scene_count")),
            key_moment_count=ProjectService._integer(stats.get("key_moment_count")),
            audio_event_count=ProjectService._integer(stats.get("audio_event_count")),
            analyzed_media_count=analyzed_media_count,
        )

    @staticmethod
    def _text(value: object) -> str:
        return value.strip() if isinstance(value, str) else ""

    @staticmethod
    def _text_list(value: object, limit: int = 12) -> list[str]:
        if not isinstance(value, list):
            return []
        result: list[str] = []
        for item in value:
            if not isinstance(item, str):
                continue
            item = " ".join(item.split())
            if item and item not in result:
                result.append(item)
            if len(result) >= limit:
                break
        return result

    @staticmethod
    def _integer(value: object) -> int:
        if isinstance(value, bool):
            return 0
        if isinstance(value, (int, float)):
            return max(0, int(value))
        return 0

    def create_project(self, db: Session, payload: ProjectCreate) -> Project:
        project_id = generate_project_id()
        self.storage.create_project_structure(project_id)

        project = Project(
            id=project_id,
            name=payload.name,
            status=ProjectStatus.CREATED.value,
            orientation=payload.orientation,
            agent_mode=payload.agent_mode,
        )
        try:
            db.add(project)
            db.commit()
            db.refresh(project)
        except Exception:
            db.rollback()
            logger.exception("Failed to persist project %s; cleaning up directory", project_id)
            self.storage.remove_project_directory(project_id)
            raise

        return project

    def delete_project(self, db: Session, project_id: str) -> None:
        """Delete a project and everything stored for it.

        Database rows are removed explicitly so the behaviour does not depend
        on database-level ``ON DELETE CASCADE`` (SQLite tests often leave
        foreign-key enforcement off). Files are removed after the commit; if a
        still-running process holds one open, the database deletion still wins
        and the orphan directory is logged for manual cleanup.
        """
        project = self.get_project(db, project_id)
        if self.analysis_service is not None:
            try:
                self.analysis_service.preserve_before_project_delete(db, project_id)
            except Exception:
                logger.exception(
                    "Failed to preserve reusable analysis before deleting project %s",
                    project_id,
                )
                db.rollback()
            project = self.get_project(db, project_id)
        run_ids = list(
            db.scalars(
                select(AnalysisRun.id).where(AnalysisRun.project_id == project_id)
            )
        )
        db.execute(
            delete(AnalysisChunk).where(AnalysisChunk.project_id == project_id)
        )
        if run_ids:
            db.execute(
                delete(AnalysisDocument).where(
                    AnalysisDocument.run_id.in_(run_ids)
                )
            )
            db.execute(delete(AnalysisRun).where(AnalysisRun.id.in_(run_ids)))
        db.execute(delete(MediaFile).where(MediaFile.project_id == project_id))
        db.execute(delete(Project).where(Project.id == project.id))
        db.commit()
        invalidate_project(project_id)

        try:
            self.storage.remove_project_directory(project_id)
        except OSError:
            logger.exception(
                "Project %s was deleted from the database but its storage "
                "directory could not be removed",
                project_id,
            )
