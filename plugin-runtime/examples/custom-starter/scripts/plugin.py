from umeko_plugin_sdk import Plugin


class CustomStarterPlugin(Plugin):
    def __init__(self, context):
        super().__init__(context)
        self._calls = 0

    def handle(self, method, arguments):
        if method == 'status':
            self._calls += 1
            return {
                'greeting': self.context.config.get('greeting', 'Live Custom Widget'),
                'workspace': str(self.context.workspace),
                'calls': self._calls,
            }
        return super().handle(method, arguments)


def create_plugin(context):
    return CustomStarterPlugin(context)
