from django.apps import AppConfig

PLUGIN_NAME = "vg_care_task"


class VgCareTaskConfig(AppConfig):
    name = PLUGIN_NAME
    verbose_name = "VG Care Task"

    def ready(self):
        # Registers the authorization handler and the QuestionnaireResponse hook.
        from vg_care_task import hooks, permissions  # noqa: F401
