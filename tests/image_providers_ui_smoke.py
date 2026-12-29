"""Real settings and Pi image_gen through native and custom protocols on loopback."""
import base64
import io
import json
import os
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]; sys.path.insert(0, str(ROOT))
temp = tempfile.TemporaryDirectory(prefix='umeko-image-settings-'); base = Path(temp.name)
os.environ.update(UMEKO_DATA_DIR=str(base/'profile'), PI_CODING_AGENT_DIR=str(base/'agent'), UMEKO_LANGUAGE='zh')
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen'); os.environ.setdefault('QT_QUICK_BACKEND', 'software')
from PySide6.QtCore import QObject, QMetaObject, Q_ARG, Qt
from PySide6.QtTest import QTest
from PIL import Image
from app.storage import Store
from main import create_application

PNG = base64.b64decode('iVBORw0KGgoAAAANSUhEUgAAAUAAAAC0CAIAAABqhmJGAAACJ0lEQVR4nO3TQQ0AIBDAsDOKHUSgFg98yJImFbDPZp0NRM33AuCZgSHMwBBmYAgzMIQZGMIMDGEGhjADQ5iBIczAEGZgCDMwhBkYwgwMYQaGMANDmIEhzMAQZmAIMzCEGRjCDAxhBoYwA0OYgSHMwBBmYAgzMIQZGMIMDGEGhjADQ5iBIczAEGZgCDMwhBkYwgwMYQaGMANDmIEhzMAQZmAIMzCEGRjCDAxhBoYwA0OYgSHMwBBmYAgzMIQZGMIMDGEGhjADQ5iBIczAEGZgCDMwhBkYwgwMYQaGMANDmIEhzMAQZmAIMzCEGRjCDAxhBoYwA0OYgSHMwBBmYAgzMIQZGMIMDGEGhjADQ5iBIczAEGZgCDMwhBkYwgwMYQaGMANDmIEhzMAQZmAIMzCEGRjCDAxhBoYwA0OYgSHMwBBmYAgzMIQZGMIMDGEGhjADQ5iBIczAEGZgCDMwhBkYwgwMYQaGMANDmIEhzMAQZmAIMzCEGRjCDAxhBoYwA0OYgSHMwBBmYAgzMIQZGMIMDGEGhjADQ5iBIczAEGZgCDMwhBkYwgwMYQaGMANDmIEhzMAQZmAIMzCEGRjCDAxhBoYwA0OYgSHMwBBmYAgzMIQZGMIMDGEGhjADQ5iBIczAEGZgCDMwhBkYwgwMYQaGMANDmIEhzMAQZmAIMzCEGRjCDAxhBoYwA0OYgSHMwBBmYAgzMIQZGMIMDGEGhjADQ5iBIczAEHYBQnrwk3UEUloAAAAASUVORK5CYII=')
calls = []; chat_requests = []
PROVIDER_GUIDE = '主体写在首行\n第二行写光线'
TOOL_GUIDE = '主体写在首行\n使用自然光与横向构图'
class Handler(BaseHTTPRequestHandler):
    def log_message(self, *_): pass
    def reply(self, value, mime='application/json'):
        raw = value if isinstance(value, bytes) else json.dumps(value).encode()
        self.send_response(200); self.send_header('Content-Type', mime)
        self.send_header('Content-Length', str(len(raw))); self.end_headers(); self.wfile.write(raw)
    def do_GET(self):
        if self.path.endswith('/models'): return self.reply({'data': []})
        calls.append((self.path, dict(self.headers), None)); self.reply(PNG, 'image/png')
    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        if self.path.endswith('/chat/completions'):
            chat_requests.append(body)
            done = any(m['role'] == 'tool' and m.get('tool_call_id') == 'image-call' for m in body['messages'])
            guide_seen = any(m['role'] == 'tool' and m.get('tool_call_id') == 'image-guide' for m in body['messages'])
            guide_configured = any('On the first use of this provider in the conversation, call image_gen' in str(m['content'])
                                   for m in body['messages'] if m['role'] == 'system')
            read_guide = guide_configured and not guide_seen
            call = None if done else {'id': 'image-guide' if read_guide else 'image-call', 'type': 'function',
                'function': {'name': 'image_gen', 'arguments': json.dumps({} if read_guide else {
                    'prompt': 'A small orange cat in natural light' if guide_seen else 'A small orange cat',
                    'output_filename': 'generated.png'})}}
            message = {'role': 'assistant', 'content': 'Done.' if done else None}
            if call: message['tool_calls'] = [call]
            return self.reply({'id': 'fixture', 'model': 'text-fixture', 'choices': [{'index': 0, 'message': message, 'finish_reason': 'stop' if done else 'tool_calls'}], 'usage': {'prompt_tokens': 10, 'completion_tokens': 10}})
        calls.append((self.path, dict(self.headers), body))
        url = f'http://127.0.0.1:{self.server.server_port}/result.png'
        if self.path.endswith(':generateContent'):
            # The tool asked for generated.png but the native endpoint chose JPEG.
            buf = io.BytesIO()
            Image.new('RGB', (896, 1200), 'orange').save(buf, 'JPEG')
            inline = {'mimeType': 'image/jpeg', 'data': base64.b64encode(buf.getvalue()).decode()}
            self.reply({'candidates': [{'content': {'parts': [{'inlineData': inline}]}}]})
        elif 'multimodal-generation' in self.path:
            self.reply({'output': {'choices': [{'message': {'content': [{'image': url}]}}]}})
        else:
            self.reply({'data': [{'url': url}]})

