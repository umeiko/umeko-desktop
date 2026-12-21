"""Render a Morning Briefing video with locally installed Umeko voices."""

from contextlib import suppress
from datetime import date
from html import escape
import json
import os
import shutil
import subprocess
import wave
from pathlib import Path
from string import Template
from tempfile import TemporaryDirectory, TemporaryFile
from time import monotonic

from PySide6.QtCore import Qt
from PySide6.QtGui import QImage, QImageReader
from umeko_provider_sdk import request_scope

from .local_provider_deployment import PROVIDERS
from .multimodal_settings import provider_models, speech_voices
from .pi_runtime import node_environment, node_executable
from .windows_job import assign_subprocess


MAX_SEGMENTS = 20
MAX_CAPTION = 140
SAMPLE_RATE = 24000
FPS = 25


def local_video_tools():
    candidates = [os.environ.get('HYPERFRAMES_BROWSER_PATH'), os.environ.get('PUPPETEER_EXECUTABLE_PATH')]
    for key in ('ProgramFiles', 'ProgramFiles(x86)', 'LOCALAPPDATA'):
        if root := os.environ.get(key):
            candidates.extend((Path(root) / 'Google/Chrome/Application/chrome.exe',
                               Path(root) / 'Microsoft/Edge/Application/msedge.exe'))
    browser = next((str(p) for p in candidates if p and Path(p).is_absolute() and Path(p).is_file()), None)
    return {'ffmpeg': shutil.which('ffmpeg'), 'ffprobe': shutil.which('ffprobe'),
            'browser': browser or shutil.which('chrome') or shutil.which('msedge')}


def narrators(data):
    """Offer registered local voices without changing app-wide TTS settings."""
    current = data.get('multimodal', {}).get('speech', {})
    choices = []
    for provider in data.get('providers', []):
        spec = PROVIDERS.get(provider.get('localCapability'))
        if not spec or spec.kind != 'speech' or provider.get('api') != 'plugin' or provider.get('pluginId') != spec.plugin:
            continue
        catalog = speech_voices(provider)
        for model in provider_models(provider, 'speech'):
            for row in catalog.get(model, []):
                voice = row['id']
                key = json.dumps([provider['id'], model, voice], separators=(',', ':'))
                selected = (provider['id'], model, voice) == (
                    current.get('providerId'), current.get('model'), current.get('voice'))
                choices.append({**row, 'key': key, 'providerId': provider['id'],
                                'providerName': provider['name'], 'model': model, 'default': selected,
                                'capability': provider['localCapability']})
    return sorted(choices, key=lambda row: not row['default'])


def read_script(path):
    if path.resolve(strict=True) != path or not path.is_file() or path.stat().st_size > 64 * 1024:
        raise ValueError('Invalid briefing video script')
    data = json.loads(path.read_text(encoding='utf-8-sig'))
    if not isinstance(data, dict):
        raise ValueError('The briefing video script must be an object')
    rows = data.get('segments')
    if not isinstance(rows, list) or not 1 <= len(rows) <= MAX_SEGMENTS:
        raise ValueError(f'The briefing video script needs 1–{MAX_SEGMENTS} segments')

    def text(row, key, limit):
        value = row.get(key)
        if not isinstance(value, str) or not (value := ' '.join(value.split())) or len(value) > limit:
            raise ValueError(f'Invalid briefing video {key} (maximum {limit} characters)')
        return value

    segments = []
    for row in rows:
        if not isinstance(row, dict):
            raise ValueError('Invalid briefing video segment')
        image = row.get('image', '')
        segments.append((text(row, 'headline', 100), text(row, 'caption', MAX_CAPTION),
                         image if isinstance(image, str) and len(image) < 512 else ''))
    return segments


