"""The official edition runs inside the desktop host, alongside local reminders."""
from umeko_plugin_sdk import PluginError


def create_plugin(context):
    raise PluginError('Umeko Morning requires the built-in desktop host.')
