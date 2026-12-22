"""Exercise the real submenu, six brand icons, optional alias and Key-only save."""
import os
import sys
import tempfile
from unittest.mock import patch
from pathlib import Path
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ.setdefault('UMEKO_LANGUAGE', 'zh')
os.environ['UMEKO_DATA_DIR'] = tempfile.mkdtemp(prefix='umeko-common-provider-ui-')
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
os.environ.setdefault('QT_QUICK_BACKEND', 'software')
from PySide6.QtCore import Qt, QObject, QUrl, Slot, QPointF
from PySide6.QtGui import QDesktopServices, QEnterEvent
from PySide6.QtTest import QTest, QSignalSpy
from main import create_application
app, engine, backend = create_application()
window = engine.rootObjects()[0]
warnings = []
engine.warnings.connect(lambda errors: warnings.extend(e.toString() for e in errors))
opened_urls = []
class LinkRecorder(QObject):
    @Slot(QUrl)
    def record(self, url): opened_urls.append(url.toString())
recorder = LinkRecorder()
QDesktopServices.setUrlHandler('https', recorder, 'record')
def find(name):
    stack = [window.contentItem()]
    while stack:
        item = stack.pop()
        if item.objectName() == name: return item
        stack.extend(item.childItems())
    raise AssertionError(name)
def click(name):
    QTest.qWait(70)
    item = find(name)
    # Focusing the inline editor can scroll Settings. After it collapses,
    # ensure the next real pointer click is inside the viewport on every OS.
    settings = find('settingsScroll').property('contentItem')
    if within(item, settings):
        settings.cancelFlick()
        position = item.mapToItem(settings, QPointF(0, 0))
        top = settings.property('contentY') + position.y() - settings.height() / 2 + item.height() / 2
        settings.setProperty('contentY', max(0, min(top, max(0, settings.property('contentHeight') - settings.height()))))
        QTest.qWait(70)
    # At large text sizes the choices scroll inside the popup.
    if name.startswith('commonProvider_'):
        scroll = find('commonProviderScroll')
        position = item.mapToItem(scroll, QPointF(0, 0))
        scroll.setProperty('contentY', max(0, min(scroll.property('contentY') + position.y() - 30,
                                                scroll.property('contentHeight') - scroll.height())))
        QTest.qWait(70)
    # ScrollView can still be fixing its content bounds after the editor
    # disappears. A press during that motion only stops the flick.
    previous = None
    stable = 0
    for _ in range(40):
        QTest.qWait(25)
        target = item.mapToScene(item.boundingRect().center()).toPoint()
        current = (target.x(), target.y(), item.width(), item.height())
        stable = stable + 1 if current == previous and not settings.property('moving') else 0
        previous = current
        if stable >= 4: break
    assert stable >= 4, (name, 'Click target did not settle', previous)
    # Closing an offscreen popup does not synthesize window re-entry for
    # QtTest. Match the enter-before-move sequence of the native UI tests.
    app.sendEvent(window, QEnterEvent(QPointF(target), QPointF(target), QPointF(window.mapToGlobal(target))))
    QTest.mouseMove(window, target)
    QTest.qWait(100)
    target = item.mapToScene(item.boundingRect().center()).toPoint()
    if name == 'addCommonProviderButton':
        clicks = QSignalSpy(item.clicked)
        presses = QSignalSpy(item.pressed)
        releases = QSignalSpy(item.released)
        dialog = window.findChild(QObject, 'commonProviderDialog')
        openings = QSignalSpy(dialog.opened)
        closings = QSignalSpy(dialog.closed)
    QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, target, delay=50)
    QTest.qWait(100)
    if name == 'addCommonProviderButton':
        dialog = window.findChild(QObject, 'commonProviderDialog')
        if not dialog or not dialog.property('visible'):
            window.grabWindow().save(str(ROOT/'artifacts/screenshots/common-provider-open-failed.png'))
            print('COMMON_PROVIDER_CLICK', {'target':(target.x(), target.y()), 'after':str(item.mapToScene(item.boundingRect().center())),
                  'pressed':presses.count(), 'released':releases.count(), 'clicked':clicks.count(),
                  'opened':openings.count(), 'closed':closings.count(), 'enabled':item.isEnabled(),
                  'down':item.property('down'), 'moving':settings.property('moving'), 'scroll':settings.property('contentY')}, flush=True)
        assert dialog and dialog.property('visible'), 'Add common provider did not open the popup'
def choose_international():
    click('commonProviderRegion')
    assert find('commonProviderRegion').property('count') == 2
    QTest.keyClick(window, Qt.Key_End)
    QTest.keyClick(window, Qt.Key_Return)
    QTest.qWait(100)
    assert find('commonProviderRegion').property('currentIndex') == 1
def within(item, parent):
    while item:
        if item == parent: return True
        item = item.parentItem()
    return False
