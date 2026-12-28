"""Real QML + Pi + loopback providers; no real accounts or user configuration."""
import json
import os
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
temp=tempfile.TemporaryDirectory(prefix='umeko-vision-ui-')
os.environ.update(UMEKO_DATA_DIR=str(Path(temp.name)/'profile'),UMEKO_LANGUAGE='zh',QT_QPA_PLATFORM='offscreen',QT_QUICK_BACKEND='software')
from PySide6.QtCore import QEventLoop,QObject,QTimer,Qt,QUrl
from PySide6.QtTest import QTest
from PySide6.QtGui import QImage
from tests.reasoning_stream_fixture import _LoopbackServer
from main import create_application

release=threading.Event();entered=threading.Event();requests=[]
VISION_MODEL='vision-upstream-model'
class Handler(BaseHTTPRequestHandler):
    def log_message(self,*args):pass
    def do_POST(self):
        body=json.loads(self.rfile.read(int(self.headers['Content-Length'])));requests.append(body)
        finish='stop'
        if body['model']==VISION_MODEL:
            entered.set();release.wait(20);delta={'content':'The image contains a blue square.'}
        elif body['messages'][-1]['role']=='user' and 'Describe the square' in json.dumps(body['messages'][-1]):
            delta={'role':'assistant','tool_calls':[{'index':0,'id':'inspect-square','type':'function','function':{
                'name':'analyze_image','arguments':json.dumps({'paths':[str(path.resolve())],'question':'Describe the square.'})}}]}
            finish='tool_calls'
        else:delta={'content':'Fixture reply.'}
        self.send_response(200);self.send_header('Content-Type','text/event-stream');self.end_headers()
        self.wfile.write(('data: '+json.dumps({'choices':[{'index':0,'delta':delta,'finish_reason':None}]})+'\n\ndata: '+json.dumps({'choices':[{'index':0,'delta':{},'finish_reason':finish}]})+'\n\ndata: [DONE]\n\n').encode());self.wfile.flush()

