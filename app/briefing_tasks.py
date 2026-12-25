"""Workspace-local state for resumable video briefings. Never persist credentials or executable paths."""

from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
from tempfile import NamedTemporaryFile
from uuid import uuid4

from .cowork_briefing import BRIEFING_VIDEO_LENGTHS, briefing_output_name


def _read(path):
    if path.resolve() != path or not path.is_file() or path.stat().st_size > 32 * 1024:
        raise ValueError('Video task not found. Check the edition ID and Morning Briefing workspace.')
    value = json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(value, dict):
        raise ValueError('Invalid video task')
    return value


def _write(path, data):
    with NamedTemporaryFile(dir=path.parent, delete=False, mode='w', encoding='utf-8') as stream:
        tmp = Path(stream.name)
        json.dump(data, stream, ensure_ascii=False)
    try:
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def _directory(workspace, request):
    if not isinstance(request, str) or not re.fullmatch('[a-f0-9]{32}', request):
        raise ValueError('Expected a video request ID')
    directory = workspace / '.requests' / request
    if directory.resolve() != directory:
        raise ValueError('Invalid video request directory')
    return directory


@dataclass
class VideoTask:
    owner: str
    directory: Path
    voice: str
    language: str
    length: str
    output: str
    result: dict

    @property
    def id(self):
        return self.directory.name

    @property
    def workspace(self):
        return self.directory.parent.parent

    @property
    def script(self):
        return self.directory / 'video-script.json'

    @property
    def destination(self):
        return self.workspace / 'output' / self.output

    @property
    def max_seconds(self):
        return BRIEFING_VIDEO_LENGTHS[self.length][1]

    @classmethod
    def create(cls, workspace, owner, voice, language, length, *, request=None, output=None, adopt=False):
        if language not in ('zh', 'en', 'ja') or length not in BRIEFING_VIDEO_LENGTHS:
            raise ValueError('Expected language zh/en/ja and length brief/standard/detailed')
        directory = _directory(workspace, request if request is not None else uuid4().hex)
        task = cls(owner, directory, voice, language, length, output or briefing_output_name('video_briefing'),
                   {'status': 'created'})
        if adopt and (task.script.resolve() != task.script or not task.script.is_file()):
            raise ValueError('No existing video-script.json for that edition')
        directory.mkdir(parents=True, exist_ok=True)
        if (directory / 'video-task.json').exists():
            raise ValueError('Edition already registered. Use status or resume with its ID.')
        task.save()
        return task

    @classmethod
    def load(cls, workspace, owner, request):
        if request is None:
            request = _read(workspace / '.requests' / 'latest-video.json').get('id')
        directory = _directory(workspace, request)
        data = _read(directory / 'video-task.json')
        if (data.get('owner') != owner or not isinstance(data.get('voice'), str)
                or data.get('language') not in ('zh', 'en', 'ja') or data.get('length') not in BRIEFING_VIDEO_LENGTHS
                or not isinstance(data.get('output'), str)
                or not re.fullmatch(r'Umeko-DAILY-\d{4}-\d{2}-\d{2}-Video-[a-f0-9]{6}\.mp4', data['output'])
                or not isinstance(data.get('result'), dict)):
            raise ValueError('Invalid video task or different Morning Briefing instance')
        task = cls(owner, directory, data['voice'], data['language'], data['length'], data['output'], data['result'])
        if task.result.get('status') in ('preparing', 'rendering'):
            # Live jobs are resolved from memory before reading disk. A leftover marker
            # means the previous desktop stopped before it recorded a terminal state.
            task.result = {'status': 'interrupted', 'operation': task.result['status']}
        if task.result.get('status') == 'completed':
            if task.destination.resolve() != task.destination or not task.destination.is_file():
                task.result = {'status': 'failed', 'message': 'The exported MP4 is missing. Resume to rebuild it.'}
            else:
                task.result['path'] = str(task.destination)
        return task

    def save(self):
        if _directory(self.workspace, self.id) != self.directory:
            raise ValueError('Invalid video task')
        _write(self.directory / 'video-task.json', {
            'owner': self.owner, 'voice': self.voice, 'language': self.language, 'length': self.length,
            'output': self.output, 'result': self.result,
        })
        _write(self.directory.parent / 'latest-video.json', {'id': self.id})

    def describe(self):
        return {**self.result, 'requestId': self.id, 'script': str(self.script), 'output': str(self.destination),
                'language': self.language, 'maxSeconds': self.max_seconds, 'voice': self.voice}