try:
    window.resize(1100, 780); window.setProperty('page', 'settings'); window.setProperty('settingsTab', 0)
    QTest.qWait(200)
    assert find('commonProvidersSection').parentItem() == find('apiProvidersSection').parentItem()
    assert within(find('addCommonProviderButton'), find('commonProvidersSection'))
    assert not within(find('addCommonProviderButton'), find('apiProvidersSection'))
    out = ROOT/'artifacts/screenshots'; out.mkdir(parents=True, exist_ok=True)
    assert window.grabWindow().save(str(out/'provider-sections.png'))
    click('addCommonProviderButton')
    dialog = window.findChild(QObject, 'commonProviderDialog')
    assert dialog.property('visible')
    for preset in backend.commonProviders: assert find('commonProvider_'+preset['id']).isVisible()
    assert window.grabWindow().save(str(out/'common-provider-menu.png'))
    for preset in backend.commonProviders:
        click('commonProvider_' + preset['id'])
        assert find('commonProviderKeyLink').property('targetUrl') == preset['keyUrl']
        click('commonProviderKeyLink')
        assert opened_urls[-1] == preset['keyUrl']
        benefit_link = find('commonProviderBenefitLink')
        if preset.get('benefitUrl'):
            assert benefit_link.isVisible() and benefit_link.property('targetUrl') == preset['benefitUrl']
            click('commonProviderBenefitLink')
            assert opened_urls[-1] == preset['benefitUrl']
        else:
            assert not benefit_link.isVisible()
        click('commonProviderBack')
    click('commonProvider_kimi')
    assert not find('confirmCommonProvider').property('enabled')
    key = find('commonProviderKey')
    key.setProperty('text', 'fixture-key；附注')
    assert find('commonProviderKeyIssue').isVisible()
    assert '中文分号' in find('commonProviderKeyIssue').property('text')
    assert not find('confirmCommonProvider').isEnabled() and not find('previewKimiModels').isEnabled()
    key.setProperty('text', 'fixture-key')
    assert not find('commonProviderKeyIssue').isVisible()
    preview = find('kimiCatalogPreview')
    with patch('app.common_providers.fetch_available_models', return_value=[{'upstream':'k3.2-flash'}]) as query:
        click('previewKimiModels')
        for _ in range(80):
            if preview.isVisible(): break
            QTest.qWait(20)
        query.assert_called_once()
        assert preview.property('text') == 'k3.2-flash', (preview.property('text'), warnings[-3:])
    key.setProperty('text', 'fixture-key-2')
    assert not preview.isVisible()
    find('commonProviderAlias').setProperty('text', 'Work')
    assert find('commonProviderNamePreview').property('text') == 'Kimi(Work)'
    assert window.grabWindow().save(str(out/'common-provider-key.png'))
    click('commonProviderBack'); click('commonProvider_codex')
    assert find('commonProviderKey').property('text') == ''
    find('commonProviderKey').setProperty('text', 'fixture-key')
    click('confirmCommonProvider')
    assert not dialog.property('visible')
    provider = backend.store.data['providers'][-1]
    assert (provider['name'], provider['wireApi']) == ('OpenAI', 'responses')
    assert backend.config['selectedProvider'] == provider['id']
    assert within(find('editProvider_' + provider['id']), find('commonProvidersSection'))
    assert not within(find('editProvider_' + provider['id']), find('apiProvidersSection'))
    click('editProvider_' + provider['id'])
    editor_popup = window.findChild(QObject, 'providerEditorPopup')
    assert editor_popup.property('visible')
    assert within(find('providerEditor'), editor_popup.property('contentItem'))
    assert find('providerKey').property('text') == ''
    assert find('providerName').property('text') == 'OpenAI'
    find('providerKey').setProperty('text', 'fixture-key；附注')
    assert find('providerKeyIssue').isVisible() and not find('saveProviderButton').isEnabled()
    find('providerKey').setProperty('text', 'fixture-key')
    assert not find('providerKeyIssue').isVisible() and find('saveProviderButton').isEnabled()
    click('closeProviderEditorButton'); QTest.qWait(350)
    click('addCommonProviderButton'); click('commonProvider_codex')
    find('commonProviderKey').setProperty('text', 'fixture-key-2'); click('confirmCommonProvider')
    assert backend.store.data['providers'][-1]['name'] == 'OpenAI(2)'
    for preset_id, region, name in [('glm', 'cn', 'GLM'), ('glm', 'international', 'Z.ai'),
                                    ('minimax', 'cn', 'MiniMax'), ('minimax', 'international', 'MiniMax')]:
        click('addCommonProviderButton'); click('commonProvider_' + preset_id)
        check = find('commonProviderRegion')
        assert check.isVisible() and check.property('currentIndex') == 0, 'Region choice did not reset'
        assert check.property('currentText') == ('zcode.z.ai/cn（中国大陆）' if preset_id == 'glm' else 'platform.minimax.cn（中国大陆）')
        international = region == 'international'
        alias = 'Global' if international else 'Work'
        if international:
            find('commonProviderKey').setProperty('text', 'key-for-other-region')
            find('commonProviderAlias').setProperty('text', alias)
            if preset_id == 'glm':
                click('commonProviderRegion')
                assert window.grabWindow().save(str(out/'glm-region-options.png'))
                QTest.keyClick(window, Qt.Key_Escape); QTest.qWait(80)
            choose_international()
            assert check.property('currentIndex') == 1
            assert check.property('currentText') == ('z.ai（国际）' if preset_id == 'glm' else 'platform.minimax.io（国际）')
            assert find('commonProviderKey').property('text') == ''
            assert find('commonProviderAlias').property('text') == alias
            assert not find('confirmCommonProvider').isEnabled()
            preset = next(p for p in backend.commonProviders if p['id'] == preset_id)['international']
            assert find('commonProviderKeyLink').property('targetUrl') == preset['keyUrl']
            click('commonProviderKeyLink'); assert opened_urls[-1] == preset['keyUrl']
        assert find('commonProviderKeyHint').property('text') == ('填写国际站订阅 Key，即可添加使用。' if international else '填写国内站订阅 Key，即可添加使用。')
        if preset_id == 'glm':
            assert window.grabWindow().save(str(out/('glm-' + region + '-subscription-key.png')))
        find('commonProviderKey').setProperty('text', 'fixture-subscription-key')
        find('commonProviderAlias').setProperty('text', alias)
        assert find('commonProviderNamePreview').property('text') == name + '(' + alias + ')'
        click('confirmCommonProvider')
        provider = backend.store.data['providers'][-1]
        assert (provider['name'], provider['presetId'], provider['presetRegion']) == (name + '(' + alias + ')', preset_id, region)
        click('addCommonProviderButton'); click('commonProvider_' + preset_id)
        if international: choose_international()
        find('commonProviderKey').setProperty('text', 'fixture-subscription-key-2')
        click('confirmCommonProvider')
        assert backend.store.data['providers'][-1]['name'] == name + ('(3)' if preset_id == 'minimax' and international else '(2)')
    assert len(backend.commonProviders) == 7
    click('addCommonProviderButton'); click('commonProvider_kimi')
    assert not find('commonProviderRegion').isVisible()
    find('commonProviderKey').setProperty('text', 'fixture-key')
    with patch('app.common_providers.fetch_available_models', side_effect=ValueError('HTTP 401 fixture-key')):
        click('previewKimiModels')
        for _ in range(80):
            if find('kimiCatalogPreview').isVisible(): break
            QTest.qWait(20)
        error = find('kimiCatalogPreview').property('text')
        assert 'HTTP 401' in error and 'fixture-key' not in error
    with patch('app.common_providers.fetch_available_models', return_value=[{'upstream':'k3.2-flash'}]) as query:
        click('previewKimiModels')
        for _ in range(80):
            if find('confirmCommonProvider').isEnabled(): break
            QTest.qWait(20)
        click('confirmCommonProvider')
        query.assert_called_once()
    kimi = backend.store.data['providers'][-1]
    assert [m['upstream'] for m in kimi['models']] == ['k3.2-flash'] and kimi['dailyModelSync']
    window.setProperty('settingsTab', 1)
    QTest.qWait(250)
    click('mappingProvider_' + kimi['id'])
    assert find('dailyKimiModelSync').isVisible()
    click('dailyKimiModelSync')
    assert not kimi['dailyModelSync']
    with patch('app.common_providers.fetch_available_models', return_value=[{'upstream':'k3'}]):
        click('refreshKimiModelIds')
        for _ in range(80):
            if len(kimi['models']) > 1: break
            QTest.qWait(20)
        assert kimi['models'][-1]['upstream'] == 'k3'
    window.setProperty('settingsTab', 0)
    QTest.qWait(250)
    click('addCommonProviderButton'); click('commonProvider_glm')
    choose_international(); click('commonProviderBack'); click('commonProvider_glm')
    assert find('commonProviderRegion').property('currentIndex') == 0
    dialog.close()
    backend.setLanguage('en'); click('addCommonProviderButton')
    assert window.grabWindow().save(str(out/'common-provider-menu-english.png'))
    dialog.close(); backend.setTheme('dark'); click('addCommonProviderButton')
    assert window.grabWindow().save(str(out/'common-provider-menu-dark.png'))
    dialog.close()
    assert not warnings, warnings
    print('COMMON_PROVIDERS_UI_OK: submenu, icons, Key-only accounts, alias, numbering, language and dark theme')
finally:
    QDesktopServices.unsetUrlHandler('https')
    backend.close(); window.hide()
    import shiboken6
    shiboken6.delete(engine)