server=_LoopbackServer(('127.0.0.1',0),Handler)
thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
app=engine=b=None
out=ROOT/'build/auxiliary-vision-ui';out.mkdir(parents=True,exist_ok=True)
try:
    with patch('app.controller.Controller.loadNativeIndex',lambda self:None):
        app,engine,b=create_application()
    # Only count requests initiated by this chat. A new profile may have the
    # desktop pet's first daily greeting scheduled on the same provider.
    b.desktopPlugins.pet.configure({'soulEnabled':False})
    assert b.saveDesktopSettings('{"composerSuggestions":false}')
    window=engine.rootObjects()[0];window.setWidth(1250);window.setHeight(900)
    warnings=[];engine.warnings.connect(lambda rows:warnings.extend(row.toString() for row in rows))
    b.store.data['agent'].update(agentDir=str(Path(temp.name)/'agent'),safeMode=True,autoCompaction=False)
    b.store.data.update(providers=[{'id':'p','name':'Local vision fixture','api':'openai','baseUrl':f'http://127.0.0.1:{server.server_port}/v1','key':'',
        # Business-call counts exclude discovery by declaring fixture capabilities.
        'models':[{'upstream':VISION_MODEL if name=='eyes' else name,'alias':name,'vision':name=='eyes','visionAuto':False,'videoInput':name=='eyes','videoInputAuto':False,
                   'reasoningLevels':[],'reasoningLevelsAuto':False,
                   'reasoningFormat':'openai','reasoningFormatAuto':False} for name in ('text','eyes')]}],selectedProvider='p',selectedModel='text')
    b._view.provider='p';b._view.model='text';b.changed.emit()
    def find(name):
        stack=[window.contentItem()]
        while stack:
            item=stack.pop()
            if item.objectName()==name:return item
            stack.extend(item.childItems())
        return window.findChild(QObject,name)
    loop=QEventLoop()
    def wait(predicate,timeout=20):
        deadline=time.monotonic()+timeout
        while not predicate():
            assert time.monotonic()<deadline,'Timed out waiting for auxiliary vision UI'
            QTimer.singleShot(10,loop.quit);loop.exec()
    def click(item):
        window.grabWindow()
        QTest.mouseClick(window,Qt.LeftButton,Qt.NoModifier,item.mapToScene(item.boundingRect().center()).toPoint())
    window.setProperty('settingsTab',0);window.setProperty('page','settings')
    wait(lambda:find('settingsTab_13').isVisible())
    wait(lambda:find('settingsTab_13').mapToScene(find('settingsTab_13').boundingRect().topRight()).x() <= window.width())
    assert find('auxiliaryVisionModel') is None
    window.grabWindow().save(str(out/'settings-entry-zh.png'))
    click(find('settingsTab_13'))
    click(find('multimodalCategory_vision'))
    wait(lambda:find('auxiliaryVisionModel') is not None and find('auxiliaryVisionModel').isVisible())
    assert not find('apiProvidersSection').isVisible()
    assert not find('commonProvidersSection').isVisible()
    picker=find('auxiliaryVisionModel');click(picker);QTest.keyClick(window,Qt.Key_End);QTest.keyClick(window,Qt.Key_Return)
    wait(lambda:b.config['auxiliaryVision']['model']=='eyes')
    assert find('auxiliaryVisionAutomatic') is None
    assert 'autoAnalyze' not in b.config['auxiliaryVision']
    assert find('auxiliaryVisionTool') is None and find('auxiliaryVideoTool') is None
    assert find('auxiliaryVisionToolName').property('text')=='analyze_image'
    assert find('auxiliaryVideoToolName').property('text')=='analyze_video'
    video=find('auxiliaryVideoModel')
    click(video);QTest.keyClick(window,Qt.Key_End);QTest.keyClick(window,Qt.Key_Return)
    wait(lambda:b.auxiliaryVisionSettings['videoModel']=='eyes')
    from app.generation import multimodal_tools_config
    assert multimodal_tools_config(b.store.data)['video']['alias']=='eyes'
    click(video);QTest.keyClick(window,Qt.Key_Home);QTest.keyClick(window,Qt.Key_Return)
    wait(lambda:not b.auxiliaryVisionSettings['videoModel'])
    assert multimodal_tools_config(b.store.data)['video'] is None
    assert b.auxiliaryVisionSettings['model']=='eyes'
    window.grabWindow().save(str(out/'settings-zh.png'))
    click(find('backMultimodalSettings'));wait(lambda:find('multimodalCategory_vision').isVisible())
    click(find('settingsTab_0'));wait(lambda:find('apiProvidersSection').isVisible())
    click(find('settingsTab_13'));click(find('multimodalCategory_vision'))
    wait(lambda:find('auxiliaryVisionModel') is not None and find('auxiliaryVisionModel').isVisible())
    picker=find('auxiliaryVisionModel');tool=find('auxiliaryVisionToolName')
    wait(lambda:picker.property('currentIndex') == 1)
    assert picker.property('currentIndex') == 1
    b.setLanguage('en');b.setFontScale(2.)
    wait(lambda:picker.property('font').pixelSize() >= 24)
    wait(lambda:picker.property('currentIndex') == 1)
    window.grabWindow()
    window.grabWindow().save(str(out/'settings-en-200.png'))
    assert tool.mapToItem(find('auxiliaryVisionSettings'),tool.boundingRect().center()).x() < find('auxiliaryVisionSettings').width()
    b.setFontScale(1.);b.setLanguage('zh');window.setProperty('page','chat')
    path=Path(temp.name)/'square.png';image=QImage(32,32,QImage.Format_ARGB32);image.fill(0xff2244aa);assert image.save(str(path))
    assert b.addAttachments(json.dumps([QUrl.fromLocalFile(str(path)).toString()]))
    assert b.send('Describe the square')
    wait(entered.is_set)
    def vision_tools():
        return [tool for message in b._view.messages for tool in message.get('tools',[]) if tool.get('name')=='analyze_image']
    wait(lambda:len(vision_tools())==1 and vision_tools()[0]['state']=='running')
    tool_id=vision_tools()[0]['id']
    assert vision_tools()[0]['arguments']['model']==VISION_MODEL
    assert vision_tools()[0]['arguments']['provider']=='Local vision fixture'
    assert find('auxiliaryVisionStatus') is None
    wait(lambda:find('toolHistoryHeader') is not None)
    assert VISION_MODEL in find('toolHistorySummary').property('text'),'The collapsed tool card identifies the actual vision model'
    assert 'Local vision fixture' not in find('toolHistorySummary').property('text'),'Provider information belongs in expanded details'
    click(find('toolHistoryHeader'))
    wait(lambda:find('toggleToolDetail_'+tool_id).isVisible())
    click(find('toggleToolDetail_'+tool_id))
    wait(lambda:find('toolDetail_'+tool_id).isVisible())
    assert VISION_MODEL in find('toolDetail_'+tool_id).property('text')
    window.grabWindow().save(str(out/'analyzing.png'))
    release.set();wait(lambda:not b.busy)
    assert not b._view.failed,b._view.messages
    assert vision_tools()[0]['state']=='done'
    assert 'blue square' in vision_tools()[0]['result']
    window.grabWindow().save(str(out/'analyzed.png'))
    assert [row['model'] for row in requests] == ['text',VISION_MODEL,'text']
    assert not any(tool.get('arguments',{}).get('automatic') for tool in vision_tools())
    assert 'blue square' in json.dumps(requests[-1]['messages'])
    assert not any(block.get('type')=='image_url' for row in requests[-1]['messages'] if isinstance(row['content'],list) for block in row['content'])
    assert b.send('What is two plus two?')
    wait(lambda:not b.busy)
    assert [row['model'] for row in requests] == ['text',VISION_MODEL,'text','text']
    assert len(vision_tools())==1,'Browsing and follow-up turns must not create another analysis card'
    b.newSession()
    assert b.addAttachments(json.dumps([QUrl.fromLocalFile(str(path)).toString()]))
    assert b.send('Keep this attachment for an on-demand image tool')
    wait(lambda:not b.busy)
    assert not b._view.failed
    assert [row['model'] for row in requests] == ['text',VISION_MODEL,'text','text','text']
    assert 'square.png' in json.dumps(requests[-1]['messages'])
    assert not warnings,warnings
    def start_image_request():
        b.newSession()
        requests.clear()
        assert b.addAttachments(json.dumps([QUrl.fromLocalFile(str(path)).toString()]))
        assert b.send('Describe the square')
    assert b.saveAuxiliaryVision('{"providerId":"","model":""}')
    start_image_request()
    wait(lambda: b.pendingApproval.get('visionSetup') or not b.busy)
    assert b.busy and b.pendingApproval.get('visionSetup'), (b.pendingApproval,vision_tools())
    assert b.pendingApproval['detail']=='模型想要进行图像分析，但辅助视觉功能仍未开启，是否配置？'
    assert [r['model'] for r in requests]==['text']
    assert 'image_url' not in json.dumps(requests[0]['messages'])
    assert find('allowToolButton').property('text')=='是'
    assert find('denyToolButton').property('text')=='否'
    window.grabWindow().save(str(out/'vision-setup.png'))
    click(find('allowToolButton'))
    wait(lambda: window.property('page')=='settings' and find('auxiliaryVisionModel') is not None and find('auxiliaryVisionModel').isVisible())
    assert b.busy and not b.pendingApproval and len(requests)==1
    click(find('auxiliaryVisionModel'));QTest.keyClick(window,Qt.Key_End);QTest.keyClick(window,Qt.Key_Return)
    wait(lambda:not b.busy)
    assert [r['model'] for r in requests]==['text',VISION_MODEL,'text'],vision_tools()
    assert vision_tools()[0]['state']=='done'
    window.setProperty('page','chat')
    assert b.saveAuxiliaryVision('{"providerId":"","model":""}')
    for first in (True,False):
        start_image_request()
        wait(lambda:b.pendingApproval or not b.busy)
        if first:
            assert b.pendingApproval.get('visionSetup')
            click(find('denyToolButton'))
            wait(lambda:not b.busy)
        assert not b.pendingApproval
        assert [r['model'] for r in requests]==['text','text']
        assert vision_tools()[0]['state']=='error'
    assert not warnings,warnings
    pet=b.desktopPlugins.pet
    bus=b.desktopPlugins.global_agents
    pet.configure({'visible':True,'soulEnabled':False})
    identifier=pet.assistant.identifier
    assert identifier
    bus.switch_member_model(identifier,'text')
    record=bus.ensure(identifier)
    assert 'analyze_image' in bus.automatic_tools(identifier)
    requests.clear()
    assert b.saveAuxiliaryVision('{"providerId":"p","model":"eyes"}')
    assert 'visionSetupDeclined' not in b.store.data['ui']
    assert b.saveAuxiliaryVision('{"providerId":"","model":""}')
    assert pet.assistant.submit('Describe the square',identifier,[QUrl.fromLocalFile(str(path)).toString()])['ok']
    wait(lambda:b.pendingApproval or not record.busy)
    assert b.pendingApproval.get('visionSetup') and record.busy
    click(find('allowToolButton'))
    wait(lambda:window.property('page')=='settings' and find('auxiliaryVisionModel') is not None and find('auxiliaryVisionModel').isVisible())
    assert [r['model'] for r in requests]==['text']
    assert b.saveAuxiliaryVision('{"providerId":"p","model":"eyes"}')
    wait(lambda:not record.busy)
    window.setProperty('page','chat')
    assert [r['model'] for r in requests]==['text',VISION_MODEL,'text'],[r['model'] for r in requests]
    assert 'blue square' in json.dumps(requests[-1]['messages'])
    assert not any('image_url' in json.dumps(r['messages'][-1]) for r in requests if r['model']=='text')
    bus.switch_member_model(identifier,'eyes')
    record.provider='umeko'  # Old bindings can have only the internal provider placeholder.
    assert b.saveAuxiliaryVision('{"providerId":"","model":""}')
    assert 'analyze_image' not in bus.automatic_tools(identifier)
    requests.clear()
    assert pet.assistant.submit('这个很触动我',identifier,[QUrl.fromLocalFile(str(path)).toString()])['ok']
    wait(lambda:not record.busy)
    assert [r['model'] for r in requests]==[VISION_MODEL]
    assert 'image_url' in json.dumps(requests[0]['messages'][-1])
    assert not any(t['function']['name']=='analyze_image' for t in requests[0]['tools'])
    print('AUXILIARY_VISION_UI_OK: settings, English/200%, actual tool cards, model-driven vision, desktop chat native and auxiliary images')
finally:
    release.set()
    if b:b.close()
    if engine:
        import shiboken6
        shiboken6.delete(engine)
    server.shutdown();server.server_close();thread.join(5);temp.cleanup()