def _cover(workspace, relative):
    if not relative or Path(relative).is_absolute() or '..' in Path(relative).parts:
        return QImage()
    base = workspace / 'briefing_media'
    try:
        path = (workspace / relative).resolve(strict=True)
        if base.resolve() != base or not path.is_relative_to(base) or path.stat().st_size > 12 * 1024**2:
            return QImage()
    except (OSError, ValueError, RuntimeError):
        return QImage()
    reader = QImageReader(str(path))
    if bytes(reader.format()).lower() not in (b'png', b'jpg', b'jpeg', b'webp'):
        return QImage()
    size = reader.size()
    if not size.isValid() or size.width() * size.height() > 20_000_000:
        return QImage()
    reader.setScaledSize(size.scaled(900, 600, Qt.KeepAspectRatio))
    reader.setAutoTransform(True)
    return reader.read()


def _run(command, directory, cancelled, timeout, *, env=None):
    if cancelled.is_set():
        raise InterruptedError('Briefing video cancelled')
    flags = getattr(subprocess, 'CREATE_NO_WINDOW', 0)
    # The offline launcher spawns Node, Chromium and FFmpeg. Never wait on a
    # pipe inherited by those processes after the launcher has exited.
    with TemporaryFile() as output, TemporaryFile() as errors, subprocess.Popen(
            command, cwd=directory, stdin=subprocess.DEVNULL, stdout=output, stderr=errors,
            env=env, creationflags=flags) as child:
        assign_subprocess(child)
        deadline = monotonic() + timeout
        try:
            while child.poll() is None:
                if cancelled.wait(.15):
                    raise InterruptedError('Briefing video cancelled')
                if monotonic() >= deadline:
                    raise TimeoutError(f'{Path(command[0]).name} timed out')
            if child.returncode:
                errors.seek(max(0, errors.tell() - 600))
                detail = errors.read().decode('utf-8', 'replace').strip()
                raise ValueError(detail[-220:] or f'{Path(command[0]).name} exited with {child.returncode}')
            output.seek(0)
            return output.read()
        finally:
            if child.poll() is None:
                if os.name == 'nt':
                    taskkill = Path(os.environ['SystemRoot']) / 'System32/taskkill.exe'
                    with suppress(OSError, subprocess.TimeoutExpired):
                        subprocess.run([str(taskkill), '/PID', str(child.pid), '/T', '/F'], timeout=5,
                                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=flags)
                child.kill()


def _write_project(stage, template, workspace, scenes, language, launcher):
    assets = stage / 'assets'
    shutil.copyfile(Path(launcher).parents[1] / 'vendor/gsap.min.js', assets / 'gsap.min.js')
    # No model-supplied markup, executable files, remote URLs or file paths
    # enter the project. Even local covers are decoded and re-encoded.
    clips = []
    start = 0
    for index, ((headline, caption, image), frames) in enumerate(scenes, 1):
        cover = _cover(workspace, image)
        picture = ''
        if not cover.isNull() and cover.save(str(assets / f'{index}.png')):
            picture = f'<img src="assets/{index}.png" alt="">'
        clips.append(
            f'<section id="scene-{index}" class="clip" data-start="{start / FPS:.2f}" '
            f'data-duration="{frames / FPS:.2f}" data-track-index="1">'
            f'<div class="story"><div class="index">{index:02} <span>/ {len(scenes):02}</span></div>'
            f'<h1>{escape(headline)}</h1></div>'
            f'<div class="art">{picture}</div>'
            f'<div class="caption"><p>{escape(caption)}</p></div></section>')
        start += frames
    duration = start / FPS
    page = Template(template.read_text(encoding='utf-8')).substitute(
        lang=language, duration=f'{duration:.2f}', fps=FPS, date=date.today().strftime('%Y.%m.%d'),
        scenes='\n'.join(clips))
    (stage / 'index.html').write_text(page, encoding='utf-8')
    return duration


