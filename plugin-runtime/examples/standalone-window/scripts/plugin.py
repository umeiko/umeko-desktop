from umeko_plugin_sdk import Plugin, PluginError


class Demo(Plugin):
    def handle(self, method, args):
        if method != 'read':
            raise PluginError('Unknown standalone operation')
        session = self.context.request_session
        return {'message': 'A separate view, with its own lifecycle.',
                'boundToChat': bool(session.get('id') or session.get('workspace'))}


def create_plugin(context):
    return Demo(context)
