"""Stable conversation scopes and lightweight reading positions."""
from dataclasses import dataclass
import json
from typing import Literal
from collections.abc import Mapping


@dataclass(frozen=True, slots=True)
class ScopeKey:
    kind: str
    owner: str
    child: str = ''
    runtime: str = 'builtin'

    def encode(self):
        return json.dumps([self.kind, self.owner, self.child, self.runtime], separators=(',', ':'))

    def workspace_parent(self):
        if self.kind == 'workspace_draft':
            return self
        if self.kind in ('side', 'subagent') and self.owner.startswith('['):
            try:
                parent = ScopeKey(*json.loads(self.owner))
            except (TypeError, ValueError):
                return None
            if (parent.kind == 'workspace_draft' and parent.runtime == self.runtime
                    and isinstance(parent.owner, str) and isinstance(parent.child, str)):
                return parent
        return None

    @classmethod
    def session(cls, record, kind='session', child=''):
        if not record.id or record.id.startswith('pending-'):
            return None
        return cls(kind, record.id, child, 'external_pi' if record.external_pi else 'builtin')

    @classmethod
    def for_workspace(cls, controller, path, draft_id, runtime='builtin'):
        remote = controller._remote_project_for_workspace(path) or {}
        return cls.workspace(controller._project_workspace_key(path), draft_id, runtime,
                             remote.get('environment', ''), remote.get('remotePath', ''))

    @classmethod
    def workspace(cls, identity, draft_id, runtime='builtin', environment='', remote_path=''):
        owner = json.dumps([identity, environment, remote_path], separators=(',', ':'))
        return cls('workspace_draft', owner, draft_id, runtime)


@dataclass(frozen=True, slots=True)
class DraftAttachment:
    """Small, JSON-safe attachment reference kept with an editor draft."""

    id: str = ''
    kind: str = ''
    source: str = 'local'
    path: str = ''
    name: str = ''
    size: int = 0
    mtime_ns: str = ''
    mime: str = ''
    environment: str = ''
    remote_path: str = ''


@dataclass(frozen=True, slots=True)
class DraftSnapshot:
    """Persistable composer state.  Qt objects and image bytes are excluded."""

    text: str = ''
    attachments: tuple = ()
    cursor_position: int = 0
    selection_start: int = 0
    selection_end: int = 0
    composer_scroll_y: float = 0.0
    updated_at: int = 0
    revision: int = 0

    def as_dict(self):
        return {
            'version': 1,
            'text': self.text,
            'attachments': [dict(item) if isinstance(item, Mapping) else item for item in self.attachments],
            'cursorPosition': self.cursor_position,
            'selectionStart': self.selection_start,
            'selectionEnd': self.selection_end,
            'composerScrollY': self.composer_scroll_y,
            'updatedAt': self.updated_at,
            'revision': self.revision,
        }


@dataclass(frozen=True, slots=True)
class DraftSubmission:
    scope: ScopeKey
    revision: int
    request_id: str = ''
    attachment_ids: tuple[str, ...] = ()
    text: str = ''
    attachments: tuple = ()
    prompt: str = ''


@dataclass(frozen=True, slots=True)
class ViewportState:
    follow_tail: bool = True
    anchor_entry_id: str = ''
    anchor_segment: int = 0
    row: int = -1
    offset: float = 0.0
    source_id: str = ''
    body_revision: int = -1
    row_offset: int = 0
    row_count: int = 0
    live_revision: int = 0
    updated_ms: int = 0


@dataclass(frozen=True, slots=True)
class RestoreDecision:
    mode: Literal['tail', 'exact_row', 'entry_anchor', 'await_history']
    row: int = -1


def capture(model, index, offset, follow):
    snapshot = model.snapshot
    if follow or index < 0:
        return ViewportState()
    if snapshot and index < snapshot.count:
        return ViewportState(False, row=index, offset=offset, source_id=str(snapshot.database),
                             body_revision=snapshot.body_revision, row_offset=snapshot.row_offset,
                             row_count=snapshot.count)
    entry, segment = model.live_anchor(index)
    return ViewportState(False, entry, segment, index, offset, row_count=model.rowCount())


def resolve_viewport(state, model, *, live=False, located=None):
    if not state or state.follow_tail or state.row < 0:
        return RestoreDecision('tail')
    snapshot = model.snapshot
    if snapshot and state.anchor_entry_id and not state.source_id:
        if located and located[0] == state.anchor_entry_id and located[1] >= 0:
            row = located[1] + state.anchor_segment
            if row < snapshot.count:
                return RestoreDecision('entry_anchor', row)
        if snapshot.partial:
            return RestoreDecision('await_history')
    elif snapshot and state.source_id:
        if (state.source_id == str(snapshot.database) and state.body_revision >= 0
                and state.body_revision == snapshot.body_revision
                and state.row_offset == snapshot.row_offset and state.row < snapshot.count
                and state.row_count == snapshot.count and not snapshot.active_compactions):
            return RestoreDecision('exact_row', state.row)
        if snapshot.partial:
            return RestoreDecision('await_history')
    elif state.anchor_entry_id and not snapshot:
        row = model.row_for_entry(state.anchor_entry_id)
        if row >= 0:
            row += state.anchor_segment
            if model.live_anchor(row) == (state.anchor_entry_id, state.anchor_segment):
                return RestoreDecision('entry_anchor', row)
    elif live and not snapshot and state.row < model.rowCount():
        return RestoreDecision('exact_row', state.row)
    return RestoreDecision('tail')
