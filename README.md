# vg_care_task

CARE backend plug for **follow-up tasks**: a doctor writing a note lists things to do for the
patient, each with a due date, and they land on a worklist where they are marked done.

## Where tasks come from

1. **A note.** A `post_save` hook on `QuestionnaireResponse` (on creation, encounter notes only)
   looks for a repeating group with link_id `vg_followup`. Each row has `followup_task` (text),
   `followup_due` (date) and an optional `followup_note`. Rows without a task or a due date are
   skipped. One `FollowUpTask` per row, unique on `(source_response, source_row)`, so re-running
   the hook never duplicates. `assigned_to` is the note author. Add the block to a questionnaire
   with `ohc_plans/scripts/questionnaires_followup.py`.
2. **By hand**: `POST /api/vg_care_task/`.

A response stores answers by question id; the hook maps them to link ids through the
questionnaire the response was submitted against. A later edit of a note's rows is not re-synced.

## Endpoints

| Method | Path | Purpose |
| --- | --- | --- |
| GET | `/` | `?facility=&patient=&encounter=` (uuids) `&status=open\|done\|cancelled &mine=true &overdue=true &limit=&offset=`; ordered by `due_date`; `{count, results}`; limit clamped to 100 |
| POST | `/` | `{title, due_date, note?, encounter}` or `{title, due_date, note?, patient, facility}`; assigned to the caller |
| GET | `/<id>/` | one task |
| PATCH | `/<id>/` | `{status: "done"\|"cancelled", note?}`; only an open task; records who and when |

## Access

No new permission or role. Read: `can_read_encounter_clinical_data` in a department of the
encounter (or its location); tasks without an encounter follow the patient list scope. An
unreadable task is a 404. Write: `can_write_encounter_clinical_data` on the encounter, which,
unlike core's check, also holds after discharge; with no encounter, questionnaire submit on the
patient.

## Tests

    docker exec -w /app -e PYTHONPATH=/plugins/vg_care_task -e ADDITIONAL_PLUGS='[...]' \
      care-backend-1 python manage.py test vg_care_task.tests --keepdb

Run `python manage.py migrate` after installing.
