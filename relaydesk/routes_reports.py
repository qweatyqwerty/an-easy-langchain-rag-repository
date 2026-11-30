from typing import Annotated

from fastapi import APIRouter, Query
from fastapi.responses import Response
from pydantic import BaseModel, Field, StringConstraints

from .reports import SectionKey
from .report_word import WORD_MIME, render_report
from .routes_assistant import RequestKey
from .runtime import Scope

router = APIRouter(prefix="/api/workspaces/{workspace}/incidents/{incident_id}/reports", tags=["工单报告"])


class ReportFocus(BaseModel):
    case_revision: Annotated[int, Field(ge=1)]
    version: Annotated[int, Field(ge=0)]


class GenerateReport(ReportFocus):
    section: SectionKey | None = None


class EditReport(ReportFocus):
    version: Annotated[int, Field(ge=1)]
    body: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=12000)]


@router.get("")
def reports(scope: Scope, incident_id: str, before: Annotated[int | None, Query(ge=1)] = None):
    return scope.runtime.reports.view(scope.id, incident_id, before=before)


@router.post("/runs", status_code=202)
def run_report(scope: Scope, incident_id: str, payload: GenerateReport, key: RequestKey = None):
    case = scope.runtime.reports.incidents.get(scope.id, incident_id)
    return scope.runtime.queue.enqueue(scope.id, "report", f'{case["code"]} 支持报告', payload.model_dump(),
                                       subject=incident_id, request_key=key)


@router.get("/compare")
def compare_reports(scope: Scope, incident_id: str,
                    before: Annotated[int, Query(ge=1)], after: Annotated[int, Query(ge=1)]):
    return scope.runtime.reports.compare(scope.id, incident_id, before, after)


@router.get("/{version}")
def report_version(scope: Scope, incident_id: str, version: Annotated[int, Field(ge=1)]):
    return scope.runtime.reports.view(scope.id, incident_id, version=version)


@router.patch("/sections/{section}")
def edit_report(scope: Scope, incident_id: str, section: SectionKey, payload: EditReport):
    return scope.runtime.reports.edit(scope.id, incident_id, payload.case_revision, payload.version, section, payload.body)


@router.get("/{version}/word")
def report_word(scope: Scope, incident_id: str, version: Annotated[int, Field(ge=1)]):
    selected = scope.runtime.reports.view(scope.id, incident_id, version=version)
    name = f'{selected["incident_code"]}-support-v{version}.docx'
    return Response(render_report(selected["incident_code"], selected["report"]), media_type=WORD_MIME,
                    headers={"Content-Disposition": f'attachment; filename="{name}"'})
