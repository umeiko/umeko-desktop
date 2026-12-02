"""Desktop reminder tool authorization and presentation routing."""
import uuid

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QGuiApplication

from .pet_reminders import PetReminders


class DesktopReminders(PetReminders):
    systemDue = Signal(object)

    def __init__(self, manager):
        self.manager = manager
        self.binding = uuid.uuid4().hex
        # Keep the existing profile file so the desktop and pet see the same reminders.
        super().__init__(manager.root / 'state' / 'desktop-pet', manager, visible=lambda: True,
                         notifications=lambda: manager.pet.config['reminderNotificationsEnabled'],
                         assistant=lambda: manager.global_agents.pet_assistant_id,
                         notify_assistant=lambda owner: bool(owner) and manager.pet.visible
                         and owner == manager.global_agents.pet_assistant_id)
        self.due.connect(self.present_system)
        app = QGuiApplication.instance()
        if isinstance(app, QGuiApplication):
            app.applicationStateChanged.connect(self.application_state_changed)

    def application_state_changed(self, state):
        if state == Qt.ApplicationActive:
            self.check()

    def present_system(self, items):
        if not self.manager.pet.visible:
            self.systemDue.emit(items)

    def binding_for(self, record):
        bus = self.manager.global_agents
        if (record is None or self.closed or self.manager.closed or not bus.active
                or not self.manager.enabled('global-agents') or record.global_agent not in bus.agents):
            return ''
        agent = record.global_agent
        if (bus.records.get(agent) is record or bus.member_sessions.get(agent) is record
                or record.im_channel and any(state is record for state, _ in bus.im_channel.channels.values())):
            return self.binding
        return ''

    def call(self, record, args):
        binding = self.binding_for(record)
        if not binding:
            return {'ok': False, 'status': 'unavailable'}
        if args.get('binding') != binding:
            return {'ok': False, 'status': 'binding_changed'}
        operations = {'list': 'listItems', 'get': 'getItem', 'create': 'createItem',
                      'update': 'updateItem', 'delete': 'deleteItem', 'complete': 'completeItem'}
        action = args.get('action')
        if not isinstance(action, str) or action not in operations:
            raise ValueError('Unknown reminder action')
        values = {key: value for key, value in args.items() if key not in ('action', 'binding', 'offset', 'limit')}
        agent = record.global_agent
        owners = ('', agent) if agent == self.manager.global_agents.pet_assistant_id else (agent,)
        if action == 'list':
            offset, limit = args.get('offset', 0), args.get('limit', 50)
            if type(offset) is not int or not 0 <= offset <= 10000 or type(limit) is not int or not 1 <= limit <= 100:
                raise ValueError('Invalid reminder pagination')
            result = self.handle('listItems', values)
            items = [row for row in result['items'] if row['agentId'] in owners]
            page = items[offset:offset + limit]
            return {'ok': True, **result, 'items': page, 'nextOffset': offset + len(page), 'hasMore': len(items) > offset + limit}
        if 'offset' in args or 'limit' in args:
            raise ValueError('Pagination is only available for list')
        if action != 'create' and self.handle('getItem', {'id': values.get('id')})['item']['agentId'] not in owners:
            raise ValueError('Reminder belongs to another Agent')
        return {'ok': True, **self.handle(operations[action], values, owner=agent)}
