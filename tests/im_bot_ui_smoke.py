"""Real QML → worker → Tencent API → Pi → reply, using offline HTTP and model fixtures."""
import json
import re
import os
from pathlib import Path
import shutil
import sys
import tempfile
from threading import Event
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
work = tempfile.TemporaryDirectory(prefix='umeko-imbot-ui-')
base = Path(work.name)
os.environ.update(UMEKO_DATA_DIR=str(base/'profile'), PI_CODING_AGENT_DIR=str(base/'agent'),
                  UMEKO_LANGUAGE='zh', QT_QPA_PLATFORM='offscreen', QT_QUICK_BACKEND='software')
from PySide6.QtCore import Qt, QObject, QUrl, Slot
from PySide6.QtGui import QDesktopServices
from PySide6.QtTest import QTest
from PySide6.QtQml import QQmlExpression, QQmlEngine
from app.storage import Store
from app.integration import Completion
from main import create_application

store = Store(base/'profile')
store.data.update(selectedProvider='internal', selectedModel='fixture', providers=[
    {'id':'internal', 'name':'Fixture', 'api':'internal', 'baseUrl':'', 'key':'',
     'models':[{'upstream':'fixture', 'alias':'fixture', 'vision':True, 'visionAuto':False}]}])
store.data['agent']['agentDir'] = str(base/'agent')
store.save()
app, engine, backend = create_application()
window = engine.rootObjects()[0]
manager = backend.desktopPlugins
out = ROOT/'build/im-bot-ui'
out.mkdir(exist_ok=True, parents=True)
warnings = []
engine.warnings.connect(lambda values: warnings.extend(x.toString() for x in values))
calls = []
desktop_calls = []
continue_work = Event()
return_poem = Event()
dispatch_steps = []
exposed = []
deliveries_at_call = []
delivery_log = manager.root/'state/im-bot/application/delivered'


class Fixture:
    ready = True

    def complete(self, model, messages, tools, max_tokens):
        last = messages[-1]
        tool_id = last.get('tool_call_id', '')
        if '请让普通会话写一首短诗并发给我。' in str(last):
            dispatch_steps.append('dispatch')
            return Completion(tool_calls=[{'id':'delegate-poem','name':'super_agent','arguments':{
                'action':'chat','targetId':target,'text':'请写一首短诗。'}}])
        if tool_id == 'delegate-poem':
            return Completion(tool_calls=[{'id':'progress-poem','name':'IM_reply','arguments':{
                'text':'正在写诗。','progress':True}}])
        if tool_id == 'progress-poem':
            return Completion('等待普通会话回传。')
        if 'Incoming message from' in str(last) and '请写一首短诗。' in str(last):
            assert not any(t.get('name',t.get('function',{}).get('name')) == 'IM_reply' for t in tools)
            request = re.search(r'Request ID: ([a-f0-9]{32})',str(last))[1]
            assert return_poem.wait(15)
            return Completion(tool_calls=[{'id':'poem-written','name':'super_agent','arguments':{
                'action':'reply','requestId':request,'result':'月落江心。'}}])
        if tool_id == 'poem-written':
            return Completion('已回传。')
        if 'Agent result [completed]' in str(last) and '月落江心。' in str(last):
            dispatch_steps.append('result')
            assert any(t.get('name',t.get('function',{}).get('name')) == 'IM_reply' for t in tools)
            return Completion(tool_calls=[{'id':'deliver-poem','name':'IM_reply','arguments':{'text':'月落江心。'}}])
        for channel in ('feishu', 'qqbot', 'custom'):
            if 'IM test ' + channel in str(messages[-1]):
                assert 'Desktop turn 1' in str(messages)
                assert 'private-app-secret' not in str(messages)
                return Completion(tool_calls=[{'id':'reply-' + channel, 'name':'IM_reply',
                                               'arguments':{'text':'Delivered ' + channel}}])
        if 'Desktop turn' in str(messages[-1]):
            desktop_calls.append((messages, tools))
            return Completion('Desktop result')
        calls.append(messages)
        exposed.append({tool.get('name', tool.get('function', {}).get('name')) for tool in tools})
        deliveries_at_call.append(len(delivery_log.read_text(encoding='utf-8').splitlines()) if delivery_log.exists() else 0)
        if len(calls) == 1:
            return Completion(tool_calls=[{'id':'im-first','name':'IM_reply','arguments':{'text':'我查一下。', 'progress':True}}])
        if len(calls) == 2:
            assert continue_work.wait(12)
            return Completion(tool_calls=[{'id':'im-list','name':'super_agent','arguments':{'action':'list'}}])
        if len(calls) == 3:
            return Completion(tool_calls=[{'id':'im-final','name':'IM_reply','arguments':{'text':'回复测试成功。'}}])
        if len(calls) == 4:
            return Completion(tool_calls=[{'id':'im-greeting','name':'IM_reply','arguments':{'text':'你好！'}}])
        if len(calls) == 5:
            files = sorted((base/'profile/global-agents/workspaces').glob('*/received-*/*'))
            return Completion(tool_calls=[{'id':'im-media','name':'IM_reply','arguments':{
                'items':[{'path':str(path)} for path in files]}}])
        return Completion('Private assistant text', thinking='private-thought')


