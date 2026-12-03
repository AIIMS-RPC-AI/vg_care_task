from django.db import models
from django.db.models import Q

from care.emr.models import EMRBaseModel

OPEN, DONE, CANCELLED = "open", "done", "cancelled"
STATUS_CHOICES = [(s, s) for s in (OPEN, DONE, CANCELLED)]


class FollowUpTask(EMRBaseModel):
    """A follow-up for a patient with a due date, raised from a note or added by hand.

    `source_response` + `source_row` (the row's position in the note's `vg_followup`
    group) identify the note row a task came from, so re-running the hook never
    duplicates it. Hand-added tasks leave both empty.
    """

    facility = models.ForeignKey("facility.Facility", on_delete=models.PROTECT)
    patient = models.ForeignKey("emr.Patient", on_delete=models.PROTECT)
    encounter = models.ForeignKey(
        "emr.Encounter", on_delete=models.PROTECT, null=True, blank=True
    )
    source_response = models.ForeignKey(
        "emr.QuestionnaireResponse", on_delete=models.SET_NULL, null=True, blank=True
    )
    source_row = models.PositiveIntegerField(null=True, blank=True)
    title = models.TextField()
    # The optional note typed with the task (`followup_note` in the questionnaire).
    note = models.TextField(blank=True, default="")
    due_date = models.DateField()
    status = models.CharField(max_length=16, choices=STATUS_CHOICES, default=OPEN)
    assigned_to = models.ForeignKey(
        "users.User",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="vg_care_task_assigned",
    )
    completed_by = models.ForeignKey(
        "users.User",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="vg_care_task_completed",
    )
    completed_at = models.DateTimeField(null=True, blank=True)
    completion_note = models.TextField(blank=True, default="")

    class Meta:
        indexes = [
            models.Index(fields=["facility", "status", "due_date"]),
            models.Index(fields=["assigned_to", "status", "due_date"]),
            models.Index(fields=["patient", "due_date"]),
        ]
        constraints = [
            models.UniqueConstraint(
                fields=["source_response", "source_row"],
                condition=Q(source_response__isnull=False),
                name="vg_care_task_one_per_note_row",
            ),
            models.CheckConstraint(
                condition=Q(status__in=[OPEN, DONE, CANCELLED]),
                name="vg_care_task_status_valid",
            ),
        ]
