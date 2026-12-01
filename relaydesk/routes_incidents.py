from datetime import timezone
from typing import Annotated, Literal

from fastapi import APIRouter, Query
from fastapi.responses import Response
from pydantic import AwareDatetime, BaseModel, Field, StringConstraints

from .incidents import Incidents, handoff, postmortem
from .routes_assistant import Offset, PageSize, RequestKey
from .runtime import Scope

router = APIRouter(prefix="/api/workspaces/{workspace}/incidents", tags=["工单"])

Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=90, pattern=r"^[^\r\n]+$")]
Owner = Annotated[str, StringConstraints(strip_whitespace=True, max_length=60)]
Details = Annotated[str, StringConstraints(strip_whitespace=True, max_length=2000)]
Revision = Annotated[int, Field(ge=1)]
Severity = Literal["p1", "p2", "p3", "p4"]
Status = Literal["open", "investigating", "monitoring", "resolved"]


class Evidence(BaseModel):
    thread_id: Annotated[str, StringConstraints(min_length=1, max_length=80)]
    revision: Revision


class CreateIncident(BaseModel):
    title: Title
    severity: Severity = "p3"
    owner: Owner = ""
    impact: Details = ""
    next_update: AwareDatetime | None = None
    source: Evidence | None = None


class AmendIncident(BaseModel):
    revision: Revision
    title: Title | None = None
    severity: Severity | None = None
    owner: Owner | None = None
    impact: Details | None = None
    next_update: AwareDatetime | None = None
    resolution: Details | None = None
    status: Status | None = None


class LinkEvidence(BaseModel):
    revision: Revision
    source: Evidence


class Note(BaseModel):
    revision: Revision
    text: Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=2000)]


class AddCheck(BaseModel):
    revision: Revision
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=900)]


class CheckState(BaseModel):
    revision: Revision
    done: bool


class Publish(BaseModel):
    revision: Revision
    title: Title
    content: Annotated[str, StringConstraints(strip_whitespace=True, min_length=12, max_length=12000)]


def incident_fields(model: BaseModel, *, omit: set[str], partial: bool = False) -> dict:
    data = model.model_dump(exclude=omit, exclude_unset=partial)
    if data.get("next_update"):
        value = data["next_update"].astimezone(timezone.utc)
        data["next_update"] = value.isoformat(timespec="milliseconds").replace("+00:00", "Z")
    return {key: value for key, value in data.items() if value is not None or key == "next_update"}


@router.get("")
def incidents(scope: Scope, status: Status | None = None, q: Annotated[str, Query(max_length=90)] = "",
              limit: PageSize = 40, offset: Offset = 0):
    return Incidents(scope.store).list(scope.id, status, q, limit, offset)


@router.post("", status_code=201)
def create(scope: Scope, request: CreateIncident, key: RequestKey = None):
    fields = incident_fields(request, omit={"source"})
    return Incidents(scope.store).create(scope.id, fields, request.source.model_dump() if request.source else None, key)


@router.get("/{incident_id}")
def read(scope: Scope, incident_id: str):
    return Incidents(scope.store).get(scope.id, incident_id)


@router.patch("/{incident_id}")
def amend(scope: Scope, incident_id: str, request: AmendIncident):
    fields = incident_fields(request, omit={"revision"}, partial=True)
    return Incidents(scope.store).update(scope.id, incident_id, request.revision, fields)


@router.post("/{incident_id}/evidence")
def link(scope: Scope, incident_id: str, request: LinkEvidence):
    return Incidents(scope.store).attach(scope.id, incident_id, request.revision, request.source.model_dump())


@router.get("/{incident_id}/timeline")
def events(scope: Scope, incident_id: str, before: Annotated[int, Query(ge=1, le=9_000_000_000_000_000)]):
    return Incidents(scope.store).timeline(scope.id, incident_id, before)


@router.post("/{incident_id}/notes")
def note(scope: Scope, incident_id: str, request: Note):
    return Incidents(scope.store).add_note(scope.id, incident_id, request.revision, request.text)


@router.post("/{incident_id}/checks")
def add_check(scope: Scope, incident_id: str, request: AddCheck):
    return Incidents(scope.store).change_check(scope.id, incident_id, request.revision, title=request.title)


@router.patch("/{incident_id}/checks/{check_id}")
def update_check(scope: Scope, incident_id: str, check_id: str, request: CheckState):
    return Incidents(scope.store).change_check(scope.id, incident_id, request.revision, check_id=check_id, done=request.done)


@router.get("/{incident_id}/handoff")
def export(scope: Scope, incident_id: str):
    record = Incidents(scope.store).get(scope.id, incident_id)
    return Response(handoff(record), media_type="text/markdown",
                    headers={"Content-Disposition": f'attachment; filename="{record["code"]}-handoff.md"'})


@router.get("/{incident_id}/postmortem")
def publication_draft(scope: Scope, incident_id: str):
    return postmortem(Incidents(scope.store).get(scope.id, incident_id))


@router.post("/{incident_id}/postmortem")
def publish(scope: Scope, incident_id: str, request: Publish):
    scope.writable()
    result = Incidents(scope.store).publish(scope.id, incident_id, request.revision, request.title, request.content)
    scope.runtime.wiki.schedule(scope.id)
    return result