def wait(check, message):
    for _ in range(700):
        QTest.qWait(30)
        if check():
            return
    window.grabWindow().save(str(out/'failure.png'))
    raise AssertionError((message, manager.page.get('error'), manager.status, warnings))


def find(name):
    # ListView delegates live under the visual content item, outside the QObject tree.
    if name.startswith('openDesktopPlugin_'):
        content = find('desktopPluginQuickList').property('contentItem')
        return next((item for item in content.childItems() if item.objectName() == name), None)
    return window.findChild(QObject, name)


def click(name):
    QTest.qWait(60)  # Settle layout changes after a tab switch or async state event.
    item = find(name)
    assert item and item.isVisible() and item.isEnabled(), name
    QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, item.mapToScene(item.boundingRect().center()).toPoint())
    QTest.qWait(100)


def screenshot(name, page='imBotPage'):
    QTest.qWait(180)
    item = find(page)
    pos = item.mapToScene(item.boundingRect().topLeft()).toPoint()
    image = window.grabWindow()
    ratio = image.devicePixelRatio()
    image.copy(round(pos.x()*ratio), round(pos.y()*ratio), round(item.width()*ratio),
               round(item.height()*ratio)).save(str(out/(name+'.png')))


try:
    window.resize(1470, 960)
    backend.adapter = backend.gateway.adapter = Fixture()
    # Replace fetch in an isolated copy of the worker only. The actual Widget
    # page uses the normal SDK, QML components and built-in paths.
    folder = base/'im-bot'
    shutil.copytree(manager.path('im-bot'), folder)
    # Replace sockets as well as fetch. Feed real transport decoders with
    # simulated platform events. No external account or network is used.
    (folder/'vendor/transport.cjs').write_text("""
const fs = require('node:fs');
function poll(name, receive) {
    let index = 0;
    return setInterval(() => {
        const path = name + '-' + index;
        if (!fs.existsSync(path)) return;
        receive(fs.readFileSync(path, 'utf8'), name + index++);
    }, 70);
}
exports.EventDispatcher = class { register(handlers) { return handlers; } };
exports.WSClient = class {
    constructor(opts) { this.opts = opts; }
    async start({eventDispatcher}) {
        this.opts.onReady();
        this.timer = poll('feishu', (text, message_id) => eventDispatcher['im.message.receive_v1']({
            message:{message_type:'text', chat_type:'p2p', message_id, content:JSON.stringify({text})},
            sender:{sender_type:'user', sender_id:{open_id:'feishu-user'}}
        }));
    }
    close() { clearInterval(this.timer); }
};
exports.WebSocket = class extends require('node:events') {
    constructor() {
        super();
        setImmediate(() => this.frame({op:10, d:{heartbeat_interval:60000}}));
    }
    frame(obj) { this.emit('message', Buffer.from(JSON.stringify(obj))); }
    send(value) {
        if (JSON.parse(value).op !== 2) return;
        this.frame({op:0, t:'READY', d:{session_id:'session'}});
        this.timer = poll('qqbot', (content, id) => this.frame({op:0, t:'C2C_MESSAGE_CREATE',
            d:{id, content, author:{user_openid:'qq-user'}}}));
    }
    terminate() { clearInterval(this.timer); this.emit('close', 1000); }
};
""", encoding='utf-8')
    bridge = folder/'scripts/bridge.mjs'
    bridge.write_text("""
import fs from 'node:fs';
import {encryptAesEcb, decryptAesEcb} from '../vendor/tencent/cdn/aes-ecb.js';
const key = Buffer.from('0123456789abcdef');
const media = id => ({encrypt_query_param:id,aes_key:key.toString('base64')});
const png = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAACAAAAAgCAIAAAD8GO2jAAAACXBIWXMAAA9hAAAPYQGoP6dpAAAAKElEQVRIie3NMQEAAAjDMMC/ZzDBvlRA01vZJvwHAAAAAAAAAAAAbx2jxAE/0VKtIwAAAABJRU5ErkJggg==', 'base64');
let ticket;
globalThis.fetch = async (url, options) => {
    const path = new URL(url).pathname.split('/').pop();
    const resp = value => new Response(JSON.stringify(value));
    if (path === 'getAppAccessToken') return resp({access_token:'fixture', expires_in:7200});
    if (path === 'gateway') return resp({url:'wss://fixture.qq.com'});
    if (path === 'internal') return resp({code:0, tenant_access_token:'fixture', expire:7200});
    if (path === 'messages') {
        const body = JSON.parse(options.body);
        if (body.receive_id === 'feishu-user') fs.writeFileSync('feishu-out', JSON.parse(body.content).text);
        else if (new URL(url).pathname === '/v2/users/qq-user/messages') fs.writeFileSync('qqbot-out', body.content);
        return resp({id:'sent', code:0, data:{message_id:'sent'}});
    }
    if (path === 'get_bot_qrcode') return resp({qrcode:'proof', qrcode_img_content:'https://example.org/fixture'});
    if (path === 'get_qrcode_status') {
        await new Promise(resolve => setTimeout(resolve, 1800));
        return resp({status:'confirmed', bot_token:'fixture-secret', ilink_user_id:'owner@im.wechat',
                     ilink_bot_id:'fixture@im.bot', baseurl:'https://ilinkai.weixin.qq.com'});
    }
    if (path === 'getupdates') {
        const text = {message_type:1, from_user_id:'owner@im.wechat', context_token:'secret-context',
                      message_id:'6000000000000000001', item_list:[{type:1,text_item:{text:'看看我的其他会话在干嘛'}}]};
        if (fs.existsSync('delegate')) {
            fs.unlinkSync('delegate');
            return resp({ret:0, msgs:[{...text,message_id:'6000000000000000004', context_token:'poem-context',
                item_list:[{type:1,text_item:{text:'请让普通会话写一首短诗并发给我。'}}]}], get_updates_buf:'ok'});
        }
        const greeting = {...text,message_id:'6000000000000000002',context_token:'next-context',
                          item_list:[{type:1,text_item:{text:'你好'}}]};
        const files = {...text,message_id:'6000000000000000003',context_token:'media-context',
                       item_list:[{type:2,image_item:{media:media('png')}},
                                  {type:4,file_item:{media:media('doc'),file_name:'报告.txt'}}]};
        return resp({ret:0,msgs:JSON.parse(options.body).get_updates_buf ? [] : [text, text, greeting, files],get_updates_buf:'ok'});
    }
    if (path === 'download') {
        const bytes = new URL(url).searchParams.get('encrypted_query_param') === 'png' ? png : Buffer.from('fixture');
        return new Response(encryptAesEcb(bytes,key));
    }
    if (path === 'getuploadurl') {
        ticket = JSON.parse(options.body);
        return resp({upload_param:'ticket'});
    }
    if (path === 'upload') {
        const bytes = decryptAesEcb(options.body, Buffer.from(ticket.aeskey,'hex'));
        const expected = ticket.media_type === 1 ? png : Buffer.from('fixture');
        if (!bytes.equals(expected)) throw new Error('Invalid upload');
        return new Response(null,{headers:{'x-encrypted-param':'success'}});
    }
    if (path === 'sendmessage') fs.appendFileSync('delivered', options.body+'\\n');
    return resp({ret:0});
};
""" + bridge.read_text(encoding='utf-8'), encoding='utf-8')
    assert not manager.enabled('im-bot')
    original = manager.path
    with patch.object(manager, 'path', lambda key: folder if key == 'im-bot' else original(key)):
        manager.setEnabled('im-bot', True)
        wait(lambda: manager.workers.get('im-bot', {}).get('ready'), 'worker')
    assert len(manager.sessionPlugins) > 1 and manager.sessionPlugins[-1]['id'] == 'im-bot'
    click('desktopPluginMenuButton')
    menu = find('desktopPluginSessionMenu')
    wait(lambda: menu.property('desiredOpen') and not menu.property('animating'), 'open Widget menu')
    listing = find('desktopPluginQuickList')
    listing.setProperty('contentY', listing.property('originY') + max(0, listing.property('contentHeight') - listing.height()))
    wait(lambda: find('openDesktopPlugin_im-bot'), 'messaging menu entry')
    entry = find('openDesktopPlugin_im-bot')
    assert entry.property('text') == '消息接入'
    screenshot('menu', 'desktopPluginQuickList')
    backend.setLanguage('en')
    wait(lambda: entry.property('text') == 'IMBot', 'English Widget name')
    backend.setLanguage('zh')
    click('openDesktopPlugin_im-bot')
    wait(lambda: find('imBotPage') and not find('imBotPage').property('waiting'), 'empty')
    screenshot('empty')
    click('imBotOpenAgents')
    wait(lambda: manager.page.get('id') == 'global-agents', 'open agents')
    agents = manager.global_agents
    agent = agents.handle('create', {'name': '工作助手'})['id']
    assert manager.openPage('im-bot')
    wait(lambda: find('imBotPage') and find('imBotPage').property('selected') == 0, 'select')
    screenshot('ready')
    agents.handle('send', {'id':agent, 'text':'Desktop turn 1'})
    main = agents.ensure(agent)
    wait(lambda: len(desktop_calls) == 1 and not main.busy and main.file, 'initial desktop turn')
    identity = main.process.processId(), main.id, main.file, main.workspace
    assert identity[0] and identity[1]
    click('imBotConnect')
    wait(lambda: find('imBotQr').isVisible(), 'scan')
    screenshot('qr')
    wait(lambda: find('imBotPage').property('online'), 'online')
    manager.closePage()
    assert manager.openPage('global-agents')
    wait(lambda: find('globalAgentsPage') and find('globalAgentsList').property('count') >= 1, 'global agent list')
    page = find('globalAgentsPage')
    def select(identifier):
        expr = QQmlExpression(QQmlEngine.contextForObject(page), page, 'openAgent('+json.dumps(identifier)+')')
        expr.evaluate()
        assert not expr.hasError(), expr.error().toString()
        wait(lambda: page.property('selected') == identifier, 'select global chat')
    select(agent)
    data = manager.root/'state/im-bot/application'
    timeline = agents.presentation
    def rows():
        return [timeline.displayMessage(i) for i in range(timeline.messageCount)]
    wait(lambda: len(calls) >= 2 and timeline.busy and '我查一下。' in str(rows()), 'live IM agent activity')
    assert agents.activity(agent)['busy']
    assert any(r.get('text') == '看看我的其他会话在干嘛' and r.get('imSource') == 'IM_weixin' for r in rows())
    assert rows()[0]['text'] == 'Desktop turn 1' and 'imSource' not in rows()[0]
    assert 'Desktop turn 1' in str(calls[0]) and 'Desktop result' in str(calls[0])
    assert '【IMBot' not in str(rows())
    assert agents.ensure(agent).messages
    assert not agents.im_channel.channels
    assert next(iter(agents.im_channel.active.values())).record is agents.ensure(agent)
    screenshot('timeline-live','globalAgentsPage')
    continue_work.set()
    wait(lambda: len(calls) >= 5 and not manager.global_agents.im_channel.active, 'IM_reply delivery')
    assert len(calls) == 5 and '看看我的其他会话在干嘛' in str(calls[0][-1])
    assert '来自用户 IM' in str(calls[0][-1]) and 'IM_reply' in str(calls[3][-1])
    assert any(m['role'] == 'system' and 'IM_reply' in str(m) and 'super_agent(action="list")' in str(m)
               for m in calls[0])
    assert all('IM_reply' in tools for tools in exposed)
    assert deliveries_at_call == [0,1,1,2,3], deliveries_at_call
    result = calls[2][-1]
    assert result['role'] == 'tool' and result['tool_call_id'] == 'im-list'
    assert 'targets' in str(result) and 'isSelf' in str(result) and '工作助手' in str(result)
    assert 'secret-context' not in str(calls) and 'next-context' not in str(calls)
    sent = [json.loads(line)['msg'] for line in delivery_log.read_text(encoding='utf-8').splitlines()]
    assert all(m['to_user_id'] == 'owner@im.wechat' for m in sent)
    assert [m['context_token'] for m in sent] == ['secret-context','secret-context','next-context','media-context','media-context']
    assert [m['item_list'][0]['text_item']['text'] for m in sent[:3]] == ['我查一下。','回复测试成功。','你好！']
    assert len({m['client_id'] for m in sent}) == 5
    assert '报告.txt' in str(calls[4][-1]) and 'image.png' in str(calls[4][-1])
    assert 'image_url' in str(calls[4][-1]), str(calls[4][-1])[:900]
    assert 'media-context' not in str(calls)
    assert {m['item_list'][0]['type'] for m in sent[3:]} == {2,4}
    assert not list(data.glob('incoming-*'))
    wait(lambda: not timeline.busy and '报告.txt' in str(rows()) and '回复测试成功。' in str(rows()), 'complete IM timeline')
    assert not agents.activity(agent)['busy']
    assert len([r for r in rows() if r['role']=='user']) == 4
    assert sum(t['name']=='IM_reply' for r in rows() for t in r.get('tools',[])) == 4
    assert any(step['kind']=='media' for r in rows() for step in r.get('activity',[]))
    assert 'secret-context' not in str(rows()) and 'private-token' not in str(rows())
    screenshot('timeline','globalAgentsPage')
    assert (main.process.processId(), main.id, main.file, main.workspace) == identity
    agents.handle('send', {'id':agent, 'text':'Desktop turn 2'})
    wait(lambda: len(desktop_calls) == 2 and not main.busy, 'return to desktop')
    assert (main.process.processId(), main.id, main.file, main.workspace) == identity
    for messages, tools in desktop_calls:
        assert not any(t.get('name', t.get('function', {}).get('name')) == 'IM_reply' for t in tools)
        assert not any('微信里唯一的回复方式' in str(m) for m in messages if m['role'] == 'system')
    assert '看看我的其他会话在干嘛' in str(desktop_calls[-1][0])
    assert '回复测试成功。' in str(desktop_calls[-1][0])
    assert len(delivery_log.read_text(encoding='utf-8').splitlines()) == 5
    assert not list((base/'profile/global-agents/im-channels').glob('*/sessions/*.jsonl'))
    select('')
    # Recover from the same native Pi transcript.
    agents.im_channel.stop_widget('im-bot')
    select(agent)
    wait(lambda: timeline.messageCount >= 10 and '回复测试成功。' in str(rows()), 'IM history after reopen')
    assert sum(r.get('imSource')=='IM_weixin' and r['role']=='user' for r in rows()) == 3
    screenshot('timeline-reopen','globalAgentsPage')
    # Let the first Pi generation end before the ordinary session replies.
    # The host must retain the original private route, not launch another chat.
    target = agents.identifier(backend._view)
    (data/'delegate').touch()
    wait(lambda: any(turn.waiting for turn in agents.im_channel.active.values()), 'waiting for ordinary session')
    wait(lambda: any((m.get('origin') or {}).get('name') == '工作助手' and m['text'] == '请写一首短诗。'
                     for m in backend.displayMessages), 'incoming Super Agent task bubble')
    return_poem.set()
    wait(lambda: dispatch_steps == ['dispatch', 'result'] and not agents.im_channel.active, 'late IM result')
    sent = [json.loads(line)['msg'] for line in delivery_log.read_text(encoding='utf-8').splitlines()]
    poem = [msg['item_list'][0]['text_item']['text'] for msg in sent if msg['context_token']=='poem-context']
    assert poem == ['正在写诗。', '月落江心。'], poem
    assert len(agents.requests) == 1
    assert (main.process.processId(), main.id, main.file, main.workspace) == identity
    wait(lambda: not backend._view.busy, 'ordinary session finished')
    def task_bubble_visible():
        items = [window.contentItem()]
        while items:
            item = items.pop()
            if (item.objectName().startswith('messageOrigin_') and item.isVisible()
                    and '工作助手' in item.property('text')):
                return True
            items.extend(item.childItems())
        return False
    wait(task_bubble_visible, 'visible task sender')
    QTest.qWait(280)
    window.grabWindow().save(str(out / 'delegation.png'))
    assert manager.openPage('file-tree')
    assert manager.openPage('im-bot')
    wait(lambda: find('imBotPage') and find('imBotPage').property('online'), 'reopen')
    screenshot('linked')
    # Share the same desktop chat with Feishu, QQ and a local API v1 adapter.
    adapter = base/'mailbox.mjs'
    shutil.copyfile(folder/'examples/mailbox.mjs', adapter)
    mailbox = base/'mailbox'
    bot = find('imBotPage')
    def choose_channel(channel):
        tab = next(child for child in find('imBotTabs').childItems() if child.objectName() == 'imBotTab_' + channel)
        QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, tab.mapToScene(tab.boundingRect().center()).toPoint())
        wait(lambda: bot.property('channel') == channel, 'tab ' + channel)
    class Browser(QObject):
        @Slot(QUrl)
        def open_url(self, url):
            opened.append(url.toString())

    browser = Browser()
    opened = []
    links = {'feishu': 'https://open.feishu.cn/app', 'qqbot': 'https://q.qq.com/qqbot/openclaw/index.html'}
    assert not find('imBotCredentialsLink').isVisible()
    for channel in ('feishu', 'qqbot', 'custom'):
        choose_channel(channel)
        assert bot.property('selected') == 0
        assert find('imBotCredentialsLink').isVisible() == (channel in links)
        if channel in links:
            QDesktopServices.setUrlHandler('https', browser, 'open_url')
            try:
                click('imBotCredentialsLink')
                assert opened == [links[channel]], opened
                opened.clear()
            finally:
                QDesktopServices.unsetUrlHandler('https')
        if channel == 'qqbot':
            logo = find('imBotChannelLogo')
            assert logo.isVisible() and logo.property('source').toString().endswith('/assets/qq.png')
            assert logo.property('paintedWidth') > 0
        assert not find('imBotConnect').isEnabled()
        screenshot(channel)
        if channel == 'custom':
            find('imBotPath').setProperty('text', adapter.as_uri())
        else:
            find('imBotAppId').setProperty('text', 'cli_0123456789abcdef' if channel == 'feishu' else '54321')
            find('imBotSecret').setProperty('text', 'private-app-secret')
        click('imBotConnect')
        wait(lambda: bot.property('pairing'), 'pair ' + channel)
        assert not find('imBotSecret').property('text')
        old_code = find('imBotCode').property('text')
        click('imBotNewCode')
        wait(lambda: old_code != find('imBotCode').property('text'), 'rotate pair code')
        code = find('imBotCode').property('text')
        assert len(code) == 10
        screenshot(channel + '-pair')
        entry = mailbox/'in.txt' if channel == 'custom' else data/(channel + '-0')
        entry.write_text(code, encoding='utf-8')
        wait(lambda: bot.property('online'), 'paired ' + channel)
    screenshot('multi-online')
    for channel in ('feishu', 'qqbot', 'custom'):
        choose_channel(channel)
        assert bot.property('online')
        entry = mailbox/'in.txt' if channel == 'custom' else data/(channel + '-1')
        entry.write_text('IM test ' + channel, encoding='utf-8')
        output = mailbox/'out.jsonl' if channel == 'custom' else data/(channel + '-out')
        wait(lambda: output.exists() and 'Delivered ' + channel in output.read_text(encoding='utf-8')
             and not agents.im_channel.active, 'delivery ' + channel)
        assert (main.process.processId(), main.id, main.file, main.workspace) == identity
    assert manager.openPage('global-agents')
    wait(lambda: find('globalAgentsPage'), 'global agent history')
    page = find('globalAgentsPage')
    select(agent)
    wait(lambda: all(any(row.get('imSource') == 'IM_' + key and row.get('text') == 'IM test ' + key
                         for row in rows()) for key in ('feishu', 'qqbot', 'custom')), 'multi-channel labels')
    screenshot('multi-timeline', 'globalAgentsPage')
    assert manager.openPage('im-bot')
    # The Widget Loader can still expose the previous tab while the reopened
    # page and its first status snapshot arrive. Wait for the actual contract.
    def reopened_weixin_online():
        page = find('imBotPage')
        return (page is not None and page.isVisible() and not page.property('waiting')
                and page.property('channel') == 'weixin' and page.property('online'))

    wait(reopened_weixin_online, 'reopened IMBot shows the online Weixin channel')
    bot = find('imBotPage')
    click('imBotConnect')
    wait(lambda: find('imBotPage').property('phase') == 'paused', 'pause')
    backend.setLanguage('en')
    backend.setFontScale(2)
    screenshot('paused-en-large')
    backend.setFontScale(1)
    QTest.qWait(100)
    click('imBotConnect')
    wait(lambda: find('imBotPage').property('online'), 'resume')
    click('imBotDisconnect')
    assert (data/'weixin.json').is_file()
    click('imBotDisconnect')
    wait(lambda: not (data/'weixin.json').exists(), 'disconnect')
    for channel in ('feishu', 'qqbot', 'custom'):
        choose_channel(channel)
        click('imBotConnect')
        wait(lambda: bot.property('phase') == 'paused', 'pause ' + channel)
        click('imBotConnect')
        wait(lambda: bot.property('online'), 'resume ' + channel)
        click('imBotDisconnect')
        assert (data/(channel + '.json')).is_file()
        click('imBotDisconnect')
        wait(lambda: bot.property('phase') == 'idle', 'disconnect ' + channel)
        assert not (data/(channel + '.json')).exists()
    screenshot('custom-en')
    assert not any('im-bot/' in text for text in warnings), warnings
    print('IMBot Widget: same desktop process and session, bidirectional context, mid-turn IM_reply, encrypted attachment round trip, tool-only delivery, duplicate suppression, navigation and pause passed')
finally:
    return_poem.set()
    continue_work.set()
    backend.close()
    window.close()
    engine.deleteLater()
    QTest.qWait(200)
    work.cleanup()
