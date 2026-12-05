import logging

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.core.exceptions import ProjectNotFoundError
from app.models.analysis import AnalysisChunk, AnalysisDocument, AnalysisRun
from app.models.director_job import DirectorEventRecord, DirectorJob
from app.models.director_session import (
    DirectorArtifact,
    DirectorMessage,
    DirectorSession,
)
from app.models.media_file import MediaFile
from app.models.project import Project, ProjectStatus, generate_project_id
from app.schemas.project import ProjectCreate
from app.storage.local import LocalStorageService

logger = logging.getLogger(__name__)


class ProjectService:
    def __init__(self, storage: LocalStorageService) -> None:
        self.storage = storage

    def list_projects(self, db: Session) -> list[Project]:
        statement = select(Project).order_by(Project.updated_at.desc(), Project.created_at.desc())
        return list(db.scalars(statement).all())

    def get_project(self, db: Session, project_id: str) -> Project:
        project = db.get(Project, project_id)
        if project is None:
            raise ProjectNotFoundError(project_id)
        return project

    def create_project(self, db: Session, payload: ProjectCreate) -> Project:
        project_id = generate_project_id()
        self.storage.create_project_structure(project_id)

        project = Project(
            id=project_id,
            name=payload.name,
            status=ProjectStatus.CREATED.value,
            orientation=payload.orientation,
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
        run_ids = list(
            db.scalars(
                select(AnalysisRun.id).where(AnalysisRun.project_id == project_id)
            )
        )
        job_ids = list(
            db.scalars(
                select(DirectorJob.id).where(DirectorJob.project_id == project_id)
            )
        )
        session_ids = list(
            db.scalars(
                select(DirectorSession.id).where(
                    DirectorSession.project_id == project_id
                )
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
        # Conversation rows must go before director_jobs: sessions reference
        # jobs and SQLite tests often run without foreign-key cascades.
        db.execute(
            delete(DirectorArtifact).where(
                DirectorArtifact.project_id == project_id
            )
        )
        if session_ids:
            db.execute(
                delete(DirectorMessage).where(
                    DirectorMessage.session_id.in_(session_ids)
                )
            )
            db.execute(
                delete(DirectorSession).where(
                    DirectorSession.id.in_(session_ids)
                )
            )
        if job_ids:
            db.execute(
                delete(DirectorEventRecord).where(
                    DirectorEventRecord.job_id.in_(job_ids)
                )
            )
            db.execute(delete(DirectorJob).where(DirectorJob.id.in_(job_ids)))
        db.execute(delete(MediaFile).where(MediaFile.project_id == project_id))
        db.execute(delete(Project).where(Project.id == project.id))
        db.commit()

        try:
            self.storage.remove_project_directory(project_id)
        except OSError:
            logger.exception(
                "Project %s was deleted from the database but its storage "
                "directory could not be removed",
                project_id,
            )