"""Read contract for trusted local discovery views, including the future GitHub module."""

import asyncio
from typing import Annotated, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field


class RepositoryRoute(BaseModel):
    model_config = ConfigDict(extra="forbid")
    provider: str
    analysis: bool
    code_write: bool
    create_pr: bool
    reason: str


class DiscoveryView(Protocol):
    """Dot owns the records. Other local modules delegate reads and decisions here."""

    def page(self, before: int = 0, limit: int = 20) -> dict: ...
    def details(self, did: str) -> dict: ...
    def decide(self, did: str, action: Literal["defer", "delete", "send"]) -> None: ...

# This catalog is local to the authenticated settings panel. It supplies names,
# not credentials, repository contents or permission to run a task.
PROJECT_CATALOG_V1 = "github.repository_catalog.v1"
RepositoryName = Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9-]{0,38}/[A-Za-z0-9_.-]{1,100}$")]
CatalogCursor = Annotated[str, Field(max_length=1024)]


class ProjectQuery(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    revision: str = Field(min_length=1, max_length=128)
    query: str = Field("", max_length=100)
    cursor: CatalogCursor = ""


class ProjectSelection(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    revision: str = Field(min_length=1, max_length=128)
    repositories: list[RepositoryName] = Field(min_length=1, max_length=30)


class ProjectPage(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    repositories: list[RepositoryName] = Field(max_length=20)
    next_cursor: CatalogCursor = ""


class ProjectCatalog(Protocol):
    @property
    def revision(self) -> str | None:
        """Local non-secret generation. Change on account, connection or access changes."""
        ...

    async def projects(self, query: ProjectQuery) -> ProjectPage:
        """Return at most 20 connected, currently permitted repositories, without prompting."""
        ...


def github_projects(modules):
    github = modules.get("github")
    if github and github.state == "running" and PROJECT_CATALOG_V1 in github.manifest.capabilities:
        return github.project_catalog
    return None


def catalog_revision(modules) -> str | None:
    provider = github_projects(modules)
    if provider is not None:
        try:
            revision = provider.revision
        except (OSError, ValueError):
            return None
        if isinstance(revision, str) and 0 < len(revision) <= 128:
            return revision
    return None


async def project_page(modules, query: ProjectQuery) -> dict:
    provider = github_projects(modules)
    if provider is None or catalog_revision(modules) != query.revision:
        return {"state": "unavailable"}
    try:
        page = ProjectPage.model_validate(await asyncio.wait_for(provider.projects(query), timeout=5))
    except (TimeoutError, ValueError, OSError):
        return {"state": "unavailable"}
    if github_projects(modules) is not provider or catalog_revision(modules) != query.revision:
        return {"state": "unavailable"}
    return {"state": "ready", **page.model_dump()}
