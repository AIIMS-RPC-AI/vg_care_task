"""Hook, filters and authorization for follow-up tasks (synthetic data only)."""

from datetime import timedelta
from uuid import uuid4

from django.utils.timezone import localdate
from model_bakery import baker

from care.emr.models.questionnaire import Questionnaire, QuestionnaireResponse
from care.utils.tests.base import CareAPITestBase
from vg_care_task.models import FollowUpTask

URL = "/api/vg_care_task/"
GROUP, TASK, DUE, NOTE = (str(uuid4()) for _ in range(4))
READ = ["can_read_encounter_clinical_data"]
WRITE = ["can_write_encounter_clinical_data"]


def row(task, due, note=None):
    answers = [
        {"question_id": TASK, "values": [{"value": task}]},
        {"question_id": DUE, "values": [{"value": due}]},
    ]
    if note:
        answers.append({"question_id": NOTE, "values": [{"value": note}]})
    return answers


class TaskTests(CareAPITestBase):
    def setUp(self):
        super().setUp()
        self.facility = self.create_facility(user=self.create_super_user())
        self.dept = self.create_facility_organization(
            facility=self.facility, org_type="dept"
        )
        self.patient = self.create_patient()
        self.encounter = self.create_encounter(self.patient, self.facility, self.dept)
        self.doctor = self.make_user("doctor", READ + WRITE)
        self.reader = self.make_user("reader", READ)
        self.stranger = self.create_user(username="stranger")
        self.questionnaire = baker.make(
            Questionnaire,
            slug="vg-test-note",
            questions=[
                {
                    "id": GROUP,
                    "link_id": "vg_followup",
                    "type": "group",
                    "repeats": True,
                    "questions": [
                        {"id": TASK, "link_id": "followup_task", "type": "text"},
                        {"id": DUE, "link_id": "followup_due", "type": "date"},
                        {"id": NOTE, "link_id": "followup_note", "type": "text"},
                    ],
                }
            ],
        )

    def make_user(self, name, permissions):
        user = self.create_user(username=name)
        role = self.create_role_with_permissions(permissions)
        self.attach_role_facility_organization_user(self.dept, user, role)
        return user

    def note(self, rows, created_by=None):
        return baker.make(
            QuestionnaireResponse,
            questionnaire=self.questionnaire,
            created_by=created_by or self.doctor,
            patient=self.patient,
            encounter=self.encounter,
            subject_id=self.encounter.external_id,
            responses=[{"question_id": GROUP, "sub_results": rows}],
            structured_responses={},
        )

    def task(self, **over):
        data = {
            "facility": self.facility,
            "patient": self.patient,
            "encounter": self.encounter,
            "title": "Review labs",
            "due_date": localdate(),
            "assigned_to": self.doctor,
        }
        return baker.make(FollowUpTask, **{**data, **over})

    def get(self, user, query="", path=""):
        self.client.force_authenticate(user)
        return self.client.get(f"{URL}{path}{query}")

    # -- hook ---------------------------------------------------------------
    def test_hook_creates_tasks_and_skips_incomplete_rows(self):
        qr = self.note(
            [
                row("Check wound", "2026-12-20", "after dressing"),
                row("", "2026-12-21"),
                row("No date", ""),
                row("Bad date", "soon"),
                row("Repeat CBC", "2026-12-25T00:00:00Z"),
            ]
        )
        tasks = FollowUpTask.objects.filter(source_response=qr).order_by("source_row")
        self.assertEqual([t.title for t in tasks], ["Check wound", "Repeat CBC"])
        self.assertEqual(tasks[0].note, "after dressing")
        self.assertEqual(tasks[0].due_date.isoformat(), "2026-12-20")
        self.assertEqual(tasks[0].assigned_to, self.doctor)
        self.assertEqual(tasks[0].encounter, self.encounter)
        self.assertEqual(tasks[0].facility, self.facility)

    def test_hook_is_idempotent(self):
        qr = self.note([row("Check wound", "2026-12-20")])
        qr.save()
        qr.save()
        from vg_care_task.hooks import create_followup_tasks

        create_followup_tasks(QuestionnaireResponse, qr, created=True)
        self.assertEqual(FollowUpTask.objects.filter(source_response=qr).count(), 1)

    def test_hook_creates_tasks_when_revision_is_saved_after_create(self):
        # Submit creates the response at revision 1, then saves the live revision separately.
        old = baker.make(
            Questionnaire,
            slug="vg-test-note-r1",
            questions=[],
            latest_revision=self.questionnaire,
            internal_revision=1,
        )
        self.assertIsNotNone(old)
        self.questionnaire.internal_revision = 2
        self.questionnaire.save()
        qr = self.note([row("Check wound", "2026-12-20")])
        self.assertEqual(FollowUpTask.objects.filter(source_response=qr).count(), 0)
        qr.revision = 2
        qr.save(update_fields=["revision"])
        self.assertEqual(FollowUpTask.objects.filter(source_response=qr).count(), 1)

    def test_hook_ignores_notes_without_the_group(self):
        other = baker.make(Questionnaire, slug="vg-other", questions=[])
        baker.make(
            QuestionnaireResponse,
            questionnaire=other,
            patient=self.patient,
            encounter=self.encounter,
            subject_id=self.encounter.external_id,
            responses=[{"question_id": GROUP, "sub_results": [row("x", "2026-12-20")]}],
            structured_responses={},
        )
        self.assertEqual(FollowUpTask.objects.count(), 0)

    # -- filters ------------------------------------------------------------
    def test_list_filters_and_order(self):
        today = localdate()
        late = self.task(title="late", due_date=today - timedelta(days=2))
        soon = self.task(title="soon", due_date=today + timedelta(days=1))
        done = self.task(
            title="done", status="done", due_date=today - timedelta(days=5)
        )
        theirs = self.task(title="theirs", assigned_to=self.reader)
        other_patient = self.task(title="other patient", patient=self.create_patient())
        ids = lambda r: [t["title"] for t in r.json()["results"]]  # noqa: E731

        everything = self.get(self.doctor)
        self.assertEqual(everything.status_code, 200)
        # other_patient has the same encounter, so it is visible too.
        self.assertEqual(
            ids(everything), ["done", "late", "theirs", "other patient", "soon"]
        )
        self.assertEqual(everything.json()["count"], 5)
        self.assertEqual(
            ids(self.get(self.doctor, "?mine=true&status=open")),
            ["late", "other patient", "soon"],
        )
        self.assertEqual(ids(self.get(self.doctor, "?overdue=true")), ["late"])
        self.assertEqual(ids(self.get(self.doctor, "?status=done")), ["done"])
        pid = self.patient.external_id
        self.assertEqual(self.get(self.doctor, f"?patient={pid}").json()["count"], 4)
        eid, fid = self.encounter.external_id, self.facility.external_id
        self.assertEqual(self.get(self.doctor, f"?encounter={eid}").json()["count"], 5)
        self.assertEqual(self.get(self.doctor, f"?facility={fid}").json()["count"], 5)
        self.assertEqual(
            self.get(self.doctor, f"?facility={uuid4()}").json()["count"], 0
        )
        self.assertEqual(self.get(self.doctor, "?limit=2&offset=1").json()["count"], 5)
        self.assertEqual(len(self.get(self.doctor, "?limit=2").json()["results"]), 2)
        self.assertEqual(self.get(self.doctor, "?status=bogus").status_code, 400)
        self.assertEqual(self.get(self.doctor, "?patient=nope").status_code, 400)
        del late, soon, done, theirs, other_patient

    # -- authorization ------------------------------------------------------
    def test_unrelated_user_sees_and_changes_nothing(self):
        task = self.task()
        self.assertEqual(self.get(self.stranger).json()["count"], 0)
        self.assertEqual(
            self.get(self.stranger, path=f"{task.external_id}/").status_code, 404
        )
        self.client.force_authenticate(self.stranger)
        patch = self.client.patch(
            f"{URL}{task.external_id}/", {"status": "done"}, format="json"
        )
        self.assertEqual(patch.status_code, 404)
        create = self.client.post(
            URL,
            {
                "title": "x",
                "due_date": "2026-12-20",
                "encounter": str(self.encounter.external_id),
            },
            format="json",
        )
        self.assertEqual(create.status_code, 403)
        task.refresh_from_db()
        self.assertEqual(task.status, "open")

    def test_reader_can_read_but_not_write(self):
        task = self.task()
        self.assertEqual(
            self.get(self.reader, path=f"{task.external_id}/").status_code, 200
        )
        self.client.force_authenticate(self.reader)
        patch = self.client.patch(
            f"{URL}{task.external_id}/", {"status": "done"}, format="json"
        )
        self.assertEqual(patch.status_code, 403)

    # -- writes -------------------------------------------------------------
    def test_create_then_mark_done(self):
        self.client.force_authenticate(self.doctor)
        created = self.client.post(
            URL,
            {
                "title": "Phone the family",
                "due_date": "2026-12-20",
                "encounter": str(self.encounter.external_id),
            },
            format="json",
        )
        self.assertEqual(created.status_code, 201, created.content)
        body = created.json()
        self.assertEqual(body["status"], "open")
        self.assertEqual(body["assigned_to"]["id"], str(self.doctor.external_id))
        self.assertIsNone(body["source"])

        done = self.client.patch(
            f"{URL}{body['id']}/",
            {"status": "done", "note": "spoke to son"},
            format="json",
        )
        self.assertEqual(done.status_code, 200, done.content)
        self.assertEqual(done.json()["status"], "done")
        self.assertEqual(done.json()["completion_note"], "spoke to son")
        self.assertEqual(
            done.json()["completed_by"]["id"], str(self.doctor.external_id)
        )
        self.assertIsNotNone(done.json()["completed_at"])
        again = self.client.patch(
            f"{URL}{body['id']}/", {"status": "cancelled"}, format="json"
        )
        self.assertEqual(again.status_code, 409)

    def test_create_rejects_bad_bodies(self):
        self.client.force_authenticate(self.doctor)
        for body in (
            {"title": "x", "due_date": "2026-12-20"},
            {
                "title": "",
                "due_date": "2026-12-20",
                "encounter": str(self.encounter.external_id),
            },
            {
                "title": "x",
                "due_date": "not-a-date",
                "encounter": str(self.encounter.external_id),
            },
        ):
            self.assertEqual(
                self.client.post(URL, body, format="json").status_code, 400
            )
        patch = self.client.patch(
            f"{URL}{self.task().external_id}/", {"status": "open"}, format="json"
        )
        self.assertEqual(patch.status_code, 400)

    def test_create_needs_an_encounter(self):
        self.client.force_authenticate(self.doctor)
        body = {
            "title": "x",
            "due_date": "2026-12-20",
            "patient": str(self.patient.external_id),
            "facility": str(self.facility.external_id),
        }
        self.assertEqual(self.client.post(URL, body, format="json").status_code, 400)
        self.assertFalse(FollowUpTask.objects.exists())

    def test_encounter_less_tasks_are_unreachable(self):
        task = self.task(encounter=None)
        superuser = self.create_super_user(username="root")
        for user in (self.doctor, superuser):
            self.assertEqual(self.get(user).json()["count"], 0)
            self.assertEqual(
                self.get(user, path=f"{task.external_id}/").status_code, 404
            )
            self.client.force_authenticate(user)
            patch = self.client.patch(
                f"{URL}{task.external_id}/", {"status": "done"}, format="json"
            )
            self.assertEqual(patch.status_code, 404)

    def test_entered_in_error_note_cancels_only_open_tasks(self):
        qr = self.note(
            [row("a", "2026-12-20"), row("b", "2026-12-21"), row("c", "2026-12-22")]
        )
        FollowUpTask.objects.filter(source_response=qr, source_row=1).update(
            status="done"
        )
        FollowUpTask.objects.filter(source_response=qr, source_row=2).update(
            status="cancelled", completion_note="mine"
        )
        qr.status = "entered_in_error"
        qr.save()
        by_row = {
            t.source_row: t for t in FollowUpTask.objects.filter(source_response=qr)
        }
        self.assertEqual(by_row[0].status, "cancelled")
        self.assertEqual(by_row[0].completion_note, "Source note entered in error")
        self.assertEqual(by_row[1].status, "done")
        self.assertEqual(by_row[2].completion_note, "mine")

    def test_hook_makes_no_tasks_for_entered_in_error_note(self):
        qr = self.note([row("a", "2026-12-20")])
        FollowUpTask.objects.all().delete()
        qr.status = "entered_in_error"
        qr.save()
        self.assertFalse(FollowUpTask.objects.exists())

    def test_hook_skips_first_save_at_a_stale_default_revision(self):
        self.questionnaire.internal_revision = 2
        self.questionnaire.save()
        qr = self.note([row("a", "2026-12-20")])
        self.assertFalse(FollowUpTask.objects.filter(source_response=qr).exists())

    def test_hook_task_shows_its_source_note(self):
        qr = self.note([row("Check wound", "2026-12-20")])
        data = self.get(self.doctor).json()["results"][0]
        self.assertEqual(data["source"]["id"], str(qr.external_id))
        self.assertEqual(data["encounter"], str(self.encounter.external_id))
