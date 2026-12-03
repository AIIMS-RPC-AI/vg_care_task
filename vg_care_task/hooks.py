"""Turn the `vg_followup` repeating group of a saved note into FollowUpTask rows.

A response stores answers by question id, not link_id, and a repeating group is
`{"question_id": <group>, "sub_results": [[<answer>, ...], ...]}`, one inner list per row,
each answer `{"question_id": <child>, "values": [{"value": ...}]}`. Link ids are looked up
in the questionnaire the response was submitted against.
"""

from datetime import date

from django.db import transaction
from django.db.models.signals import post_save
from django.dispatch import receiver
from django.utils.timezone import now

from care.emr.models.questionnaire import QuestionnaireResponse
from vg_care_task.models import CANCELLED, OPEN, FollowUpTask

GROUP = "vg_followup"
ENTERED_IN_ERROR = "entered_in_error"


def _text(answers: dict, link_id: str) -> str:
    values = answers.get(link_id, {}).get("values") or []
    return str((values[0] or {}).get("value") or "").strip() if values else ""


def _due(answers: dict) -> date | None:
    try:
        return date.fromisoformat(_text(answers, "followup_due")[:10])
    except ValueError:
        return None


@receiver(post_save, sender=QuestionnaireResponse)
def create_followup_tasks(sender, instance, created, raw=False, **kwargs):
    # Not only on creation: submit creates the response at the default revision and then saves
    # `revision` separately, so only that second save resolves the questionnaire that has the group.
    # get_or_create keeps repeats a no-op. ponytail: rows changed by a later edit are not re-synced.
    if raw:
        return
    if instance.status == ENTERED_IN_ERROR:
        # Open tasks of a retracted note are void; done or cancelled ones keep their history.
        # update() skips signals and auto_now, so modified_date is set by hand.
        if not created:
            FollowUpTask.objects.filter(source_response=instance, status=OPEN).update(
                status=CANCELLED,
                completion_note="Source note entered in error",
                modified_date=now(),
            )
        return
    if not instance.encounter_id or not instance.responses:
        return
    # The first save of a submit still carries the default revision, which may not be the one
    # the answers were written against; the follow-up save of `revision` resolves it.
    if (
        created
        and instance.questionnaire_id
        and instance.revision != instance.questionnaire.internal_revision
    ):
        return
    questionnaire = instance.resolved_questionnaire
    if not questionnaire:
        return
    link_ids = {
        qid: q.get("link_id") for qid, q in questionnaire.get_questions_by_id().items()
    }
    group = next(
        (
            r
            for r in instance.responses
            if isinstance(r, dict) and link_ids.get(r.get("question_id")) == GROUP
        ),
        None,
    )
    if not group:
        return
    encounter = instance.encounter
    with transaction.atomic():
        for row, answers in enumerate(group.get("sub_results") or []):
            by_link = {
                link_ids.get(a.get("question_id")): a
                for a in answers
                if isinstance(a, dict)
            }
            title, due = _text(by_link, "followup_task"), _due(by_link)
            if not title or not due:
                continue
            # The unique (source_response, source_row) constraint makes a repeat a no-op.
            FollowUpTask.objects.get_or_create(
                source_response=instance,
                source_row=row,
                defaults={
                    "facility_id": encounter.facility_id,
                    "patient_id": instance.patient_id,
                    "encounter": encounter,
                    "title": title,
                    "note": _text(by_link, "followup_note"),
                    "due_date": due,
                    "assigned_to_id": instance.created_by_id,
                    "created_by_id": instance.created_by_id,
                },
            )
