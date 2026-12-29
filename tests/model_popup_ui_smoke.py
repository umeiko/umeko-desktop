"""Select real provider/model options after the shared PID popup lifecycle runs."""
import json
import os
from pathlib import Path
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ["UMEKO_DATA_DIR"] = tempfile.mkdtemp(prefix="umeko-model-popup-")
os.environ["UMEKO_LANGUAGE"] = "zh"
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QT_QUICK_BACKEND", "software")
from PySide6.QtCore import QMetaObject, QObject, QPoint, QPointF, Qt
from PySide6.QtTest import QTest
from main import create_application

app, engine, backend = create_application()
window = engine.rootObjects()[0]
warnings = []
engine.warnings.connect(lambda errors: warnings.extend(error.toString() for error in errors))


def find(name, required=True, parent=None):
    stack = [window.contentItem() if parent is None else parent]
    while stack:
        item = stack.pop()
        if item.objectName() == name: return item
        stack.extend(item.childItems())
    if required:
        raise AssertionError(name)
    return None


def wait(predicate, label):
    for _ in range(400):
        QTest.qWait(10)
        if predicate(): return
    raise AssertionError(label + "\n" + "\n".join(warnings))


def click(name):
    item = find(name)
    QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, item.mapToScene(item.boundingRect().center()).toPoint())


def prompt_focused():
    prompt = find("promptInput", required=False)
    return prompt is not None and prompt.hasActiveFocus()