def _render_project(stage, package, tools, duration, cancelled):
    env = node_environment()
    env.pop('HYPERFRAMES_OFFLINE_RUNTIME_DIR', None)
    env.update(HYPERFRAMES_OFFLINE_CACHE_DIR=package['cacheDir'], HYPERFRAMES_NO_TELEMETRY='1',
               HYPERFRAMES_BROWSER_PATH=tools['browser'], PUPPETEER_EXECUTABLE_PATH=tools['browser'])
    _run([node_executable(), package['launcher'], 'render', '--quality', 'looks', '--workers', '2',
          '--fps', str(FPS), '--no-best-effort', '--quiet', '--output', 'briefing.mp4'],
         stage, cancelled, max(300, duration * 12), env=env)
    probe = _run([tools['ffprobe'], '-v', 'error', '-show_entries', 'stream=codec_type,duration',
                  '-of', 'json', 'briefing.mp4'], stage, cancelled, 15)
    streams = json.loads(probe).get('streams', [])
    for kind in ('video', 'audio'):
        if not any(s.get('codec_type') == kind and abs(float(s.get('duration', 0)) - duration) < .15 for s in streams):
            raise ValueError(f'HyperFrames returned a missing or incomplete {kind} track')


def render_video(script, destination, workspace, tools, synthesize, cancelled, *, max_seconds, language,
                 prepare, template, progress):
    if (not script.is_relative_to(workspace) or destination.parent != workspace / 'output'
            or destination.resolve() != destination or destination.exists()):
        raise ValueError('Invalid briefing video output')
    rows = read_script(script)
    if cancelled.is_set():
        raise InterruptedError('Briefing video cancelled')
    package = prepare()
    cache = Path(package['cacheDir'])
    cache.mkdir(parents=True, exist_ok=True)
    progress('speech')
    with TemporaryDirectory(dir=cache, prefix='briefing-') as draft:
        stage = Path(draft)
        (stage / 'assets').mkdir()
        scenes = []
        with wave.open(str(stage / 'assets/narration.wav'), 'wb') as track, request_scope(cancelled):
            track.setparams((1, 2, SAMPLE_RATE, 0, 'NONE', ''))
            samples = 0
            samples_per_frame = SAMPLE_RATE // FPS
            for row in rows:
                if cancelled.is_set():
                    raise InterruptedError('Briefing video cancelled')
                if samples >= max_seconds * SAMPLE_RATE:
                    break
                media = synthesize(row[1])
                if not isinstance(media, bytes) or not 0 < len(media) <= 16 * 1024**2:
                    raise ValueError('The Umeko voice returned invalid audio')
                (stage / 'clip.audio').write_bytes(media)
                pcm = _run([tools['ffmpeg'], '-v', 'error', '-nostdin', '-protocol_whitelist', 'file',
                            '-i', 'clip.audio', '-t', '46', '-vn', '-ac', '1', '-ar', str(SAMPLE_RATE),
                            '-f', 's16le', '-'], stage, cancelled, 45)
                if not 0 < len(pcm) <= 45 * SAMPLE_RATE * 2 or len(pcm) % 2:
                    raise ValueError('The Umeko narration clip is empty or longer than 45 seconds')
                # Round each scene to a video frame and pad its audio by the same amount.
                frames = (len(pcm) // 2 + samples_per_frame - 1) // samples_per_frame
                length = frames * samples_per_frame
                if samples + length > max_seconds * SAMPLE_RATE:
                    break  # Keep both the spoken sentence and its caption intact.
                samples += length
                track.writeframes(pcm.ljust(length * 2, b'\0'))
                scenes.append((row, frames))
        if not scenes:
            raise ValueError('No complete narration segment fits the selected duration')
        progress('render')
        duration = _write_project(stage, template, workspace, scenes, language, package['launcher'])
        _render_project(stage, package, tools, duration, cancelled)
        if cancelled.is_set():
            raise InterruptedError('Briefing video cancelled')
        # The managed cache and workspace may be on different drives.
        if destination.parent.resolve(strict=True) != destination.parent or destination.exists():
            raise ValueError('The briefing video output path changed')
        with TemporaryDirectory(dir=destination.parent, prefix='.export-') as export:
            temp = Path(export) / 'video.tmp'
            shutil.copyfile(stage / 'briefing.mp4', temp)
            if cancelled.is_set():
                raise InterruptedError('Briefing video cancelled')
            os.replace(temp, destination)
    return destination
