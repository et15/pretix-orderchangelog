from django.utils.translation import gettext_lazy

from . import __version__

try:
    from pretix.base.plugins import PLUGIN_LEVEL_ORGANIZER, PluginConfig
except ImportError:
    raise RuntimeError(
        "Please use pretix 2026.9.0 or above to run this plugin!",
    ) from None


class PluginApp(PluginConfig):
    default = True
    name = "pretix_orderchangelog"
    verbose_name = "Order changelog"

    class PretixPluginMeta:
        name = gettext_lazy("Order changelog")
        author = "et15"
        description = gettext_lazy(
            "Readable detail changes and staff notes in the order history"
        )
        visible = True
        version = __version__
        category = "FEATURE"
        compatibility = "pretix>=2026.9.0"
        level = PLUGIN_LEVEL_ORGANIZER
        settings_links = []
        navigation_links = []

    def ready(self):
        from . import signals  # NOQA
