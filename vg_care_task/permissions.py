"""Authorization for follow-up tasks, built on CARE's existing encounter permissions.

No new permission or role: reading needs `can_read_encounter_clinical_data`, writing needs
`can_write_encounter_clinical_data`, both in a department of the encounter (or its location).
"""

from django.db.models import Q

from care.emr.models.organization import FacilityOrganizationUser
from care.security.authorization.base import (
    AuthorizationController,
    AuthorizationHandler,
)
from care.security.permissions.encounter import EncounterPermissions


class TaskAccess(AuthorizationHandler):
    def can_write_followup_task(self, user, encounter):
        """Clinical-data write on the encounter. Unlike core's
        `can_update_encounter_clinical_data` it also holds on a completed encounter,
        because follow-ups are mostly worked after discharge."""
        orgs = [*encounter.facility_organization_cache]
        if encounter.current_location:
            orgs.extend(encounter.current_location.facility_organization_cache)
        return self.check_permission_in_facility_organization(
            [EncounterPermissions.can_write_encounter_clinical_data.name],
            user,
            orgs=orgs,
        )

    def get_followup_task_scope(self, user, qs, facility=None):
        """Narrow `qs` (FollowUpTask) to the tasks `user` may read.

        The user holds the read role in a department of the encounter or its location.
        Encounter-less tasks (legacy rows; creating one is no longer possible) are
        unreadable to everyone, superusers included, so they cannot be reached through the API.
        """
        qs = qs.filter(encounter__isnull=False)
        if user.is_superuser:
            return qs
        roles = self.get_role_from_permissions(
            [EncounterPermissions.can_read_encounter_clinical_data.name]
        )
        memberships = FacilityOrganizationUser.objects.filter(
            user=user, role_id__in=roles
        )
        if facility is not None:
            memberships = memberships.filter(organization__facility=facility)
        orgs = list(memberships.values_list("organization_id", flat=True))
        return qs.filter(
            Q(encounter__facility_organization_cache__overlap=orgs)
            | Q(encounter__current_location__facility_organization_cache__overlap=orgs)
        )


AuthorizationController.register_override_controller(TaskAccess)
