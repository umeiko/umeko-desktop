"""Exercise the real pet popup, native focus and bound task route offscreen."""
import json
import os
from pathlib import Path
import sys
import tempfile
from unittest.mock import Mock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
temporary = tempfile.TemporaryDirectory(prefix='umeko-pet-task-ui-')
os.environ.update(UMEKO_DATA_DIR=str(Path(temporary.name) / 'profile'),
                  PI_CODING_AGENT_DIR=str(Path(temporary.name) / 'agent'),
                  QT_QPA_PLATFORM='offscreen', QT_QUICK_BACKEND='software', UMEKO_LANGUAGE='zh')
from PySide6.QtCore import QEvent, QObject, QPoint, QPointF, QRect, Qt
from PySide6.QtGui import QGuiApplication, QInputMethodEvent, QKeyEvent
from PySide6.QtQml import QQmlEngine, QQmlExpression
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QSystemTrayIcon
from chat_input_keys import check_newline_and_ime
from shiboken6 import isValid
QSystemTrayIcon.show = lambda *args: None
from main import create_application

app, engine, backend = create_application()
backend.store.data.setdefault('agent', {})['agentDir'] = str(Path(temporary.name) / 'agent')
main = engine.rootObjects()[0]
warnings = []
engine.warnings.connect(lambda values: warnings.extend(value.toString() for value in values))
pet = backend.desktopPlugins.pet
out = Path(os.environ.get('UMEKO_PET_TASK_UI_OUTPUT', str(ROOT / 'build/pet-task-ui')))
out.mkdir(parents=True, exist_ok=True)


def wait(predicate, message):
    for _ in range(400):
        QTest.qWait(20)
        if predicate():
            return
    raise AssertionError(message + '\n' + '\n'.join(warnings))


def evaluate(obj, expression):
    query = QQmlExpression(QQmlEngine.contextForObject(obj), obj, expression)
    result = query.evaluate()[0]
    assert not query.hasError(), query.error().toString()
    return result


