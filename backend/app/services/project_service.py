import logging

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.exceptions import ProjectNotFoundError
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