server = ThreadingHTTPServer(('127.0.0.1', 0), Handler); server.daemon_threads = True
worker = threading.Thread(target=server.serve_forever, daemon=True); worker.start()
work = base/'work'; work.mkdir()
seed = Store(); seed.data['agent'].update(agentDir=str(base/'agent'), autoCompaction=False)
seed.data['workspace'] = str(work); seed.data['desktop']['webDisplay'] = 'external'
seed.data['providers'] = [{'id': 'chat', 'name': 'Local chat', 'api': 'openai', 'baseUrl': f'http://127.0.0.1:{server.server_port}/v1', 'key': 'fixture-chat-key',
    'models': [{'upstream': 'text-fixture', 'alias': 'text-fixture', 'vision': False, 'visionAuto': False,
                'reasoningLevels': [], 'reasoningLevelsAuto': False, 'reasoningFormat': 'openai', 'reasoningFormatAuto': False}]}]
seed.data.update(selectedProvider='chat', selectedModel='text-fixture'); seed.save()
seed.data['sessionMeta'] = {f'history-{i}': {'draft': 'Preserved draft '+str(i), 'viewport': {'index': i, 'offset': 24}} for i in range(1000)}
seed.save()
app = engine = b = None
output = ROOT/'build/image-providers-ui'; output.mkdir(parents=True, exist_ok=True)
try:
    with patch('app.controller.Controller.loadNativeIndex', lambda self: None):
        app, engine, b = create_application()
        # Keep scheduled pet greetings out of the fixture's model requests.
        b.desktopPlugins.pet.configure({'soulHooksEnabled': False}, persist=False)
    window = engine.rootObjects()[0]; window.resize(1250, 1000)
    warnings = []; engine.warnings.connect(lambda rows: warnings.extend(row.toString() for row in rows))
    def find(name):
        pending = [window.contentItem()]
        while pending:
            item = pending.pop()
            if item.objectName() == name: return item
            pending.extend(item.childItems())
        return window.findChild(QObject, name)
    def wait(check, label):
        deadline = time.monotonic()+45
        while not check():
            assert time.monotonic() < deadline, label+' '+str(warnings)+' '+b.toolStatus
            QTest.qWait(20)
    def click(name):
        item = find(name); assert item is not None and item.isVisible() and item.isEnabled(), name
        ancestor = item.parentItem()
        while ancestor is not None:
            scroll_y = ancestor.property('contentY')
            if scroll_y is not None:
                y = item.mapToItem(ancestor, item.boundingRect().center()).y()
                if not 0 <= y < ancestor.height():
                    ancestor.setProperty('contentY', max(0, min(scroll_y + y - ancestor.height() / 2,
                                                              ancestor.property('contentHeight') - ancestor.height())))
            ancestor = ancestor.parentItem()
        QTest.qWait(80); window.grabWindow()
        QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, item.mapToScene(item.boundingRect().center()).toPoint()); QTest.qWait(80)
    def open_image_settings():
        window.setProperty('page', 'settings'); window.setProperty('settingsTab', 13); QTest.qWait(100)
        wait(lambda: find('multimodalSettings') is not None and find('multimodalSettings').isVisible(), 'Multimodal settings did not load')
        detail = find('imageGenerationSettings')
        if detail is None or not detail.isVisible():
            click('multimodalCategory_image')

    def open_providers():
        open_image_settings()
        click('addGenerationProvider')
        wait(lambda: find('imageProvider_qwen-image').isVisible(), 'Provider picker did not open')

    def select_default(provider, model=None):
        card = find('imageGenerationSettings')
        choices = card.property('choices').toVariant()
        index = next(i for i, row in enumerate(choices)
                     if row['providerId'] == provider['id'] and (model is None or row['model'] == model))
        picker = find('imageGenerationModel')
        assert QMetaObject.invokeMethod(picker, 'activated', Q_ARG(int, index))
        QTest.qWait(60)

    open_providers()
    for preset_id, name in [('gemini-image', 'Gemini · Nano Banana'), ('volcengine-image', '火山方舟'), ('qwen-image', '阿里云百炼')]:
        assert find('imageProviderName_'+preset_id).property('text') == name
        wait(lambda: find('imageProviderLogo_'+preset_id).property('progress') == 1., 'Platform logo did not load')
    window.grabWindow().save(str(output/'providers-zh.png'))
    for index, (preset_id, path) in enumerate([
        ('gemini-image', '/api/models/gemini-3.1-flash-lite-image:generateContent'),
        ('qwen-image', '/api/services/aigc/multimodal-generation/generation'),
        ('volcengine-image', '/api/images/generations'), ('openai-image', '/api/images/generations')
    ]):
        if index:
            open_providers()
        click('imageProvider_'+preset_id)
        key = find('imageProviderKey'); assert key.property('text') == ''
        link = find('imageProviderKeyLink').property('targetUrl')
        if preset_id == 'openai-image':
            assert not find('imageProviderKeyLink').isVisible()
            find('imageProviderCustomName').setProperty('text', 'My image service')
            find('imageProviderCustomUrl').setProperty('text', f'http://127.0.0.1:{server.server_port}/api')
            for model in ('custom-image', 'custom-second'):
                find('newGenerationModel').setProperty('text', model)
                click('addGenerationModel')
        else:
            domain = {'gemini-image': 'aistudio.google.com', 'qwen-image': 'bailian.console.aliyun.com',
                      'volcengine-image': 'ark.volcengine.com'}[preset_id]
            assert link.startswith('https://' + domain + '/')
        window.grabWindow().save(str(output/(preset_id+'-key.png')))
        key.setProperty('text', 'fixture-image-key')
        assert key.property('displayText') != 'fixture-image-key'
        if preset_id == 'qwen-image':
            find('imageProviderPromptInstructions').setProperty('text', PROVIDER_GUIDE)
        old_selection = dict(b.multimodalPreferences['image'])
        click('saveImageProvider')
        wait(lambda: not find('imageProviderDialog').property('visible'), 'Saving did not close the dialog')
        assert b.multimodalPreferences['image'] == old_selection
        provider = next(p for p in b.store.data['providers'] if p.get('presetId') == preset_id)
        select_default(provider, 'gemini-3.1-flash-lite-image' if preset_id == 'gemini-image' else None)
        selection = b.multimodalPreferences['image']
        assert selection['providerId'] == provider['id'] and find('imageGenerationModel').property('currentIndex') > 0
        if preset_id == 'qwen-image':
            field = find('imageToolPromptInstructions')
            assert field.property('text') == PROVIDER_GUIDE
            field.setProperty('text', TOOL_GUIDE)
            click('saveImageToolPromptInstructions')
            provider = b.gateway.provider(provider['id'])
            assert provider['imagePromptInstructions'] == TOOL_GUIDE
            window.grabWindow().save(str(output/'image-prompt-instructions.png'))
        assert provider['id'] not in {row['providerID'] for row in b.gateway.models()}
        assert find('imageGenerationQuality').isVisible() == (preset_id == 'openai-image')
        if preset_id != 'openai-image':
            models = provider['imageModels']
            assert len(models) == (4 if preset_id == 'qwen-image' else 6), models
            if preset_id == 'volcengine-image':
                card = find('imageGenerationSettings')
                select_default(provider, 'doubao-seedream-4-5-251128')
                assert not find('imageGenerationCount').property('readOnly')
                assert card.property('formats').toVariant() == ['', 'jpeg']
                select_default(provider, selection['model'])
                assert find('imageGenerationCount').property('readOnly')
            click('imageGenerationModel')
            window.grabWindow().save(str(output/(preset_id+'-models.png')))
            QTest.keyClick(window, Qt.Key_Escape); QTest.qWait(80)
        # Loopback endpoint override is test-only; the UI saves official defaults.
        provider['baseUrl'] = f'http://127.0.0.1:{server.server_port}/api'; b.store.save()
        approvals = []
        def approve():
            if b.pendingApproval:
                approvals.append(dict(b.pendingApproval)); b.respondApproval(True)
        b.approvalChanged.connect(approve)
        window.setProperty('page', 'chat')
        if calls: b.newSession()
        assert b.send('Generate a small image with image_gen.')
        wait(lambda: not b.busy, 'Pi did not complete image generation')
        b.approvalChanged.disconnect(approve)
        assert not approvals, approvals
        native = [call for call in calls if call[2] is not None][-1]
        assert native[0] == path, calls
        if preset_id == 'gemini-image':
            assert len(calls) == 1 and native[1]['X-Goog-Api-Key'] == 'fixture-image-key'
            image_seed = native[2]['generationConfig']['seed']
            with Image.open(work/'generated.png') as saved:
                assert saved.format == 'PNG' and saved.size == (896, 1200)
                saved.verify()
        else:
            assert native[1]['Authorization'] == 'Bearer fixture-image-key'
            image_seed = native[2].get('parameters', native[2])['seed']
        assert type(image_seed) is int and 0 <= image_seed < 2**31
        assert any('seed' in tool['function']['parameters']['properties']
                   for tool in chat_requests[-1]['tools'] if tool['function']['name'] == 'image_gen')
        assert any(str(image_seed) in str(m['content']) for m in chat_requests[-1]['messages']
                   if m['role'] == 'tool' and m.get('tool_call_id') == 'image-call')
        if preset_id == 'qwen-image':
            assert native[2]['input']['messages'][0]['content'][0]['text'] == 'A small orange cat in natural light'
            guides = [m['content'] for body in chat_requests for m in body['messages']
                      if m['role'] == 'tool' and m.get('tool_call_id') == 'image-guide']
            assert any('使用自然光与横向构图' in json.dumps(content, ensure_ascii=False) for content in guides)
        if preset_id == 'openai-image':
            assert native[2] == {'model': 'custom-image', 'prompt': 'A small orange cat', 'n': 1,
                                  'output_format': 'png', 'seed': image_seed}
        assert 'Authorization' not in calls[-1][1]
        wait(lambda: find('chatboxImage_image-call_0') is not None and find('chatboxImage_image-call_0').property('loaded'), 'Generated image did not load in chat')
        assert find('chatboxCard_image-call_0').isVisible()
        assert (work/'generated.png').is_file()
        assert all('fixture-image-key' not in json.dumps(body) for body in chat_requests)
        assert all(base64.b64encode(PNG).decode() not in json.dumps(body) for body in chat_requests)
        window.grabWindow().save(str(output/(preset_id+'-chat.png')))

    # Existing custom accounts can be edited independently and never refill keys.
    custom_id = b.store.data['multimodal']['image']['providerId']
    open_image_settings(); click('editGenerationProvider_'+custom_id)
    assert find('imageProviderKey').property('text') == ''
    assert find('imageProviderCustomName').property('text') == 'My image service'
    assert b.gateway.provider(custom_id)['imageModels'] == ['custom-image', 'custom-second']
    for language, scale in [('zh', 1.), ('en', 2.)]:
        b.setLanguage(language); b.setFontScale(scale); QTest.qWait(200)
        viewport = find('imageProviderScroll')
        for name in ['imageProviderCustomName', 'imageProviderCustomUrl', 'newGenerationModel', 'imageProviderKey', 'saveImageProvider']:
            item = find(name); position = item.mapToItem(viewport, item.boundingRect().topLeft())
            assert position.x() >= -.5 and position.x()+item.width() <= viewport.width()+.5, (language, name)
        window.grabWindow().save(str(output/('custom-'+language+'.png')))
    b.setLanguage('zh'); b.setFontScale(1.); QTest.qWait(100)
    find('imageProviderCustomName').setProperty('text', 'Renamed image service')
    click('removeGenerationModel_0')
    click('saveImageProvider')
    assert b.gateway.provider(custom_id)['imageModels'] == ['custom-second']
    assert not b.multimodalPreferences['image']['providerId']
    assert b.gateway.provider(custom_id)['name'] == 'Renamed image service'
    open_image_settings(); click('editGenerationProvider_'+custom_id); click('removeImageProvider')
    assert b.gateway.provider(custom_id) is None
    qwen_id = next(p['id'] for p in b.imageProviders if p['presetId'] == 'qwen-image')
    click('editGenerationProvider_'+qwen_id)
    assert find('imageProviderKey').property('text') == ''
    assert find('imageProviderPromptInstructions').property('text') == TOOL_GUIDE
    for language, scale in [('zh', 1.), ('en', 2.)]:
        b.setLanguage(language); b.setFontScale(scale); QTest.qWait(200)
        viewport = find('imageProviderScroll')
        for name in ['imageProviderKey', 'imageProviderKeyLink', 'saveImageProvider', 'closeImageProviderDialog']:
            item = find(name); position = item.mapToItem(viewport, item.boundingRect().topLeft())
            assert position.x() >= -.5 and position.x()+item.width() <= viewport.width()+.5, (language, name, position.x(), item.width(), viewport.width())
        window.grabWindow().save(str(output/('key-'+language+'.png')))
    b.setLanguage('zh'); b.setFontScale(1.)
    click('removeImageProvider')
    assert all(p['presetId'] != 'qwen-image' for p in b.imageProviders)
    assert not b.store.data['multimodal']['image']['providerId']
    ark_id = next(p['id'] for p in b.imageProviders if p['presetId'] == 'volcengine-image')
    click('editGenerationProvider_'+ark_id); click('removeImageProvider')
    gemini_id = next(p['id'] for p in b.imageProviders if p['presetId'] == 'gemini-image')
    click('editGenerationProvider_'+gemini_id); click('removeImageProvider')
    assert not b.imageProviders and not b.store.data['multimodal']['image']['providerId']
    assert b.store.data['sessionMeta']['history-999']['draft'] == 'Preserved draft 999'
    assert not warnings, '\n'.join(warnings)
    print('IMAGE_PROVIDERS_UI_OK: platform logos, separate model catalog, native and custom accounts, hidden keys, draft preservation, bilingual scaling, single-request JPEG to PNG export and all four image transports into chat')
finally:
    if b: b.close()
    if engine:
        import shiboken6
        shiboken6.delete(engine)
    server.shutdown(); server.server_close(); worker.join(); temp.cleanup()
