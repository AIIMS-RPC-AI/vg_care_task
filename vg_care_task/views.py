"""Endpoints under /api/vg_care_task/.

Reads are scoped by `TaskAccess.get_followup_task_scope` (an unreadable task is a 404, and
tasks without an encounter are never readable); writes need clinical-data write on the
task's encounter.
"""

from datetime import date
from typing import Literal
from uuid import UUID

from django.db import transaction
from django.utils.timezone import localdate, now
from pydantic import BaseModel, Field
from pydantic import ValidationError as PydanticValidationError
from rest_framework.exceptions import APIException, PermissionDenied, ValidationError
from rest_framework.response import Response
from rest_framework.views import APIView

from care.emr.models import Encounter
from care.security.authorization import AuthorizationController
from care.utils.shortcuts import get_object_or_404
from vg_care_task.models import CANCELLED, DONE, OPEN, FollowUpTask

MAX_PAGE = 100
FILTER_UUIDS = ("facility", "patient", "encounter")
TRUE = {"true", "1"}


class Conflict(APIException):
    status_code = 409
    default_detail = "Conflict"


def parse(model, data):
    try:
        return model(**data)
    except (PydanticValidationError, TypeError) as e:
        raise ValidationError("Invalid request") from e


def scoped(user, facility=None):
    qs = FollowUpTask.objects.select_related(
        "patient",
        "encounter",
        "assigned_to",
        "completed_by",
        "source_response__questionnaire",
    )
    return AuthorizationController.call(
        "get_followup_task_scope", user, qs, facility=facility
    )


def can_write(user, task) -> bool:
    return AuthorizationController.call("can_write_followup_task", user, task.encounter)


def serialize(t: FollowUpTask) -> dict:
    source = t.source_response
    return {
        "id": str(t.external_id),
        "facility": str(t.facility.external_id),
        "patient": {"id": str(t.patient.external_id), "name": t.patient.name},
        "encounter": str(t.encounter.external_id) if t.encounter else None,
        "source": {
            "id": str(source.external_id),
            "title": source.questionnaire.title if source.questionnaire else "",
            "created_date": source.created_date,
        }
        if source
        else None,
        "title": t.title,
        "note": t.note,
        "due_date": t.due_date,
        "status": t.status,
        "assigned_to": {
            "id": str(t.assigned_to.external_id),
            "name": t.assigned_to.full_name,
        }
        if t.assigned_to
        else None,
        "completed_by": {
            "id": str(t.completed_by.external_id),
            "name": t.completed_by.full_name,
        }
        if t.completed_by
        else None,
        "completed_at": t.completed_at,
        "completion_note": t.completion_note,
    }


class CreateRequest(BaseModel):
    title: str = Field(min_length=1, max_length=1000)
    due_date: date
    note: str = Field(default="", max_length=2000)
    # The encounter fixes the patient and facility.
    encounter: UUID


class UpdateRequest(BaseModel):
    status: Literal["done", "cancelled"]
    note: str = Field(default="", max_length=2000)


class TaskListView(APIView):
    def get(self, request):
        params = request.query_params
        qs = scoped(request.user)
        for key in FILTER_UUIDS:
            if key in params:
                try:
                    value = UUID(params[key])
                except ValueError as e:
                    msg = f"{key} must be a UUID"
                    raise ValidationError(msg) from e
                qs = qs.filter(**{f"{key}__external_id": value})
        status = params.get("status")
        if status:
            if status not in (OPEN, DONE, CANCELLED):
                raise ValidationError("status must be open, done or cancelled")
            qs = qs.filter(status=status)
        if params.get("mine", "").lower() in TRUE:
            qs = qs.filter(assigned_to=request.user)
        if params.get("overdue", "").lower() in TRUE:
            qs = qs.filter(status=OPEN, due_date__lt=localdate())
        try:
            limit = min(max(int(params.get("limit", 20)), 1), MAX_PAGE)
            offset = max(int(params.get("offset", 0)), 0)
        except ValueError as e:
            raise ValidationError("limit and offset must be integers") from e
        qs = qs.order_by("due_date", "id")
        return Response(
            {
                "count": qs.count(),
                "results": [serialize(t) for t in qs[offset : offset + limit]],
            }
        )

    def post(self, request):
        body = parse(CreateRequest, request.data)
        encounter = get_object_or_404(
            Encounter.objects.select_related("patient", "facility", "current_location"),
            external_id=body.encounter,
        )
        task = FollowUpTask(
            facility=encounter.facility, patient=encounter.patient, encounter=encounter
        )
        if not can_write(request.user, task):
            raise PermissionDenied("You cannot add a follow-up for this patient")
        task.title, task.note, task.due_date = body.title, body.note, body.due_date
        task.assigned_to = task.created_by = task.updated_by = request.user
        task.save()
        return Response(serialize(scoped(request.user).get(pk=task.pk)), status=201)


class TaskDetailView(APIView):
    def get(self, request, task_id):
        task = get_object_or_404(scoped(request.user), external_id=task_id)
        return Response(serialize(task))

    def patch(self, request, task_id):
        body = parse(UpdateRequest, request.data)
        task = get_object_or_404(scoped(request.user), external_id=task_id)
        if not can_write(request.user, task):
            raise PermissionDenied("You cannot update this follow-up")
        with transaction.atomic():
            # Lock the row so two closers cannot both see it open; ATOMIC_REQUESTS is on too.
            locked = FollowUpTask.objects.select_for_update().get(pk=task.pk)
            if locked.status != OPEN:
                raise Conflict("This follow-up is no longer open")
            task.status = body.status
            task.completed_by = task.updated_by = request.user
            task.completed_at = now()
            task.completion_note = body.note
            task.save()
        return Response(serialize(task))
