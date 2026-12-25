"""Plugin architecture: module-based extensions registered through a small context API."""

from .api import PluginContext
from .loader import PLUGIN_NAME_RE, PluginError, PluginManager

__all__ = ["PLUGIN_NAME_RE", "PluginContext", "PluginError", "PluginManager"]
