"""Render a Morning Briefing video with locally installed Umeko voices."""

from contextlib import suppress
from dataclasses import dataclass, field
from datetime import date
from hashlib import sha256
from html import escape
import json
import os
import re
import shutil
import subprocess
import wave
from pathlib import Path
from string import Template
from tempfile import TemporaryDirectory, TemporaryFile
from time import monotonic
from urllib.parse import urlsplit

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QImage, QImageReader
from PySide6.QtNetwork import QLocalServer
from umeko_provider_sdk import request_scope

from . import briefing_speech as speech
from .local_provider_deployment import PROVIDERS
from .multimodal_settings import IRODORI_CAPABILITY, is_irodori_provider, provider_models, speech_voices
from .pi_runtime import node_environment, node_executable
from .windows_job import assign_subprocess


MAX_SEGMENTS = 20
MAX_CAPTION = 140
SAMPLE_RATE = 24000
FPS = 25
# Leave the last syllable room to finish, both for ASR and between scenes.
SPEECH_TAIL = bytes(2 * SAMPLE_RATE * 240 // 1000)


class VideoSession(QLocalServer):
    """A client observes a job. Losing a client must never cancel the job."""

    def __init__(self, parent, session, dispatch):
        super().__init__(parent)
        self._dispatch = dispatch
        self.setSocketOptions(QLocalServer.UserAccessOption)
        self.newConnection.connect(self._accept)
        if not self.listen(f'umeko-video-{session}'):
            self.deleteLater()
            raise OSError(self.errorString())

    def _accept(self):
        client = self.nextPendingConnection()
        client.setReadBufferSize(4096)
        client.disconnected.connect(client.deleteLater)
        QTimer.singleShot(5000, client, client.abort)

        def read():
            if not client.canReadLine():
                return
            client.readyRead.disconnect(read)
            try:
                data = json.loads(bytes(client.readLine()))
                if not self.isListening() or not isinstance(data, dict):
                    raise ValueError('Invalid video command')
                result = self._dispatch(data)
            except (OSError, ValueError, KeyError, TypeError, RuntimeError) as error:
                result = {'status': 'failed', 'message': str(error)[:400]}
            # Do not close a Windows named pipe until the client has received the line.
            client.write((json.dumps(result, ensure_ascii=False) + '\n').encode())

        client.readyRead.connect(read)
        read()


def local_video_tools(managed=None):
    candidates = [os.environ.get('HYPERFRAMES_BROWSER_PATH'), os.environ.get('PUPPETEER_EXECUTABLE_PATH')]
    for key in ('ProgramFiles', 'ProgramFiles(x86)', 'LOCALAPPDATA'):
        if root := os.environ.get(key):
            candidates.extend((Path(root) / 'Google/Chrome/Application/chrome.exe',
                               Path(root) / 'Microsoft/Edge/Application/msedge.exe'))
    browser = next((str(p) for p in candidates if p and Path(p).is_absolute() and Path(p).is_file()), None)
    # Keep the two executables together. A partial installation cannot render and verify a video.
    pair = ('ffmpeg', 'ffprobe')
    if managed and all(managed.get(key) and Path(managed[key]).is_file() for key in pair):
        tools = {key: managed[key] for key in pair}
    else:
        tools = {key: shutil.which(key) for key in pair}
    return {**tools, 'browser': browser or shutil.which('chrome') or shutil.which('msedge')}


def narrators(data, *, backend=None):
    """Offer registered local voices without changing app-wide TTS settings."""
    current = data.get('multimodal', {}).get('speech', {})
    choices = []
    for provider in data.get('providers', []):
        external = is_irodori_provider(provider)
        capability = IRODORI_CAPABILITY if external else provider.get('localCapability')
        spec = PROVIDERS.get(capability)
        if not spec or spec.kind != 'speech' or (not external and provider.get('pluginId') != spec.plugin):
            continue
        if provider.get('api') not in ('plugin', 'speech'):
            continue
        models = provider_models(provider, 'speech')
        if external:
            from .irodori_tts import (IRODORI_MODEL_MAP, inspect_model_dir, is_irodori_config_ready,
                                      normalize_irodori_config)
            cfg = normalize_irodori_config(provider.get('irodori'))
            discovered = None
            if cfg['deployMode'] != 'url':
                server = getattr(getattr(backend, 'irodoriTts', None), 'server', None)
                discovered = inspect_model_dir(
                    cfg['modelDir'], cfg['binaryPath'],
                    profile=getattr(getattr(backend, 'store', None), 'directory', None),
                    root=getattr(getattr(backend, 'localCapabilities', None), 'root', None),
                    catalog=getattr(server, 'asset_catalog', None))
                models = [model for model in models if (spec := IRODORI_MODEL_MAP.get(model))
                          and discovered.get(spec['language'] + spec['flow'].title())]
            if not is_irodori_config_ready(cfg, discovered):
                continue
        catalog = speech_voices(provider)
        for model in models:
            for row in catalog.get(model, []):
                voice = row['id']
                key = json.dumps([provider['id'], model, voice], separators=(',', ':'))
                selected = (provider['id'], model, voice) == (
                    current.get('providerId'), current.get('model'), current.get('voice'))
                choices.append({**row, 'key': key, 'providerId': provider['id'],
                                'providerName': provider['name'], 'model': model, 'default': selected,
                                'capability': capability})
    return sorted(choices, key=lambda row: not row['default'])


@dataclass(frozen=True)
class Segment:
    headline: str
    caption: str
    images: tuple[str, ...] = ()
    focus: str = ''
    source: str = ''
    contain: bool = False
    spoken: str = ''


def read_script(path):
    if path.resolve(strict=True) != path or not path.is_file() or path.stat().st_size > 64 * 1024:
        raise ValueError('Invalid briefing video script')
    data = json.loads(path.read_text(encoding='utf-8-sig'))
    if not isinstance(data, dict):
        raise ValueError('The briefing video script must be an object')
    rows = data.get('segments')
    if not isinstance(rows, list) or not 1 <= len(rows) <= MAX_SEGMENTS:
        raise ValueError(f'The briefing video script needs 1–{MAX_SEGMENTS} segments')

    def text(row, index, key, limit):
        value = row.get(key)
        if not isinstance(value, str) or not (value := ' '.join(value.split())) or len(value) > limit:
            raise ValueError(f'Segment {index}: {key} must be nonempty text of at most {limit} characters')
        return value

    segments = []
    for index, row in enumerate(rows, 1):
        if not isinstance(row, dict):
            raise ValueError(f'Segment {index} must be an object with headline and caption')
        headline = text(row, index, 'headline', 100)
        focus = row.get('focus')
        focus = ' '.join(focus.split()) if isinstance(focus, str) else ''
        source = ''
        if isinstance(row.get('url'), str):
            with suppress(ValueError):
                url = urlsplit(row['url'])
                if url.scheme in ('https', 'http') and url.hostname:
                    source = url.hostname.removeprefix('www.')[:60]
        paths = row.get('images')
        paths = [row.get('image'), *(paths if isinstance(paths, list) else [])]
        images = tuple(dict.fromkeys(p for p in paths if isinstance(p, str) and 0 < len(p) < 512))[:3]
        spoken = text(row, index, 'spoken', 280) if 'spoken' in row else ''
        segments.append(Segment(headline, text(row, index, 'caption', MAX_CAPTION), images,
                                focus if len(focus) <= 48 and focus != headline else '', source,
                                row.get('fit') == 'contain', spoken))
    return segments, data.get('music')


def _media_file(workspace, relative, limit):
    if (not isinstance(relative, str) or not 0 < len(relative) < 512 or ':' in relative
            or Path(relative).anchor or '..' in Path(relative).parts):
        return None
    base = workspace / 'briefing_media'
    try:
        path = (workspace / relative).resolve(strict=True)
        if (base.resolve() == base and path.is_relative_to(base) and path.is_file()
                and 0 < path.stat().st_size <= limit):
            return path
    except (OSError, ValueError, RuntimeError):
        pass
    return None


def _cover(workspace, relative):
    path = _media_file(workspace, relative, 12 * 1024**2)
    if not path:
        return QImage()
    reader = QImageReader(str(path))
    if bytes(reader.format()).lower() not in (b'png', b'jpg', b'jpeg', b'webp'):
        return QImage()
    size = reader.size()
    if not size.isValid() or size.width() * size.height() > 20_000_000:
        return QImage()
    if size.width() > 1500 or size.height() > 1000:
        reader.setScaledSize(size.scaled(1500, 1000, Qt.KeepAspectRatio))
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


def encoder_versions(tools, cancelled):
    """Confirm both CLIs actually start before spending time on a video script."""
    versions = {}
    for name in ('ffmpeg', 'ffprobe'):
        executable = Path(tools[name])
        output = _run([str(executable), '-version'], executable.parent, cancelled, 10)
        fields = output.split(None, 3)
        if len(fields) < 3 or fields[:2] != [name.encode(), b'version']:
            raise ValueError(f'Could not verify the installed {name} executable')
        versions[name] = fields[2][:80].decode('ascii', 'replace')
    return versions


def _captions(text, frames):
    """Prefer clause boundaries. The voice provider gives a duration, not word timestamps."""
    units = sum(1 if c.isascii() else 2 for c in text)
    count = min((units + 55) // 56, max(1, round(frames / (1.5 * FPS))))
    clauses = [m.end() for m in re.finditer(r'[，、；。！？]|[,;.!?]\s+', text)]
    words = [m.end() for m in re.finditer(r'\s+|[\u3040-\u9fff](?![，、；。！？])', text)]
    start = 0
    while count > 1:
        width = (len(text) - start) / count
        target = start + width
        cut = None
        for choices in (clauses, words):
            nearby = [i for i in choices if abs(i - target) < width * .45]
            if nearby:
                cut = min(nearby, key=lambda i: abs(i - target))
                break
        if cut is None:
            break
        yield text[start:cut]
        start, count = cut, count - 1
    yield text[start:]


def _write_project(stage, template, workspace, scenes, language, launcher, *, cancelled=None):
    assets = stage / 'assets'
    shutil.copyfile(Path(launcher).parents[1] / 'vendor/gsap.min.js', assets / 'gsap.min.js')
    # No model-supplied markup, executable files, remote URLs or file paths
    # enter the project. Even local covers are decoded and re-encoded.
    clips, missing, used = [], [], {}
    start = 0
    for index, (row, frames) in enumerate(scenes, 1):
        photos = []
        for image in row.images:
            if cancelled and cancelled.is_set():
                raise InterruptedError('Briefing video cancelled')
            if image not in used:
                cover = _cover(workspace, image)
                filename = f'{len(used) + 1}.png'
                if cover.isNull() or not cover.save(str(assets / filename)):
                    continue
                used[image] = (filename, cover.width() / cover.height())
            photos.append(used[image])
            if len(photos) >= max(1, frames // (2 * FPS)):
                break
        if photos:
            layout = ('lead', 'paper', 'reverse', 'ink')[(index - 1) % 4]
            if layout == 'lead' and (row.contain or min(ratio for _, ratio in photos) < 1.3):
                layout = 'ink'
            visual = ''
            for filename, ratio in photos:
                framed = row.contain or ratio < .8 or (ratio > 2.2 and layout != 'lead')
                kind = 'shot framed' if framed else 'shot'
                visual += f'<div class="{kind}"><img src="assets/{filename}" alt=""></div>'
        else:
            missing.append(index)
            layout = 'graphic'
            visual = f'<div class="orbit"><i></i><i></i><i></i></div><strong>{index:02}</strong>'
        focus = f'<div class="focus">{escape(row.focus)}</div>' if row.focus else ''
        captions = ''.join(f'<p>{escape(part)}</p>' for part in _captions(row.caption, frames))
        clips.append(
            f'<section id="scene-{index}" class="clip {layout}" data-start="{start / FPS:.2f}" '
            f'data-duration="{frames / FPS:.2f}" data-track-index="1">'
            f'<div class="art">{visual}</div>'
            f'<div class="story"><div class="index">{index:02} <span>/ {len(scenes):02}</span></div>'
            f'<h1>{escape(row.headline)}</h1>{focus}</div>'
            f'<div class="source">{escape(row.source)}</div>'
            f'<div class="caption">{captions}</div></section>')
        start += frames
    duration = start / FPS
    page = Template(template.read_text(encoding='utf-8')).substitute(
        lang=language, duration=f'{duration:.2f}', fps=FPS, date=date.today().strftime('%Y.%m.%d'),
        scenes='\n'.join(clips))
    (stage / 'index.html').write_text(page, encoding='utf-8')
    return duration, {'illustratedSegments': len(scenes) - len(missing), 'uniqueImages': len(used),
                      'missingSegments': missing}


def _mix_music(stage, workspace, music, ffmpeg, duration, cancelled):
    """Mix a local selection from the Skill. Preserve the original track on any failure."""
    path = _media_file(workspace, music.get('path') if isinstance(music, dict) else music, 96 * 1024**2)
    if not path or path.suffix.lower() not in ('.wav', '.mp3', '.ogg', '.opus', '.flac', '.m4a'):
        return {'status': 'skipped', 'reason': 'Missing or unsupported audio under briefing_media/'}
    fade = min(1.2, duration / 3)
    # The narration is the clock. A sidechain lowers the bed only during speech.
    graph = (
        '[0:a:0]aresample=48000,asplit=2[voice][key];'
        f'[1:a:0]atrim=duration={duration:.2f},asetpts=PTS-STARTPTS,'
        'loudnorm=I=-26:LRA=9:TP=-4,aresample=48000,'
        f'afade=t=in:d={min(.45, fade):.3f},afade=t=out:st={duration-fade:.3f}:d={fade:.3f}[bed];'
        '[bed][key]sidechaincompress=threshold=0.025:ratio=5:attack=20:release=420[ducked];'
        '[voice][ducked]amix=inputs=2:duration=first:normalize=0,alimiter=limit=0.94:level=0:latency=1[out]'
    )
    try:
        # Never feed a script-provided URL, playlist or command line to the decoder.
        shutil.copyfile(path, stage / 'music.audio')
        _run([ffmpeg, '-v', 'error', '-nostdin', '-i', 'assets/narration.wav',
              '-protocol_whitelist', 'file', '-format_whitelist', 'wav,mp3,ogg,flac,mov',
              '-stream_loop', '-1', '-i', 'music.audio', '-filter_complex', graph, '-map', '[out]',
              '-t', f'{duration:.2f}', '-ar', '48000', '-ac', '2', '-c:a', 'pcm_s16le', 'mixed.wav'],
             stage, cancelled, max(30, duration))
        with wave.open(str(stage / 'mixed.wav'), 'rb') as track:
            if abs(track.getnframes() / track.getframerate() - duration) > 1 / FPS:
                raise ValueError('Incomplete mix')
        if cancelled.is_set():
            raise InterruptedError('Briefing video cancelled')
        os.replace(stage / 'mixed.wav', stage / 'assets/narration.wav')
    except InterruptedError:
        raise
    except (OSError, ValueError, EOFError, wave.Error):
        return {'status': 'skipped', 'reason': 'Music mix failed. Kept the original narration.'}
    return {'status': 'mixed', 'file': path.name}


def _render_project(stage, package, tools, duration, cancelled):
    env = node_environment()
    # HyperFrames itself spawns ffmpeg/ffprobe by name. Scope discovery to this child process.
    bins = dict.fromkeys(str(Path(tools[key]).parent) for key in ('ffmpeg', 'ffprobe')
                         if Path(tools[key]).is_absolute())
    env['PATH'] = os.pathsep.join(filter(None, [*bins, env.get('PATH')]))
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


def _decode_voice(media, stage, tools, index, cancelled):
    if not isinstance(media, bytes) or not 0 < len(media) <= 16 * 1024**2:
        raise ValueError('The Umeko voice returned invalid audio')
    (stage / 'clip.audio').write_bytes(media)
    pcm = _run([tools['ffmpeg'], '-v', 'error', '-nostdin', '-protocol_whitelist', 'file',
                '-i', 'clip.audio', '-t', '46', '-vn', '-ac', '1', '-ar', str(SAMPLE_RATE),
                '-f', 's16le', '-'], stage, cancelled, 45)
    if not 0 < len(pcm) <= 45 * SAMPLE_RATE * 2 or len(pcm) % 2:
        raise ValueError(f'Segment {index}: narration is empty or longer than 45 seconds')
    return pcm


@dataclass
class BroadcastCheck:
    """Collect optional, local listening notes without making editorial decisions."""
    engine: str | None = None
    models: str | None = None
    retries: int = 0
    warnings: list[dict] = field(default_factory=list)
    asr_segments: list[int] = field(default_factory=list)
    _asr_unavailable: bool = field(default=False, init=False)

    @property
    def mode(self):
        return 'local-asr' if self.engine and self.models else 'rate-only'

    def review(self, index, text, pcm, stage, cancelled):
        if cancelled.is_set():
            raise InterruptedError('Briefing video cancelled')
        duration = len(pcm) / (2 * SAMPLE_RATE)
        rate = speech.syllables(text) / duration
        if not 3.05 <= rate <= 5.6:
            self.warnings.append({'segment': index, 'kind': 'pace',
                                  'message': f'Unusual pace ({rate:.1f} syllables/s)'})
        if self.mode == 'rate-only' or self._asr_unavailable:
            return
        try:
            clip = stage / 'review.wav'
            with wave.open(str(clip), 'wb') as stream:
                stream.setparams((1, 2, SAMPLE_RATE, 0, 'NONE', ''))
                stream.writeframes(pcm + SPEECH_TAIL)
            raw = _run([self.engine, '--model-dir', self.models, 'transcribe', str(clip), '--json'],
                       stage, cancelled, 20).decode('utf-8').strip()
            result = json.loads(raw[raw.rfind('\n{') + 1:])
            if not isinstance(result, dict) or not isinstance(result.get('text'), str):
                raise ValueError('Invalid transcription')
            issue = speech.audit_issue(text, result['text'])
        except InterruptedError:
            raise
        except (OSError, ValueError, RuntimeError, ImportError, wave.Error, subprocess.SubprocessError):
            # A broken local engine should cost at most one timeout per render.
            # Never pass command output, paths or the raw transcript to the agent.
            self._asr_unavailable = True
            self.warnings.append({'segment': index, 'kind': 'asr-unavailable',
                                  'message': 'Local ASR unavailable from this segment onward.'})
            return
        self.asr_segments.append(index)
        if issue:
            self.warnings.append({'segment': index, 'kind': 'asr', 'message': f'ASR discrepancy ({issue})'})

    def report(self):
        return {'mode': 'local-asr' if self.asr_segments else 'rate-only',
                'retries': self.retries, 'advisory': True,
                'asrSegments': self.asr_segments, 'warnings': self.warnings}


def _narration_block(stage, tools, synthesize, caption, index, cancelled, cache, voice, *,
                     spoken='', broadcast=None):
    text = spoken or caption
    if broadcast:
        text = speech.pronunciation(speech.spoken_copy(text))
    # ASR availability does not change the audio. Review cached clips too so
    # a resumed edition keeps the same segment numbers in its listening notes.
    pcm = None
    if voice:
        key = [voice, caption, SAMPLE_RATE]
        if broadcast:
            key.extend([text, speech.SAMPLING, speech.NEWS_STYLE, speech.SEEDS,
                        speech.PAUSE_MS, len(SPEECH_TAIL)])
        elif spoken:
            key.append(spoken)
        digest = sha256(json.dumps(key).encode()).digest()
        target = cache / f'{index}.pcm'
        if (target.resolve() == target and target.is_file()
                and 32 < target.stat().st_size <= 32 + 45 * SAMPLE_RATE * 2):
            block = target.read_bytes()
            if block[:32] == digest and len(block) % 2 == 0:
                pcm = block[32:]
    cached = pcm is not None
    if not cached and not broadcast:
        pcm = _decode_voice(synthesize(text), stage, tools, index, cancelled)
    elif not cached:
        for attempt, seed in enumerate(speech.SEEDS):
            if cancelled.is_set():
                raise InterruptedError('Briefing video cancelled')
            if attempt:
                broadcast.retries += 1
            media = synthesize(text, seed=seed)
            pcm = speech.level_voice(_decode_voice(media, stage, tools, index, cancelled), SAMPLE_RATE, text=text)
            # Retry only unusable audio. Neither pace nor an ASR mismatch
            # tells us whether the narrator actually mispronounced a word.
            if len(pcm) >= 1.2 * SAMPLE_RATE * 2:
                break
        else:
            raise ValueError(f'Segment {index}: silent or truncated audio after {len(speech.SEEDS)} takes. '
                             'Check the narrator and keep the original story.')
    if broadcast:
        broadcast.review(index, text, pcm, stage, cancelled)
    if voice and not cached:
        with TemporaryDirectory(dir=cache) as tmp:
            clip = Path(tmp) / 'segment'
            clip.write_bytes(digest + pcm)
            os.replace(clip, target)
    return pcm


def render_video(script, destination, workspace, synthesize, cancelled, *, max_seconds, language,
                 prepare, template, progress, voice_key=None, broadcast=None):
    if (not script.is_relative_to(workspace) or destination.parent != workspace / 'output'
            or destination.resolve() != destination or destination.exists()):
        raise ValueError('Invalid briefing video output')
    rows, music = read_script(script)
    if cancelled.is_set():
        raise InterruptedError('Briefing video cancelled')
    progress('prepare')
    package, tools = prepare()
    if cancelled.is_set():
        raise InterruptedError('Briefing video cancelled')
    cache = Path(package['cacheDir'])
    cache.mkdir(parents=True, exist_ok=True)
    progress('speech')
    speech_cache = script.parent / '.narration'
    if voice_key:
        if speech_cache.resolve() != speech_cache:
            raise ValueError('Invalid narration cache')
        speech_cache.mkdir(exist_ok=True)
    with TemporaryDirectory(dir=cache, prefix='briefing-') as draft:
        stage = Path(draft)
        (stage / 'assets').mkdir()
        scenes = []
        with wave.open(str(stage / 'assets/narration.wav'), 'wb') as track, request_scope(cancelled):
            track.setparams((1, 2, SAMPLE_RATE, 0, 'NONE', ''))
            samples = 0
            samples_per_frame = SAMPLE_RATE // FPS
            for index, row in enumerate(rows, 1):
                if cancelled.is_set():
                    raise InterruptedError('Briefing video cancelled')
                pcm = _narration_block(stage, tools, synthesize, row.caption, index, cancelled,
                                       speech_cache, (voice_key, language) if voice_key else None,
                                       spoken=row.spoken, broadcast=broadcast)
                if broadcast:
                    pcm += SPEECH_TAIL
                # Round each scene to a video frame and pad its audio by the same amount.
                frames = (len(pcm) // 2 + samples_per_frame - 1) // samples_per_frame
                length = frames * samples_per_frame
                samples += length
                if samples > max_seconds * SAMPLE_RATE or (samples == max_seconds * SAMPLE_RATE and index < len(rows)):
                    raise ValueError(f'Segment {index} brings narration to {samples / SAMPLE_RATE:.1f}s '
                                     f'(limit {max_seconds}s). Shorten the script and render again.')
                track.writeframes(pcm.ljust(length * 2, b'\0'))
                scenes.append((row, frames))
        details = {}
        if music:
            progress('music')
            details['music'] = _mix_music(stage, workspace, music, tools['ffmpeg'], samples / SAMPLE_RATE, cancelled)
        progress('render')
        duration, coverage = _write_project(stage, template, workspace, scenes, language, package['launcher'],
                                            cancelled=cancelled)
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
    if voice_key and speech_cache.resolve() == speech_cache:
        for index in range(1, MAX_SEGMENTS + 1):
            with suppress(OSError):
                (speech_cache / f'{index}.pcm').unlink(missing_ok=True)
        with suppress(OSError):
            speech_cache.rmdir()
    if broadcast:
        details['speechCheck'] = broadcast.report()
    return {'path': str(destination), 'durationSeconds': duration, 'segments': len(scenes),
            'verifiedTracks': ['video', 'audio'], **coverage, **details}