try:
    pet.ui('show', {})
    wait(lambda: main.findChild(QObject, 'desktopPetWindow') is not None, 'Pet did not load')
    window = main.findChild(QObject, 'desktopPetWindow')
    wait(lambda: window.mask().boundingRect().height() > 50, 'Pet silhouette did not load')
    pointer = window.findChild(QObject, 'desktopPetPointer')

    def pet_click_point():
        # The animated mask can include a speech bubble or briefly retain the
        # larger pre-resize outline. Click the current silhouette inside the
        # MouseArea and native window, not the center of the full mask.
        for _ in range(100):
            origin = pointer.mapToScene(QPointF())
            art = QRect(origin.toPoint(), pointer.size().toSize())
            bounds = QRect(0, 0, window.width(), window.height()).intersected(art)
            visible = window.mask().intersected(bounds)
            if not visible.isEmpty():
                center = visible.boundingRect().center()
                if visible.contains(center):
                    return center
                for y in range(visible.boundingRect().top(), visible.boundingRect().bottom() + 1):
                    for x in range(visible.boundingRect().left(), visible.boundingRect().right() + 1):
                        candidate = QPoint(x, y)
                        if visible.contains(candidate):
                            return candidate
            QTest.qWait(20)
        raise AssertionError('No visible pet silhouette inside the current mouse area')

    lifts = []
    window.speechLiftChanged.connect(lambda: lifts.append(window.property('speechLift')))
    assert pet.config['speechSoundEnabled'], 'Speech is not enabled in a fresh profile'
    with patch.object(pet._voice, 'play', return_value=[]) as speak:
        pet.configure({'speechSoundEnabled': True})
        with patch('app.desktop_pet.random.random', return_value=0):
            pet.idleCycle()
        easter_egg = pet._packs['yanami']['rareIdle']['line']
        wait(lambda: window.property('revealedCaption') == easter_egg, 'Easter egg did not reveal its text')
        assert not any(lifts), 'Easter egg bounced'
        speak.assert_not_called()

        QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, pet_click_point())
        wait(lambda: window.property('revealedCaption') and
             window.property('caption') != easter_egg and
             window.property('revealedCaption') == window.property('caption'), 'Tap did not show its reaction')
        assert not window.property('assistantCaption')
        assert not any(lifts), 'Mouse reaction bounced'
        speak.assert_not_called()

        reply = '我已经检查完这项任务，结果已经准备好了。'
        pet.assistantSpeech.emit(reply)
        wait(lambda: window.property('speechLift') < 0, 'Assistant reply did not bounce')
        speak.assert_called_once_with(reply, pet.speechBoundaries(reply), 'fish', 0, 95)
        pet.configure({'speechSoundEnabled': False})
        assert window.property('speechLift') == 0, 'Muting did not stop the active bounce'
        lifts.clear()
        speak.reset_mock()
        wait(lambda: window.property('revealedCaption') == reply, 'Muted reply stopped revealing text')
        assert not any(lifts), 'Muted reply bounced'
        speak.assert_not_called()
        pet.assistantSpeech.emit('')

    assert pet.ui('selectAppearance', {'id': 'kurocat'})['ok']
    animation = window.findChild(QObject, 'desktopPetAnimation')
    wait(lambda: animation.property('ready') and '/kurocat/' in animation.property('source').toString(),
         'KuroCat sprite did not load')
    # Same Qt frame and window geometry, changing only the global cursor.
    from PySide6.QtGui import QCursor
    from PySide6.QtQuick import QQuickItem
    def gaze_tile_ready():
        tile = window.findChild(QQuickItem, 'kuroGazeAtlas')
        return tile and evaluate(tile, 'status === Image.Ready')
    wait(gaze_tile_ready, 'Gaze atlas did not load')
    animation.setProperty('playing', False)
    animation.setProperty('currentFrame', 2)
    eye_center = pointer.mapToScene(QPointF(pointer.width() * .47,
                                    pointer.height() - pointer.width() * .73)).toPoint()
    global_eye = window.mapToGlobal(eye_center)
    eyes = QRect(eye_center.x() - 15, eye_center.y() - 8, 30, 16)
    captures = []
    def live_outline_fits():
        if not evaluate(window.findChild(QObject, 'kuroLiveCanvas'), 'interacting'):
            return False
        frame = window.grabWindow()
        scale = frame.width() / window.width()
        bounds = pointer.mapRectToScene(pointer.boundingRect()).toAlignedRect()
        region = window.mask()
        # Compare real painted pixels with the native mask in logical coordinates.
        solid = 0
        for y in range(max(0, bounds.top()), min(window.height(), bounds.bottom() + 1), 2):
            for x in range(max(0, bounds.left()), min(window.width(), bounds.right() + 1), 2):
                if frame.pixelColor(int(x * scale), int(y * scale)).alpha() > 200:
                    solid += 1
                    if not region.contains(QPoint(x, y)):
                        return False
        return solid > 100

    QCursor.setPos(QGuiApplication.primaryScreen().geometry().center())
    QTest.qWait(100)
    for point in (QPoint(1, 1), QGuiApplication.primaryScreen().geometry().bottomRight()):
        QCursor.setPos(point)
        wait(lambda: evaluate(window.findChild(QObject, 'kuroLiveCanvas'), 'interacting'),
             'Cursor travel did not activate the live renderer')
        wait(live_outline_fits, 'Native window mask clips opaque pixels from the live cat')
    for direction, offset, column in [('left', -180, 3), ('right', 180, 5)]:
        QCursor.setPos(global_eye + QPoint(offset, 0))
        wait(lambda: window.property('gazeColumn') == column, 'Global gaze did not follow ' + direction)
        QTest.qWait(50)
        screenshot = window.grabWindow()
        captures.append(screenshot.copy(eyes))
        assert screenshot.save(str(out / ('kuro-gaze-' + direction + '.png')))
    assert captures[0] != captures[1], 'Pupils rendered identically at opposite cursor positions'
    animation.setProperty('playing', True)
    assert pet._typing.active
    QTest.qWait(600)
    assert not window.property('pawPose'), 'Idle KuroCat typed spontaneously'
    canvas = window.findChild(QObject, 'kuroLiveCanvas')
    assert canvas is not None
    # Get beyond the original 320 ms mouse-grip handoff before inspecting typing alone.
    wait(lambda: evaluate(canvas, '!interacting'), 'Mouse movement did not settle')
    sides = []
    for key, tag in [(Qt.Key_A, 'a'), (Qt.Key_J, 'j'), (Qt.Key_Space, 'space'), (Qt.Key_Space, 'space')]:
        QTest.keyPress(main, key)
        wait(lambda: evaluate(canvas, 'cat && cat.heldKeys.size === 1'), 'Held pose missing for ' + tag)
        held = 'cat.heldKeys.get(' + str(int(key)) + ')'
        assert evaluate(canvas, held + '.specId') == tag
        side = evaluate(canvas, held + '.side')
        sides.append(side)
        app.sendEvent(main, QKeyEvent(QEvent.KeyPress, key, Qt.NoModifier, '', True))
        assert evaluate(canvas, held + '.side') == side
        assert evaluate(canvas, 'cat.heldKeys.size') == 1
        QTest.qWait(150)
        assert window.grabWindow().save(str(out / ('kuro-live-' + tag + '.png')))
        QTest.keyRelease(main, key)
        wait(lambda: evaluate(canvas, 'cat && cat.heldKeys.size === 0'), 'Released pose stuck')
    assert sides[:2] == ['right', 'left'] and sides[2] != sides[3], sides
    QCursor.setPos(QGuiApplication.primaryScreen().geometry().center() + QPoint(180, 120))
    wait(lambda: evaluate(canvas, 'cat && cat.leftPaw.mode === "mouse"'), 'Left paw did not grip the mouse')
    QTest.keyPress(main, Qt.Key_J)
    assert evaluate(canvas, 'cat.heldKeys.get(74).side') == 'right'
    QTest.qWait(100)
    assert window.grabWindow().save(str(out / 'kuro-live-mouse-and-key.png'))
    QTest.keyRelease(main, Qt.Key_J)
    QTest.mousePress(main, Qt.LeftButton, pos=QPoint(3, 3))
    wait(lambda: evaluate(canvas, 'cat.mouseLeftDown'), 'Mouse press did not reach the paw')
    QTest.mouseRelease(main, Qt.LeftButton, pos=QPoint(3, 3))
    wait(lambda: evaluate(canvas, '!cat.mouseLeftDown'), 'Paw remained pressed after mouse release')

    for change, restore in [({'paused': True}, {'paused': False}),
                           ({'visible': False}, {'visible': True}),
                           ({'appearance': 'yanami'}, {'appearance': 'kurocat'})]:
        pet.configure(change)
        assert not pet._typing.active
        QTest.keyClick(main, Qt.Key_A)
        assert not window.property('pawPose')
        pet.configure(restore)
        assert pet._typing.active
    QTest.qWait(150)
    window = main.findChild(QObject, 'desktopPetWindow')
    pointer = window.findChild(QObject, 'desktopPetPointer')
    animation = window.findChild(QObject, 'desktopPetAnimation')
    wait(lambda: animation.property('ready'), 'Black cat did not resume')
    for gesture, y_fraction in [('head', .30), ('nose', .36)]:
        width = pointer.width()
        image_height = width * 352 / 336
        point = pointer.mapToScene(QPointF(width * .47, pointer.height() - image_height * (1 - y_fraction))).toPoint()
        QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, point)
        wait(lambda: animation.property('ready') and animation.property('source').toString().endswith('/' + gesture + '.webp'),
             'KuroCat gesture did not play: ' + gesture)
        wait(lambda: not window.property('kuroGesture'), 'KuroCat gesture did not finish')
        assert animation.property('source').toString() == pet.state['source']

    composer = window.findChild(QObject, 'desktopPetTaskComposer')
    field = composer.findChild(QObject, 'desktopPetTaskInput')
    send = composer.findChild(QObject, 'desktopPetTaskSend')
    backend.desktopPlugins.setEnabled('global-agents', False)
    QTest.mouseDClick(window, Qt.LeftButton, Qt.NoModifier, pet_click_point())
    QTest.qWait(100)
    assert not composer.property('visible'), 'Unbound double click opened a popup'
    backend.desktopPlugins.setEnabled('global-agents', True)
    wait(lambda: pet.assistantStatus.get('bound'), 'Pet did not bind')
    identifier = pet.assistantStatus['id']
    bus = backend.desktopPlugins.global_agents
    record = bus.ensure(identifier)
    from app.integration import Completion, ProviderError
    class Fixture:
        ready = True
        fail = False

        def complete(self, model, messages, tools, max_tokens):
            if self.fail:
                raise ProviderError('Fixture model service failed')
            if messages[-1]['role'] == 'tool':
                return Completion('验收链路已完成。')
            return Completion(tool_calls=[{'id':'pet-task-receipt', 'name':'send_to_user',
                'arguments':{'text':'收到，派活链路已接通。'}}])
    backend.store.data.update(selectedProvider='internal', selectedModel='pet-fixture', providers=[{
        'id':'internal', 'name':'Local fixture', 'api':'internal', 'baseUrl':'', 'key':'', 'streamMaxRetries':0,
        'models':[{'upstream':'pet-fixture', 'alias':'pet-fixture'}]}])
    backend.adapter = backend.gateway.adapter = Fixture()
    record.model = bus.agents[identifier]['model'] = 'pet-fixture'
    before_view = backend._view
    selected = bus.selected_conversation
    command = Mock(return_value=True)
    native_command = backend._command_pi
    backend._command_pi = command

    def open_composer(verify_motion=False):
        QTest.mouseDClick(window, Qt.LeftButton, Qt.NoModifier, pet_click_point())
        if verify_motion:
            wait(lambda: 0 < composer.property('animationProgress') < 1, 'PID opening did not render intermediate frames')
        wait(lambda: composer.property('opened'), 'Double click did not open the composer')
        wait(lambda: field.property('activeFocus'), 'Text input did not receive focus')
        wait(lambda: not composer.property('animating'), 'PID opening did not settle')
        native = evaluate(composer, 'contentItem.Window.window')
        assert native is not window, 'Task input is clipped to the pet input mask'
        wait(lambda: QGuiApplication.focusWindow() is native, 'Native focus absent')
        assert QGuiApplication.focusObject() is field
        assert bool(QGuiApplication.inputMethod().queryFocusObject(Qt.ImEnabled, None))
        wait(lambda: native.width() >= 350, 'Task popup was constrained to the tiny pet window: '
             + str((native.metaObject().className(), native.width(), native.height(),
                    composer.property('width'), evaluate(composer, 'contentItem.width'))))
        assert native.width()/native.height()>7, 'Composer is no longer a slim input strip'
        field_left = field.mapToScene(QPointF()).x()
        assert 0 < field_left < field_left+field.width() < send.x() < send.x()+send.width() < native.width(), 'Input or send button is clipped'
        assert abs(send.y()+send.height()/2-native.height()/2)<.5
        assert send.width()==send.height(), 'Send key must remain circular'
        assert abs(send.x()+send.width()/2-(native.width()-native.height()/2))<.5, 'Send key is not concentric with the capsule end'
        return native

    native = open_composer(verify_motion=True)
    assert field.property('placeholderText') == ''
    assert not send.property('enabled'), 'Empty input can be sent'
    check_newline_and_ime(native, field)
    assert not command.called
    first = window.findChild(QObject, 'desktopPetAnimation').property('currentFrame')
    wait(lambda: window.findChild(QObject, 'desktopPetAnimation').property('currentFrame') != first,
         'Opening task input stopped the animation')
    field.setProperty('text', '检查项目状态')
    assert native.grabWindow().save(str(out / 'composer-zh.png'))
    send.setProperty('down',True);QTest.qWait(30)
    assert native.grabWindow().save(str(out / 'composer-metal-pressed.png'))
    send.setProperty('down',False)
    # Capture actual Qt windows at their native coordinates, including the
    # transparent pet window. This is a composite, not a desktop screenshot.
    from PySide6.QtGui import QImage, QPainter, QColor
    def capture_pair(name):
        left = min(window.x(), native.x()); top = min(window.y(), native.y())
        right = max(window.x() + window.width(), native.x() + native.width())
        bottom = max(window.y() + window.height(), native.y() + native.height())
        canvas = QImage(right-left+32, bottom-top+32, QImage.Format_ARGB32)
        canvas.fill(QColor('#f4f6fa'))
        painter = QPainter(canvas)
        painter.drawImage(window.x()-left+16, window.y()-top+16, window.grabWindow())
        painter.drawImage(native.x()-left+16, native.y()-top+16, native.grabWindow())
        painter.end()
        assert canvas.save(str(out / name))

    capture_pair('composer-focused-with-pet.png')
    evaluate(field, 'focus = false')
    QTest.qWait(50)
    assert native.grabWindow().save(str(out / 'composer-unfocused.png'))
    evaluate(field, 'forceActiveFocus()')
    QTest.keyClick(native, Qt.Key_Tab)
    desktop = composer.findChild(QObject, 'desktopPetTaskDesktop')
    assert desktop.property('activeFocus'), 'Desktop action not keyboard reachable'
    QTest.keyClick(native, Qt.Key_Tab)
    assert send.property('activeFocus'), 'Send action not keyboard reachable'
    assert native.grabWindow().save(str(out / 'composer-send-focus.png'))
    evaluate(field, 'forceActiveFocus()')
    pet.assistantSpeech.emit('检查完成，项目状态正常。')
    QTest.qWait(100)
    bubble = window.findChild(QObject, 'desktopPetSpeechBubble')
    assert native.y() + native.height() <= window.y() + bubble.y(), 'Composer obscures notification'
    assert field.property('activeFocus'), 'Notification stole input focus'
    capture_pair('composer-with-notification.png')
    pet.assistantSpeech.emit('')
    QTest.keyClick(native, Qt.Key_Return)
    wait(lambda: not composer.property('visible'), 'Enter did not close the successful input')
    assert field.property('text') == ''
    command.assert_called_once_with('prompt', record, text='(input from pet)\n检查项目状态')
    assert backend._view is before_view and bus.selected_conversation == selected

    command.reset_mock()
    native = open_composer()
    field.setProperty('text', '发送按钮验证')
    click_point = send.mapToScene(QPointF(send.width() / 2, send.height() / 2)).toPoint()
    QTest.mouseClick(native, Qt.LeftButton, Qt.NoModifier, click_point)
    wait(lambda: not composer.property('visible'), 'Send button did not submit')
    command.assert_called_once_with('prompt', record, text='(input from pet)\n发送按钮验证')

    command.reset_mock()
    native = open_composer()
    QGuiApplication.sendEvent(native, QInputMethodEvent('中文预编辑', []))
    wait(lambda: field.property('inputMethodComposing'), 'IME preedit did not reach the field')
    QTest.keyClick(native, Qt.Key_Return)
    assert not command.called, 'IME confirmation was sent as a task'
    committed = QInputMethodEvent(); committed.setCommitString('中文任务')
    QGuiApplication.sendEvent(native, committed)
    wait(lambda: not field.property('inputMethodComposing'), 'IME commit did not finish')
    QTest.keyClick(native, Qt.Key_Return)
    wait(lambda: not composer.property('visible'), 'Committed Chinese task was not sent')
    command.assert_called_once_with('prompt', record, text='(input from pet)\n中文任务')

    command.reset_mock()
    native = open_composer()
    field.setProperty('text', '取消候选时保留正文')
    QGuiApplication.sendEvent(native, QInputMethodEvent('候选', []))
    wait(lambda: field.property('inputMethodComposing'), 'Preedit absent')
    QTest.keyClick(native, Qt.Key_Escape)
    assert composer.property('desiredOpen'), 'IME Escape closed the capsule'
    assert not command.called, 'IME Escape dispatched a task'
    # Offscreen has no OS input context. Simulate the platform cancellation
    # response; reset() alone cannot clear an artificially injected preedit.
    QGuiApplication.sendEvent(native, QInputMethodEvent('', []))
    wait(lambda: not field.property('inputMethodComposing'), 'Cancellation response not applied')
    assert field.property('text') == '取消候选时保留正文'
    QTest.keyClick(native, Qt.Key_Escape)
    wait(lambda: not composer.property('visible'), 'Second Escape did not close')

    command.reset_mock(); command.return_value = False
    native = open_composer()
    field.setProperty('text', '失败时保留这段输入')
    QTest.keyClick(native, Qt.Key_Return)
    wait(lambda: bool(composer.property('error')), 'Failure was not shown')
    assert composer.property('visible') and field.property('text') == '失败时保留这段输入'
    assert native.grabWindow().save(str(out / 'composer-error.png'))
    QTest.keyClick(native, Qt.Key_Escape)
    assert not composer.property('desiredOpen') and composer.property('visible'), 'Closing skipped the PID transition'
    wait(lambda: not composer.property('visible'), 'Escape did not dismiss')
    native = open_composer()
    assert field.property('text') == '失败时保留这段输入', 'Dismissal discarded the draft'
    QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, pet_click_point())
    assert composer.property('desiredOpen'), 'Clicking pet dismissed input'
    main.show(); main.requestActivate()
    wait(lambda: not composer.property('visible'), 'Switching outside pet/input did not dismiss')

    native = open_composer()
    backend.desktopPlugins.setEnabled('global-agents', False)
    wait(lambda: not composer.property('visible'), 'Unbinding left a sendable input open')
    calls = command.call_count
    assert not pet.sendTask('迟到的提交', identifier)['ok']
    assert command.call_count == calls, 'An unbound task was routed'
    backend.desktopPlugins.setEnabled('global-agents', True)
    wait(lambda: pet.assistantStatus.get('bound'), 'Pet did not rebind')
    backend.setLanguage('en')
    native = open_composer()
    field.setProperty('text', '')
    assert field.property('placeholderText') == ''
    assert native.grabWindow().save(str(out / 'composer-en.png'))
    QTest.keyClick(native, Qt.Key_Escape)
    backend.setTheme('dark')
    native = open_composer()
    assert native.grabWindow().save(str(out / 'composer-dark.png'))
    QTest.keyClick(native, Qt.Key_Escape)
    backend.setTheme('white'); backend.setLanguage('zh')
    area = pet.screenBounds(window.x(), window.y())
    for x, y in ((area['x'], area['y']),
                 (area['x'] + area['width'] - window.width(), area['y']),
                 (area['x'], area['y'] + area['height'] - window.height()),
                 (area['x'] + area['width'] - window.width(), area['y'] + area['height'] - window.height())):
        window.setPosition(x, y)
        native = open_composer()
        assert native.x() >= area['x'] and native.y() >= area['y']
        assert native.x() + native.width() <= area['x'] + area['width']
        assert native.y() + native.height() <= area['y'] + area['height']
        QTest.keyClick(native, Qt.Key_Escape)
    backend.store.data['ui']['fontScale'] = 1.6; backend.appearanceChanged.emit()
    native = open_composer()
    assert field.property('font').pixelSize() >= 20
    assert native.grabWindow().save(str(out / 'composer-large-font.png'))
    QTest.keyClick(native, Qt.Key_Escape)
    backend.store.data['ui']['fontScale'] = 1.; backend.appearanceChanged.emit()

    # The tool window keeps drafts open below top-edge notifications. Verify
    # this both when a notice arrives and when opening over an existing one.
    command.reset_mock()
    original_size = pet.config['size']
    pet.ui('configure', {'size': 96})
    QTest.qWait(100)
    for scale in (1., 1.6):
        backend.store.data['ui']['fontScale'] = scale; backend.appearanceChanged.emit()
        for edge in ('left', 'right'):
            pet.assistantSpeech.emit('')
            window.setPosition(area['x'] if edge == 'left' else area['x'] + area['width'] - window.width(), area['y'])
            native = open_composer()
            draft = '顶边草稿，通知优先'
            field.setProperty('text', draft)
            # Force the below-only case even with compact CJK fallback metrics
            # and the larger transparent top margin in KuroCat's square art.
            notice = '\n'.join(('任务已经完成。', '结果已保存。', '请查看项目文件。', '无需立即操作。',
                                '检查已完成。', '草稿已保留。', '文件已就绪。', '请查看结果。'))
            # Same-size text can change from a reaction to a notification
            # without changing bubbleRect; priority must still be reevaluated.
            pet.reaction.emit(notice)
            QTest.qWait(20)
            assert composer.property('visible')
            pet.assistantSpeech.emit(notice)
            QTest.qWait(50)
            assert not composer.property('notificationBlocked')
            assert composer.property('desiredOpen') and composer.property('visible')
            assert field.property('activeFocus'), 'Notification stole input focus'
            assert evaluate(composer, 'contentItem.enabled')
            assert window.y() + bubble.y() - native.height() - 8 < area['y'] + 8, 'Fixture still permits placement above'
            assert native.y() >= window.y() + bubble.y() + bubble.height() + 7, 'Top-edge input covered the notice'
            assert bubble.property('visible') and window.property('caption') == notice
            assert field.property('text') == draft and not command.called
            assert window.grabWindow().save(str(out / f'notification-top-{edge}-{scale}.png'))
            QTest.keyClick(native, Qt.Key_Escape)
            wait(lambda: not composer.property('visible'), 'Escape did not close input over a notice')
            evaluate(window, 'openTaskComposer()')
            wait(lambda: composer.property('opened'), 'Input did not reopen below the notice')
            assert native.y() >= window.y() + bubble.y() + bubble.height() + 7
            assert field.property('text') == draft
            pet.assistantSpeech.emit('')
            assert field.property('text') == draft, 'Top-edge fallback lost the draft'
            QTest.keyClick(native, Qt.Key_Escape)
            wait(lambda: not composer.property('visible'), 'Reopened input did not close')
    pet.ui('configure', {'size': original_size})
    backend.store.data['ui']['fontScale'] = 1.; backend.appearanceChanged.emit()
    QTest.qWait(100)
    window.setPosition(area['x'] + area['width'] - window.width() - 32,
                       area['y'] + area['height'] - window.height() - 28)

    # Complete one real native Pi turn through the normal private gateway and
    # its bound send_to_user tool. Only the paid upstream model is a fixture.
    backend._command_pi = native_command
    speech = []; pet.assistantSpeech.connect(speech.append)
    native = open_composer()
    field.setProperty('text', '验证真实派发链路')
    QTest.keyClick(native, Qt.Key_Return)
    wait(lambda: '收到，派活链路已接通。' in speech, 'Native Pi did not deliver the bound assistant reply')
    wait(lambda: not record.busy, 'Native Pi turn did not complete')
    assert record.file and Path(record.file).is_file(), 'No independent agent transcript was persisted'
    assert backend._view is before_view
    native = open_composer()
    field.setProperty('text', '打开主窗口后保留草稿')
    restored = Mock()
    pet.restoreRequested.connect(restored)
    desktop = composer.findChild(QObject, 'desktopPetTaskDesktop')
    point_desktop = desktop.mapToScene(QPointF(desktop.width()/2, desktop.height()/2)).toPoint()
    QTest.mouseClick(native, Qt.LeftButton, Qt.NoModifier, point_desktop)
    wait(lambda: not composer.property('visible'), 'Desktop action did not close composer')
    restored.assert_called_once()
    assert field.property('text') == '打开主窗口后保留草稿'

    backend.adapter.fail = True
    pet.configure({'speechSoundEnabled': True})
    go_to_settings = window.findChild(QObject, 'desktopPetModelSettings')
    with patch.object(pet._voice, 'play', return_value=[]) as speak:
        native = open_composer()
        field.setProperty('text', '验证模型服务失败')
        QTest.keyClick(native, Qt.Key_Return)
        wait(lambda: go_to_settings.property('visible'), 'Failed model turn did not show a settings button')
        caption = window.property('caption')
        assert '模型服务暂时不可用' in caption
        speak.assert_called_once_with(caption, pet.speechBoundaries(caption), 'fish', 0, 95)
        wait(lambda: window.property('speechLift') < 0, 'The failure bubble did not bounce while speaking')
        wait(lambda: not record.busy, 'Failed model turn did not finish')
        pet.assistantSpeech.emit('')
        assert not go_to_settings.property('visible')

        backend.store.data['providers'] = []
        native = open_composer()
        draft = '无模型也保留这段输入'
        field.setProperty('text', draft)
        speak.reset_mock()
        QTest.keyClick(native, Qt.Key_Return)
        wait(lambda: not composer.property('visible'), 'Missing model did not close the composer')
        assert field.property('text') == draft
        assert go_to_settings.property('visible') and go_to_settings.property('text') == '去设置'
        caption = window.property('caption')
        assert '没有可用的模型' in caption
        speak.assert_called_once_with(caption, pet.speechBoundaries(caption), 'fish', 0, 95)
        wait(lambda: window.property('revealedCaption') == caption, 'Fallback did not reveal all text')
        assert window.grabWindow().save(str(out / 'missing-model-with-settings.png'))
        point = go_to_settings.mapToScene(QPointF(go_to_settings.width()/2, go_to_settings.height()/2)).toPoint()
        assert window.mask().contains(point), 'The pet mask excluded the settings button'
        main.hide()
        QTest.mouseClick(window, Qt.LeftButton, Qt.NoModifier, point)
        wait(lambda: main.isVisible(), 'The settings action did not restore the main window')
        wait(lambda: backend.desktopPlugins.page.get('id') == 'global-agents', 'Super Agents did not open')
        def settings_open():
            dialog = main.findChild(QObject, 'createGlobalAgentDialog')
            return dialog is not None and dialog.property('opened')
        wait(settings_open, 'Floating assistant settings dialog did not open')
        page = main.findChild(QObject, 'globalAgentsPage')
        assert page.property('editing') == identifier and page.property('editingPetAssistant')
        model_chooser = page.findChild(QObject, 'globalAgentSettingsModelPopup')
        wait(lambda: model_chooser.property('opened') and not model_chooser.property('animating'),
             'The model chooser did not automatically open')
        assert model_chooser.findChild(QObject, 'manageProvidersButton').property('visible')
        assert not go_to_settings.property('visible'), 'The failure bubble stayed after opening settings'
        assert main.grabWindow().save(str(out / 'assistant-model-settings.png'))
        backend.desktopPlugins.closePage()

    native = open_composer()
    pet.ui('hide', {})
    wait(lambda: not isValid(composer) or not composer.property('visible'), 'Hiding pet left a floating input')
    relevant = [value for value in warnings if any(name in value for name in
                ('DesktopPetWindow', 'ReferenceError', 'TypeError'))]
    assert not relevant, '\n'.join(relevant)
    (out / 'result.json').write_text(json.dumps({'boundDoubleClick': True, 'unboundNoPopup': True,
        'nativePopupFocus': True, 'enterAndButtonSend': True, 'unchangedVisibleConversation': True,
        'failedDraftPreserved': True, 'escapeAndOutsideClose': True, 'bindingLossCloses': True,
        'animationContinues': True, 'bilingual': True, 'nativePiRoundTrip': True,
        'slimComposerGeometry': True, 'syntheticImeCommit': True, 'osImeManuallyVerified': False, 'screenEdges': True,
        'largeFont': True, 'pidOpenAndClose': True, 'keyboardFocus': True,
        'notificationCoexistence': True, 'topEdgeNotificationPriority': True, 'desktopActionPreservesDraft': True, 'warnings': relevant}, indent=2))
    print('Pet task input UI passed')
finally:
    backend.close()
    import shiboken6
    shiboken6.delete(engine)
    app.processEvents()
    temporary.cleanup()
