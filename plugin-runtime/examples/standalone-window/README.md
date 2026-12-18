# Standalone window demo

Enable the installed application Widget, open its side panel, then select **Open sample window**. The panel is just the launcher; the view has its own native Qt window and continues to refresh even when the panel closes or the active chat changes. Disable or uninstall the Widget to close the window.

The sample reads no chats or workspace files. Its window calls an application-worker method that returns the locally stored fixture message.