try:
    QTest.qWait(200)
    window.resize(1320, 900)
    providers = []
    for name, models in [("Alpha", ["swift", "careful", "hidden-fixture"]), ("Beta", ["breeze"])]:
        assert backend.saveProvider("", name, "openai", "http://127.0.0.1:1/v1", "fixture-only",
                                    json.dumps([{"upstream": model, "alias": model, "hidden": model == "hidden-fixture",
                                                 "reasoningLevels": ["low", "high", "max"], "reasoningLevelsAuto": False,
                                                 "reasoningFormat": "openai", "reasoningFormatAuto": False} for model in models]))
        providers.append(next(row["id"] for row in backend.store.data["providers"] if row["name"] == name))
    chat_provider_count = len([row for row in backend.config["providers"]
                               if not row.get("generationOnly") and row["api"] not in ("image", "speech", "video")])
    backend.store.data["providers"].append({
        "id": "generation-fixture", "name": "Generation only", "api": "plugin", "models": [],
        "generationOnly": True, "generationCapabilities": ["image"],
    })
    backend.changed.emit()
    popup = window.findChild(QObject, "modelPopup")

    def open_popup():
        click("modelSelector")
        wait(lambda: popup.property("desiredOpen") and not popup.property("animating"), "Model popup did not expand")
        assert popup.property("width") >= 300 and popup.property("height") >= 220, {
            key: popup.property(key) for key in ("width", "height", "expandedWidth", "expandedHeight", "heightLimit", "fullHeight", "desiredOpen", "anchorPosition")}
        assert popup.property("contentOpacity") > .98
        assert find("modelSearch").hasActiveFocus()
        search = find("modelSearch")
        top = search.mapToScene(QPointF(0, 0))
        bottom = search.mapToScene(QPointF(search.width(), search.height()))
        assert top.x() >= 0 and top.y() >= 0 and bottom.x() <= window.width() and bottom.y() <= window.height()

    open_popup()
    assert find("modelOptionsList").property("count") == chat_provider_count
    assert find("modelOption_" + providers[0] + "_hidden-fixture", required=False) is None
    for character in "breeze": QTest.keyClick(window, Qt.Key(ord(character.upper())))
    QTest.qWait(80)
    assert not find("modelOption_" + providers[0] + "_swift").isVisible()
    click("modelOption_" + providers[1] + "_breeze")
    assert (backend.config["selectedProvider"], backend.config["selectedModel"]) == (providers[1], "breeze")
    wait(prompt_focused, "Selected model did not restore input focus")
    assert find("promptInput").hasActiveFocus()
    wait(lambda: not popup.property("visible"), "Selected model did not close popup")
    # onClosed emits dismissed; Main.qml restores focus with Qt.callLater.
    wait(prompt_focused, "Closed model popup did not restore input focus")
    assert find("promptInput").hasActiveFocus()
    open_popup()
    assert find("modelSearch").property("text") == ""
    # A switch updates the selector labels only. Re-reading `config` copies and
    # normalizes every provider for each binding; on a large provider list the
    # click blocked the window for hundreds of milliseconds.
    from unittest.mock import patch
    with patch.object(backend, "_public_provider_settings", wraps=backend._public_provider_settings) as copies:
        click("modelOption_" + providers[0] + "_careful")
        QTest.qWait(150)
    full_reads = copies.call_count / len(backend.store.data["providers"])
    assert full_reads == 0, f"model switch re-read the whole configuration {full_reads:g} times"
    assert (backend.config["selectedProvider"], backend.config["selectedModel"]) == (providers[0], "careful")
    wait(lambda: not popup.property("visible"), "Second selection did not close popup")
    members = [{"provider": providers[0], "model": "swift", "effort": "high"},
               {"provider": providers[1], "model": "breeze", "effort": "low"}]
    assert backend.saveModelGroup(True, json.dumps(members))
    open_popup()
    assert QMetaObject.invokeMethod(find("modelOptionsList"), "positionViewAtEnd")
    QTest.qWait(100)
    group_option = find("modelGroupOption")
    assert group_option.isVisible() and group_option.property("title") == "模型组"
    click("modelGroupOption")
    wait(lambda: not popup.property("visible"), "Model group selection did not close popup")
    assert backend.modelGroupSelected and find("composerProviderName").property("text") == "模型组"
    assert backend.config["selectedModel"] == "careful"
    assert backend.saveModelGroup(False, json.dumps(members)) and not backend.modelGroupSelected
    # QML child conversations stay visible while the model selector is open;
    # only native browser surfaces need to be hidden under QML popups.
    from unittest.mock import patch
    backend.subagents.merge(backend._view, {"id": "popup-child", "status": "running", "avatarSlot": 0})
    with patch.object(backend, "_command_pi", return_value=True):
        backend.subagents.open("popup-child")
    backend.subagents.handle(backend._view, {"type": "subagent_context", "id": "popup-child", "messages": [{"role": "assistant", "text": "Working"}]})
    wait(lambda: not find("webPane").property("moving"), "Child pane did not settle")
    open_popup()
    assert find("subagentPane").isVisible(), "Model selection blanked the child conversation"
    QTest.keyClick(window, Qt.Key_Escape)
    wait(lambda: not popup.property("visible"), "Model popup did not close beside child")
    click("closeSubagentPaneButton")
    wait(lambda: not find("webPane").property("moving"), "Child pane did not close")
    backend.setFontScale(2.)
    window.resize(1060, 900)
    QTest.qWait(150)
    open_popup()
    QTest.keyClick(window, Qt.Key_Escape)
    wait(lambda: not popup.property("visible"), "Escape did not close popup")
    wait(prompt_focused, "Escape did not restore input focus")
    assert not popup.property("desiredOpen") and find("promptInput").hasActiveFocus()
    open_popup()
    QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, QPoint(400, 90))
    wait(lambda: not popup.property("visible"), "Outside click did not close popup")

    # #70: independent toolbar rows used to overlap with long provider names.
    # Exercise actual layout bounds, including translated running/permission labels.
    provider = backend.store.data['providers'][0]
    provider['name'] = 'Long provider / ' + '供应商名称很长' * 8
    long_model = 'a-very-long-model-name-with-a-preview-version-and-region-' * 3
    provider['models'][0]['alias'] = long_model
    backend.selectModel(provider['id'], long_model)
    backend.setReasoningEffort('max')
    record = backend._view
    record.id = 'composer-layout-fixture'
    backend.store.data['sessionMeta'][record.id] = {'dangerousAllowed':True}
    saw_stacked = saw_elided_name = False

    def rect(item):
        point = item.mapToScene(QPointF(0, 0))
        return point.x(), point.y(), point.x() + item.width(), point.y() + item.height()

    def check_toolbar():
        # Row positions update during polish. Sample that layout, even while
        # the enclosing sidebar PID is still changing the available width.
        selector = find('modelSelector')
        for item in (find('composerUtilityIcons'), find('composerUtilityControls'), find('composerSendControls'),
                     find('composerModelLabels',parent=selector)):
            assert QMetaObject.invokeMethod(item,'forceLayout',Qt.DirectConnection), item.objectName()
        controls = [find(name) for name in ('composerUtilityControls','modelSelector','composerSendControls')]
        left, top, right, bottom = rect(find('composerToolbar'))
        for item in controls:
            x1,y1,x2,y2 = rect(item)
            assert x1 >= left-.5 and x2 <= right+.5 and y1 >= top-.5 and y2 <= bottom+.5, (item.objectName(),rect(item),(left,top,right,bottom))
        for index, first in enumerate(controls):
            for second in controls[index+1:]:
                a,b = rect(first),rect(second)
                assert min(a[2],b[2])-max(a[0],b[0]) <= .5 or min(a[3],b[3])-max(a[1],b[1]) <= .5, (first.objectName(),a,second.objectName(),b)
        assert selector.width() >= 32 and find('sendButton').isVisible()
        assert provider['name'] in selector.property('hint') and long_model in selector.property('hint')
        for name in ('composerProviderName','composerModelName','reasoningEffortBadge','composerModelChevron'):
            label = find(name,parent=selector)
            if label.isVisible():
                a,b = rect(label),rect(selector)
                assert a[0] >= b[0]-.5 and a[2] <= b[2]+.5, (name,a,b,
                    {key:selector.property(key) for key in ('width','scale','namesWidth','showProvider','providerWidth')},
                    [(child.objectName(),child.x(),child.width(),child.isVisible()) for child in label.parentItem().childItems()])

    with patch.object(backend, '_command_pi', return_value=True):
        backend.subagents.open('popup-child')
    window.setProperty('webPreferredWidth',420)
    wait(lambda:not find('webPane').property('moving'),'Narrow chat pane did not settle')
    for language in ('zh','en'):
        backend.setLanguage(language)
        for scale in (.5,1.,1.25,2.):
            backend.setFontScale(scale)
            for width in (1060,1320):
                window.resize(width,900)
                for phase in ('idle','running'):
                    record.action,record.phase,record.ready = 'prompt',phase,True
                    backend.changed.emit(); backend.chatChanged.emit(); QTest.qWait(100)
                    check_toolbar()
                    saw_stacked |= find('composerToolbar').property('stacked')
                    assert not find('composerStatus').isVisible(), 'Permanent shortcut hint returned'
                    provider_label = find('composerProviderName',parent=find('modelSelector'))
                    saw_elided_name |= not provider_label.isVisible() or provider_label.property('truncated')
    assert saw_stacked and saw_elided_name
    # Serif and monospace bearings differ from their horizontal advance.
    for family in ('serif','monospace'):
        backend.setFontFamily(family)
        for scale in (1.,2.):
            backend.setFontScale(scale); QTest.qWait(100)
            check_toolbar()
    backend.setFontFamily('系统默认')
    record.phase = 'idle'; backend.changed.emit()
    click('closeSubagentPaneButton')
    wait(lambda:not find('webPane').property('moving'),'Narrow pane did not close')
    backend.setLanguage('zh'); backend.setFontScale(1.)
    window.resize(1060,900)
    open_popup()
    QTest.keyClick(window,Qt.Key_Escape)
    wait(lambda:not popup.property('visible'),'Responsive selector cannot close')

    # Fix the width to the narrow split-pane case independently of sidebar motion.
    backend.setFontScale(2.)
    find('composer').setWidth(282)
    wait(lambda: abs(find('composerToolbar').width() - 254) < .5, 'Narrow toolbar width')
    check_toolbar()
    record.background_jobs = [{'id':'layout-job', 'command':'fixture', 'cwd':'fixture'}]
    backend.backgroundJobsChanged.emit()
    wait(lambda: find('backgroundJobsBadge').isVisible(), 'Background job badge')
    check_toolbar()

    assert not warnings, "\n".join(warnings)
    print("MODEL_POPUP_UI_OK: provider/model selection, popup focus, long-name toolbar bounds, 50-200% fonts, Chinese/English and idle/running layouts")
finally:
    backend.close()
    import shiboken6
    shiboken6.delete(engine)
