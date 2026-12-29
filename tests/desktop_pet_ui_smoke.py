"""Offscreen Qt rendering and input regression; never controls a user desktop."""
import json
import os
import sys
import tempfile
import shiboken6
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
temp=tempfile.TemporaryDirectory(prefix='umeko-pet-ui-')
os.environ.update(UMEKO_DATA_DIR=str(Path(temp.name)/'profile'),PI_CODING_AGENT_DIR=str(Path(temp.name)/'agent'),UMEKO_LANGUAGE='zh',QT_QPA_PLATFORM='offscreen',QT_QUICK_BACKEND='software')
from PySide6.QtCore import QObject, QPoint, QPointF, Qt, QMetaObject, Q_ARG
from PySide6.QtGui import QCursor, QFontMetricsF
from PySide6.QtQml import QQmlEngine, QQmlExpression
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QSystemTrayIcon
# Stub native and fallback notification routes before application construction.
notification_calls=[]
class SilentNativeCenter:
    def __init__(self,*args):pass
    def send(self,*args):notification_calls.append(('native',args));return 1
    def poll(self):return None
    def close(self):pass
import app.notifications as notifications
notifications.NativeCenter=SilentNativeCenter
notifications.TaskNotifications.task_finished=lambda *args:notification_calls.append(('task',args[1:]))
QSystemTrayIcon.showMessage=lambda *args:notification_calls.append(('tray',args[1:]))
QSystemTrayIcon.show=lambda *args:None
from main import create_application

app,engine,backend=create_application()
main=engine.rootObjects()[0]
warnings=[]
engine.warnings.connect(lambda values:warnings.extend(e.toString() for e in values))
pet=backend.desktopPlugins.pet
window=None
assert app.platformName()=='offscreen'
out=Path(os.environ.get('UMEKO_PET_UI_OUTPUT',str(ROOT/'build/desktop-pet-ui')));out.mkdir(parents=True,exist_ok=True)

def find(name):
    stack=[win.contentItem() for win in app.allWindows() if hasattr(win,"contentItem")]
    while stack:
        item=stack.pop()
        if not shiboken6.isValid(item):continue
        if item.objectName()==name:return item
        stack.extend(item.childItems())
    return main.findChild(QObject,name)

def wait(predicate,description):
    for _ in range(400):
        QTest.qWait(20)
        if predicate():return
    raise AssertionError(description+'\n'+'\n'.join(warnings))

def menu_object(menu, expression):
    query=QQmlExpression(QQmlEngine.contextForObject(menu),menu,expression)
    value=query.evaluate()[0]
    assert not query.hasError(),query.error().toString()
    return value

def activate_menu_item(menu,index):
    assert menu_object(menu,'contentItem.Window.window !== parent.Window.window && contentItem.Window.window.transientParent === parent.Window.window'),'Menu lost its transient parent'
    menu_object(menu,'itemAt('+str(index)+').click()')
    wait(lambda:not menu.property('visible'),'Menu did not close after activation')

def open_pet_menu():
    QTest.mouseMove(window,point)
    QTest.mousePress(window,Qt.RightButton,Qt.NoModifier,point)
    wait(lambda:menu.property('opened'),'Context menu did not reopen')
    QTest.mouseRelease(window,Qt.RightButton,Qt.NoModifier,point)
    assert menu_object(menu,'contentItem.Window.window.flags & Qt.WindowStaysOnTopHint'),'Pet menu lost its explicit stay-on-top flag'

def assert_menu_on_screen(popup, area):
    popup_window=menu_object(popup,'contentItem.Window.window')
    assert area.contains(popup_window.geometry()),f'{popup.objectName()} is cropped: {popup_window.geometry()} outside {area}'

def variant(value):
    return value.toVariant() if hasattr(value,'toVariant') else value

def invoke(obj,method,*args):
    assert QMetaObject.invokeMethod(obj,method,*[Q_ARG('QVariant',arg) for arg in args]),method

def click(name):
    invoke(find(name),'clicked')

def advanced_speech_smoke():
    from app.multimodal_settings import QWEN_BASE, QWEN_TTS
    data = backend.store.data
    original = data['providers'], data['multimodal']
    settings = find('desktopPetSettings')
    button = find('desktopPetAdvancedSpeechButton')
    assert not button.isVisible()
    try:
        data['providers'] = [dict(id='test', api='plugin', pluginId=QWEN_TTS,
            generationCapabilities=['speech'], generationModels=[QWEN_BASE],
            speechVoiceLists={QWEN_BASE:[dict(id='yanami-anna', name='八奈见')]})]
        data['multimodal'] = {**data['multimodal'], 'speech': dict(providerId='test', toolEnabled=True,
            voice='yanami-anna', model=QWEN_BASE)}
        pet.configure({'speechEngine':'umeko'})
        invoke(settings, 'refresh')
        wait(button.isVisible, 'Missing advanced Qwen speech options')
        assert find('desktopPetSpeechEngine').property('currentValue') == 'umeko'
        click('desktopPetAdvancedSpeechButton')
        wait(lambda:find('desktopPetSpeechLanguage') is not None, 'No language chooser')
        lang, hint = find('desktopPetSpeechLanguage'), find('desktopPetSpeechInstruct')
        assert lang.property('count') == 12 and lang.property('currentIndex') == 0
        lang.setProperty('currentIndex', 2)
        hint.setProperty('text', '语气轻快')
        assert lang.property('currentValue') == 'chinese'
        QTest.keyClick(main, Qt.Key_Escape)
        wait(lambda:not lang.isVisible(), 'Cancel did not close advanced options')
        assert not pet.config['speechLanguage'] and not pet.config['speechInstruct']
        click('desktopPetAdvancedSpeechButton')
        wait(lang.isVisible, 'Advanced options did not reopen')
        assert lang.property('currentIndex') == 0 and not hint.property('text')
        lang.setProperty('currentIndex', 2)
        hint.setProperty('text', '语气轻快')
        click('desktopPetAdvancedSave')
        wait(lambda:not lang.isVisible() and pet.config['speechLanguage']=='chinese', 'Saving failed')
        assert pet.config['speechInstruct']=='语气轻快'
        assert 'language' not in data['multimodal']['speech']
        data['providers'][0]['pluginId']='other-tts'
        invoke(settings, 'refresh')
        wait(lambda:not button.isVisible(), 'Qwen speech options leaked to another plugin')
    finally:
        data['providers'], data['multimodal'] = original
        pet.configure({'speechEngine':'bibibobo','speechLanguage':'','speechInstruct':''})
        invoke(settings, 'refresh')

def all_items():
    return pet.handle('listItems',{'status':'all'})['items']

def edit_item(item=None):
    invoke(find('desktopPetReminderManagerContent'),'beginEdit',item)

def fill_item(title,notes='',due=None):
    find('desktopPetReminderTitle').setProperty('text',title)
    find('desktopPetReminderNotes').setProperty('text',notes)
    find('desktopPetReminderTimed').setProperty('checked',due is not None)
    if due:
        find('desktopPetReminderDate').setProperty('text',due.strftime('%Y-%m-%d'))
        find('desktopPetReminderTime').setProperty('text',due.strftime('%H:%M'))

def reminder_settings_smoke():
    assert not find('desktopPetNewReminder'), 'Reminder settings must leave Widget settings'
    main.setProperty('page','chat')
    pet.openReminders('',False)
    wait(lambda:find('desktopPetReminderManagerContent') is not None,'Reminder manager did not load')
    settings=find('desktopPetReminderManagerContent')
    assert main.property('page')=='chat'

    click('desktopPetNewReminder')
    fill_item('  离线待办 <b>纯文本</b>  ','带取件码')
    click('desktopPetReminderSave')
    wait(lambda:len(all_items())==1,'QML create did not persist')
    item=all_items()[0]
    assert item['title']=='离线待办 <b>纯文本</b>' and item['dueAt'] is None
    edit_item(item);fill_item('未来提醒','编辑备注',datetime.now()+timedelta(days=3))
    click('desktopPetReminderSave')
    wait(lambda:all_items()[0]['title']=='未来提醒' and all_items()[0]['dueAt'] is not None,'QML update did not persist')
    item=all_items()[0]
    edit_item(item)
    click('desktopPetReminderDaily');assert settings.property('daily')
    click('desktopPetReminderTimeButton')
    picker=find('reminderDateTimePicker');assert picker.property('opened')
    find('reminderHourWheel').setProperty('currentIndex',9);find('reminderMinuteWheel').setProperty('currentIndex',15)
    click('reminderPickerAccept');assert find('desktopPetReminderTime').property('text')=='09:15'
    click('desktopPetReminderDateButton')
    find('reminderMonthWheel').setProperty('currentIndex',1)
    find('reminderYearWheel').setProperty('currentIndex',2028-picker.property('firstYear'))
    assert picker.property('daysInMonth')==29
    invoke(picker,'close')
    edit_item(item);find('desktopPetReminderDate').setProperty('text','2026-02-30')
    click('desktopPetReminderSave')
    assert settings.property('formError') and all_items()[0]['revision']==item['revision']
    assert find('desktopPetReminderDate').property('text')=='2026-02-30'
    edit_item(item);invoke(settings,'resolveLocalTime')
    candidates=variant(settings.property('localCandidates'))
    assert candidates and all(isinstance(row['epoch'],(int,float)) for row in candidates)
    for language in ('zh','en'):
        backend.setLanguage(language);QTest.qWait(80)
        # Use the existing settings scroll area to show the list and editor,
        # then capture the real window, including its opaque theme background.
        viewport=settings.parentItem()
        while viewport is not None:
            if viewport.metaObject().indexOfProperty('contentY')>=0:
                title=find('desktopPetReminderTitle')
                target=viewport.property('contentY')+title.mapToItem(viewport,QPointF()).y()-viewport.height()*.35
                maximum=max(0,viewport.property('contentHeight')-viewport.height())
                viewport.setProperty('contentY',max(0,min(maximum,target)))
                QTest.qWait(50)
                break
            viewport=viewport.parentItem()
        assert find('desktopPetReminderWindow').grabWindow().save(str(out/('reminder-manager-'+language+'.png')))
    backend.setLanguage('zh')
    main.setProperty('page','chat');pet.openReminders(item['id'],False)
    wait(lambda:main.property('page')=='chat' and (current:=find('desktopPetReminderManagerContent')) is not None and not current.property('editing') and not current.property('completedFilter'),'Reminder view did not open the home page')
    pet.openReminders('',True)
    wait(lambda:(current:=find('desktopPetReminderManagerContent')) is not None and current.property('editing') and current.property('editId')=='','New-item navigation did not open the form')
    settings=find('desktopPetReminderManagerContent')
    click('desktopPetReminderCancel')
    click('desktopPetReminderComplete_'+item['id'])
    wait(lambda:all_items()[0]['completed'],'QML complete did not persist')
    invoke(settings,'refresh');QTest.qWait(1200)
    visible=variant(settings.property('items'))
    assert len(visible)==1 and visible[0]['completed'],'Completed row disappeared before leaving the list'
    assert find('desktopPetReminderTitle_'+item['id']).property('font').strikeOut()
    assert find('desktopPetReminderComplete_'+item['id']).property('enabled') is True
    assert not find('desktopPetReminderDelete_'+item['id']).isVisible()
    click('desktopPetReminderComplete_'+item['id'])
    wait(lambda:not all_items()[0]['completed'],'Checked row could not be restored in place')
    assert len(variant(settings.property('items')))==1
    click('desktopPetReminderComplete_'+item['id'])
    click('desktopPetNewReminder');click('desktopPetReminderCancel')
    wait(lambda:not variant(settings.property('items')),'Completed row survived page navigation')
    click('desktopPetCompletedFilter')
    wait(lambda:len(variant(settings.property('items')))==1 and variant(settings.property('items'))[0]['completed'],'Completed filter did not refresh')
    click('desktopPetReminderComplete_'+item['id'])
    wait(lambda:not variant(settings.property('items')),'Restored row remained on the completed page')
    click('desktopPetOpenFilter')
    wait(lambda:len(variant(settings.property('items')))==1,'Restored row was absent from the open page')
    click('desktopPetReminderComplete_'+item['id']);click('desktopPetCompletedFilter')
    edit_item(all_items()[0])
    assert not find('desktopPetReminderTitle').property('readOnly')
    assert not find('desktopPetReminderNotes').property('readOnly')
    assert find('desktopPetReminderTimed').property('enabled') and find('desktopPetReminderSave').isVisible()
    find('desktopPetReminderTitle').setProperty('text','完成后修改文字')
    click('desktopPetReminderSave')
    wait(lambda:all_items()[0]['title']=='完成后修改文字','Completed text edit was not saved')
    assert all_items()[0]['completed'],'Editing only text reopened a completed item'
    edit_item(all_items()[0]);fill_item('重新设置的提醒','新的备注',datetime.now()+timedelta(days=5))
    click('desktopPetReminderSave')
    wait(lambda:not all_items()[0]['completed'],'Rescheduling did not reopen the completed reminder')
    assert not settings.property('completedFilter')
    click('desktopPetReminderComplete_'+item['id'])
    wait(lambda:variant(settings.property('items'))[0]['completed'],'Recompleted row was not retained')
    find('desktopPetReminderWindow').close()
    pet.openReminders('',False)
    wait(lambda:find('desktopPetReminderWindow').isVisible() and not variant(settings.property('items')),'Completed row survived closing and reopening')
    click('desktopPetCompletedFilter')
    click('desktopPetReminderDelete_'+item['id']);dialog=find('desktopPetDeleteReminderDialog');invoke(dialog,'accepted')
    wait(lambda:not all_items(),'Confirmed deletion did not persist')
    invoke(dialog,'close')
    open_item=pet.handle('createItem',{'title':'保留未完成'})['item']
    for title in ('已完成一','已完成二'):
        completed=pet.handle('createItem',{'title':title})['item']
        pet.handle('completeItem',{'id':completed['id']})
    invoke(settings,'refresh');QTest.qWait(80)
    click('desktopPetClearCompleted');invoke(dialog,'rejected')
    assert len(all_items())==3,'Cancelling clear removed reminders'
    click('desktopPetClearCompleted');invoke(dialog,'accepted')
    wait(lambda:len(all_items())==1,'Clear completed did not remove both items')
    assert all_items()[0]['id']==open_item['id'],'Clear completed removed an open item'
    pet.handle('deleteItem',{'id':open_item['id']})
    invoke(dialog,'close');click('desktopPetOpenFilter')
    find('desktopPetReminderWindow').close()
    main.setProperty('page','settings')

def reminder_card_smoke():
    clock=[datetime.now(timezone.utc).replace(second=0,microsecond=0)]
    pet.reminders.clock=lambda:clock[0]
    pet.ui('configure',{'paused':True})
    due=(clock[0]+timedelta(minutes=2)).isoformat()
    item=pet.handle('createItem',{'title':'提醒 <b>纯文本</b>','dueAt':due})['item']
    clock[0]+=timedelta(minutes=2);pet.reminders.check()
    card=window.findChild(QObject,'desktopPetReminderCard')
    wait(lambda:card.isVisible(),'Paused animation suppressed reminder card')
    view_button=card.findChild(QObject,'desktopPetReminderView')
    view_point=view_button.mapToScene(view_button.boundingRect().center()).toPoint()
    wait(lambda:window.mask().contains(view_point),'Reminder view button is outside the input region')
    dot=window.findChild(QObject,'desktopPetReminderUnreadDot');assert dot is not None and dot.isVisible()
    assert window.findChild(QObject,'reminderTimeout') is None
    QTest.qWait(8200)
    assert card.isVisible() and dot.isVisible(),'Unread reminder disappeared before being viewed'
    assert not window.property('caption')
    pet.reaction.emit('不应补播的旧台词');assert not window.property('caption')
    for language in ('zh','en'):
        backend.setLanguage(language)
        rendered={}
        def capture_rendered_pet():
            animation=window.findChild(QObject,'desktopPetAnimation')
            if animation is None or not animation.property('ready') or animation.property('paintedHeight')<=0:
                return False
            # grabWindow renders the actual scene. Ready alone does not establish
            # that the asynchronously decoded pet has reached the screenshot.
            window.requestUpdate()
            image=window.grabWindow()
            if image.isNull() or not card.isVisible():return False
            scale=image.height()/window.height()
            below_card=int((card.y()+card.height()+2)*scale)
            pixels=sum(image.pixelColor(x,y).alpha()>0
                       for y in range(max(0,below_card),image.height(),2)
                       for x in range(0,image.width(),2))
            if not pixels:return False
            rendered.update(image=image,petPixels=pixels)
            return True
        wait(capture_rendered_pet,'Reminder '+language+' screenshot has no rendered pet below the card')
        assert rendered['image'].save(str(out/('reminder-card-'+language+'.png')))
        print('Reminder card screenshot '+language+': '+str(rendered['petPixels'])+' nontransparent pet samples below card')
    backend.setLanguage('zh')
    stale=item['revision']
    pet.handle('updateItem',{'id':item['id'],'title':'更新后的标题'})
    pet.completeReminder(item['id'],stale)
    assert not pet.handle('getItem',{'id':item['id']})['item']['completed']
    pet.openReminders(item['id'],False)
    wait(lambda:not card.isVisible() and not dot.isVisible(),'Viewed reminder retained unread badge')
    assert not find('desktopPetReminderManagerContent').property('editing'),'View opened the editor'
    assert not find('desktopPetReminderManagerContent').property('completedFilter'),'View opened completed page'
    due_title=find('desktopPetReminderTitle_'+item['id']);assert due_title
    assert due_title.property('color')==menu_object(due_title,'Theme.danger'),'Overdue title is not red'

    pet.handle('deleteItem',{'id':item['id']})
    due=(clock[0]+timedelta(minutes=2)).isoformat()
    ids=[pet.handle('createItem',{'title':title,'dueAt':due})['item']['id'] for title in ('合并提醒一','合并提醒二')]
    clock[0]+=timedelta(minutes=2);pet.reminders.check()
    wait(lambda:len(pet.reminderCard)==2 and card.isVisible(),'Due items did not merge into one card')
    invoke(window.findChild(QObject,'desktopPetReminderView'),'clicked')
    wait(lambda:not card.isVisible() and find('desktopPetReminderWindow').isVisible(),'View card did not open manager and dismiss')
    pet.reminders.check();assert not card.isVisible(),'Processed reminders replayed'
    for identifier in ids:pet.handle('deleteItem',{'id':identifier})
    pet.reminders.clock=lambda:datetime.now(timezone.utc)
    pet.ui('configure',{'paused':False})

try:
    window_loader=main.findChild(QObject,'desktopPetWindowLoader')
    assert pet.running and pet.visible and pet.config['alwaysOnTop']
    wait(lambda:window_loader.property('item') is not None,'Pet did not show on a fresh profile')
    assert window_loader.property('item').flags() & Qt.WindowStaysOnTopHint
    pet.ui('hide',{})
    wait(lambda:window_loader.property('item') is None,'Hidden pet retained its window')
    # Select the real Widget settings page, not a test-only control surface.
    main.setProperty('settingsTab',7);main.setProperty('page','settings');QTest.qWait(150)
    page=find('desktopPluginsPage');page.setProperty('selectedId','desktop-pet')
    wait(lambda:find('desktopPetSettings') is not None,'Pet settings did not load')
    wait(lambda:find('desktopPetAppearancePicker').property('count')==len(pet.appearances),'Appearance list did not load')
    advanced_speech_smoke()
    assert {'yanami','komari','tiara','whale-girl'} <= {row['id'] for row in pet.appearances}
    assert 'doubao' not in {row['id'] for row in pet.appearances}
    assert all(row['builtin'] for row in pet.appearances)
    pet.ui('selectAppearance',{'id':'whale-girl'})
    main.grabWindow().save(str(out/'settings.png'))
    reminder_settings_smoke()
    page=find('desktopPluginsPage')
    settings_loader=find('desktopPluginSettingsLoader')
    for identifier in ('git-viewer','file-tree','desktop-pet','git-viewer','desktop-pet'):
        page.setProperty('selectedId',identifier);QTest.qWait(50)
        if identifier=='desktop-pet':
            wait(lambda:find('desktopPetSettings') is not None,'Pet settings did not reload')
            assert settings_loader.isVisible() and settings_loader.height()>0
        else:
            assert not settings_loader.isVisible() and settings_loader.property('item') is None,'Inactive settings reserved a blank area'
            divider=find('desktopPluginSettingsDivider');heading=find('desktopPluginReadmeHeading')
            assert 0<=heading.y()-divider.y()-divider.height()<30,'Widget description was pushed down by an empty settings container'
    pet.ui('selectAppearance',{'id':'yanami'})
    pet.ui('show',{})
    wait(lambda:main.findChild(QObject,'desktopPetWindow') is not None,'Pet window did not load')
    window=main.findChild(QObject,'desktopPetWindow')
    loader=window.findChild(QObject,'desktopPetAnimationLoader')
    wait(lambda:window.isVisible() and window.findChild(QObject,'desktopPetAnimation') is not None,'Pet did not show')
    animation=window.findChild(QObject,'desktopPetAnimation')
    wait(lambda:animation.property('ready'),'Animation did not decode')
    assert window.property('usePuppet') and animation.property('face') == 'smile'
    assert animation.property('loaded') == menu_object(animation, 'rig.layers.length')
    assert menu_object(animation, 'rig.layers.length') >= 40
    # Sample the live 2.5D rig pose channels. A static image cannot pass this test.
    poses = []
    for _ in range(22):
        QTest.qWait(50)
        poses.append([
            menu_object(animation, 'pose.headY'),
            menu_object(animation, 'pose.armLAng'),
            menu_object(animation, 'pose.armRAng'),
            menu_object(animation, 'pose.skirt'),
            menu_object(animation, 'pose.legDropY'),
            menu_object(animation, 'pose.legLAng'),
        ])
    movement = [max(v) - min(v) for v in zip(*poses)]
    assert movement[0] > 1.5 and min(movement[1:3]) > 0.2 and movement[3] > 0.15, movement
    assert max(movement[4:]) < 0.05, 'Slipping soles: ' + str(movement)
    wait(lambda:window.mask().boundingRect().height()>50,'Yanami input region did not load')
    region=window.mask()
    sprite=region.boundingRect()
    assert region.contains(sprite.center()),'Yanami cannot receive input on the character'
    assert not region.contains(QPoint(window.width()//2,50)),'Invisible area above Yanami accepts input'
    assert not region.contains(QPoint(20,sprite.center().y())),'Invisible area left of Yanami accepts input'
    assert not region.contains(QPoint(window.width()-20,sprite.center().y())),'Invisible area right of Yanami accepts input'
    window.grabWindow().save(str(out/'yanami-idle.png'))
    QTest.mouseMove(window,sprite.center()-QPoint(24,0))
    wait(lambda:animation.property('eyeOffset').x() < 0,'Eyes did not follow the pointer to the left')
    QTest.mouseMove(window,sprite.center()+QPoint(24,0))
    wait(lambda:animation.property('eyeOffset').x() > 0,'Eyes did not follow the pointer to the right')
    QTest.mouseMove(window,QPoint(0,0))
    picker=window.findChild(QObject,'desktopPetExpressionPicker')
    pet_menu=window.findChild(QObject,'desktopPetContextMenu')
    menu_object(window,'openContextMenu(Qt.point(70,140))')
    wait(lambda:pet_menu.property('opened'),'Pet menu did not open')
    assert window.findChild(QObject,'desktopPetExpressionsAction') is None,'Manual expression menu entry should be removed'
    pet_menu.dismiss()
    wait(lambda:not pet_menu.property('visible'),'Pet menu did not close')
    pet.ui('configure',{'paused':True})
    faces=variant(picker.property('faces'))
    assert len(faces)==13 and len({row[0] for row in faces})==13
    assert {'playful','happy','laugh','wink','adore','proud','sleepy'}.isdisjoint({row[0] for row in faces})
    rendered=[]
    for name,*_ in faces:
        window.setProperty('chosenExpression',name)
        wait(lambda:animation.property('face')==name,'Missing expression '+name)
        frame=window.grabWindow()
        assert not frame.isNull() and all(frame!=old for old in rendered), name
        rendered.append(frame)
    window.setProperty('chosenExpression','')
    for state,face in [('thinking','thinking'),('working','focused'),('waiting','expect'),('done','amazed'),('error','nervous')]:
        pet.motion.state=state;pet.changed.emit()
        wait(lambda:animation.property('ready') and animation.property('face')==face,'Yanami did not react to '+state)
        window.grabWindow().save(str(out/('yanami-'+state+'.png')))
    # Live Soul <-> 2.5D expression sync: soulState emotions drive idle expressions and revert cleanly when disabled.
    pet.motion.state='idle';pet.changed.emit()
    pet.ui('configure',{'soulEnabled':True})
    assistant=pet.assistant
    pet_record=backend.desktopPlugins.global_agents.ensure(backend.desktopPlugins.global_agents.pet_assistant_id)
    for emo,deltas,expected_faces in [
        ('shy',{'mood_delta':0,'energy_delta':0,'bond_delta':0},('shy',)),
        ('sleepy',{'mood_delta':0,'energy_delta':-5,'bond_delta':0},('thinking',)),
        ('disgust',{'mood_delta':-22,'energy_delta':0,'bond_delta':-10},('angry','pouting')),
    ]:
        res=assistant.record_soul_note(pet_record,{'binding':assistant.binding,'emotion':emo,'inner_thought':'smoke',**deltas})
        assert res.get('ok'), res
        wait(lambda expected=expected_faces:animation.property('face') in expected,'Soul emotion did not sync to Yanami expression: '+emo)
    # While disgusted/upset, background thinking/working/waiting/done transitions must NOT flash cheerful expressions.
    for state in ('thinking','working','waiting','done'):
        pet.motion.state=state;pet.changed.emit()
        wait(lambda:animation.property('face') in ('angry','pouting'),'Disgust face was overridden by '+state)
    # Speaking while disgusted/angry must use neutral "oh" lip-sync, never a smiling "open"/"wide" mouth.
    pet.motion.state='idle';pet.changed.emit()
    pet.ui('configure',{'paused':False})
    pet.assistant.speak_reply('……说不过就骂人？恼羞成怒') if hasattr(pet.assistant,'speak_reply') else None
    window.setProperty('assistantCaption',True)
    window.setProperty('caption','……说不过就骂人？恼羞成怒')
    window.setProperty('revealedCaption','……说不过就骂人')
    QTest.qWait(120)
    assert animation.property('face') in ('angry','pouting'), animation.property('face')
    assert menu_object(animation,'pose.mouthId') in ('pout','oh'), menu_object(animation,'pose.mouthId')
    window.setProperty('assistantCaption',False)
    window.setProperty('caption','')
    window.setProperty('revealedCaption','')
    pet.ui('configure',{'paused':True})
    pet.ui('configure',{'soulEnabled':False})
    wait(lambda:animation.property('face')=='smile','Disabling soul did not restore default smile expression')
    # Live 2.5D Yanami ignores rareIdle GIF swaps so its art style stays consistent.
    pet.motion.state='idle';pet._rare_idle=True;pet.changed.emit()
    QTest.qWait(60)
    assert window.property('usePuppet') and not pet.state['rareIdle']
    pet._rare_idle=False;pet.changed.emit()
    live_state_faces = [('idle', 'smile'), ('thinking', 'thinking'), ('working', 'focused'),
                        ('waiting', 'expect'), ('done', 'amazed'), ('error', 'nervous')]
    def wait_live_appearance(identifier):
        wait(lambda: window.property('usePuppet')
             and pet.state['appearance'] == identifier
             and pet.state['liveVersion'] == 2
             and window.findChild(QObject, 'desktopPetAnimation') is not None,
             f'{identifier} live puppet did not activate')
        anim = window.findChild(QObject, 'desktopPetAnimation')
        wait(lambda: shiboken6.isValid(anim)
             and anim.property('ready')
             and anim.property('appearanceId') == identifier
             and str(anim.property('resolvedAtlas')).endswith(f'/{identifier}/live/atlas.png'),
             f'{identifier} live rig did not decode')
        assert anim.property('loaded') == menu_object(anim, 'rig.layers.length')
        assert menu_object(anim, 'rig.layers.length') >= 40
        return anim
    pet.ui('selectAppearance',{'id':'whale-girl'})
    pet.ui('configure',{'paused':False})
    animation=wait_live_appearance('whale-girl')
    reminder_card_smoke()
    pet.ui('selectAppearance',{'id':'komari'})
    animation=wait_live_appearance('komari')
    first_head_y=menu_object(animation,'pose.headY')
    wait(lambda:abs(menu_object(animation,'pose.headY')-first_head_y)>0.01,'Komari live rig is static')
    pet.ui('configure',{'paused':True})
    for state,face in live_state_faces:
        pet.motion.state=state;pet.changed.emit()
        wait(lambda expected=face:animation.property('ready') and animation.property('face')==expected,'Komari state did not react: '+state)
        window.grabWindow().save(str(out/('komari-'+state+'.png')))
    pet.motion.state='idle';pet._rare_idle=True;pet.changed.emit()
    QTest.qWait(40)
    assert window.property('usePuppet') and not pet.state['rareIdle']
    pet._rare_idle=False;pet.changed.emit()
    pet.ui('selectAppearance',{'id':'whale-girl'})
    animation=wait_live_appearance('whale-girl')
    pet.ui('configure',{'paused':True})
    for state,face in live_state_faces:
        pet.motion.state=state;pet.changed.emit()
        wait(lambda expected=face:animation.property('ready') and animation.property('face')==expected,'Whale state did not react: '+state)
        window.grabWindow().save(str(out/('whale-'+state+'.png')))
    pet.ui('selectAppearance',{'id':'tiara'})
    animation=wait_live_appearance('tiara')
    for state,face in live_state_faces:
        pet.motion.state=state;pet.changed.emit()
        wait(lambda expected=face:animation.property('ready') and animation.property('face')==expected,'Tiara state did not react: '+state)
        window.grabWindow().save(str(out/('tiara-'+state+'.png')))
    pet.motion.state='idle';pet._rare_idle=True;pet.changed.emit()
    QTest.qWait(40)
    assert window.property('usePuppet') and not pet.state['rareIdle']
    pet._rare_idle=False;pet.changed.emit()
    pet.ui('configure',{'paused':False})
    window.grabWindow().save(str(out/'pet.png'))
    pet.ui('configure',{'paused':True});QTest.qWait(100)
    frozen_head_y=menu_object(animation,'pose.headY');QTest.qWait(200)
    assert menu_object(animation,'pose.headY')==frozen_head_y,'Pause did not stop playback'
    pet.ui('configure',{'paused':False})
    pointer=window.findChild(QObject,'desktopPetPointer')
    point=pointer.mapToScene(pointer.boundingRect().center()).toPoint()
    QTest.mouseClick(window,Qt.LeftButton,Qt.NoModifier,point)
    wait(lambda:bool(window.property('caption')),'Click interaction did not respond')
    bubble=window.findChild(QObject,'desktopPetSpeechBubble')
    assert bubble is not None
    sound_toggle=window.findChild(QObject,'desktopPetSpeechSoundToggle')
    assert not sound_toggle.property('visible'),'Silent reactions should not show a sound button'
    for size in (96,192,320):
        pet.ui('configure',{'size':size});QTest.qWait(60)
        picture_top=loader.y()+loader.height()-animation.property('paintedHeight')*(1-pet.state['contentTop'])
        bottom=bubble.y()+bubble.height()
        assert 0<=picture_top-bottom<=24,'Speech bubble detached from the painted pet'
    window.grabWindow().save(str(out/'whale-speech.png'))
    with patch.object(pet._voice,'play',return_value=[0,1000,2000]) as play, \
            patch.object(pet._voice,'stop',wraps=pet._voice.stop) as stop:
        pet.assistantSpeech.emit('你好呀')
        wait(lambda:sound_toggle.property('visible'),'Assistant bubble did not show its sound button')
        speech_timer=window.findChild(QObject,'desktopPetSpeechTimer')
        assert speech_timer.property('interval')>=pet.speechDuration('你好呀')+2500
        assert sound_toggle.property('glyph')=='audio-volume'
        assert play.call_count==1
        with patch.object(pet, 'active_voice_pack') as pack, patch.object(pet._voice, 'play_clip') as clip:
            pack.return_value.select.return_value = {'cn': '背景回应'}
            before = stop.call_count
            pet.interact('hover')
            for state in ('done', 'idle'):
                pet._activity['state'] = state
                pet.changed.emit()
                assert window.property('assistantCaption') and window.property('caption') == '你好呀'
            assert stop.call_count == before
            clip.assert_not_called()
        window.grabWindow().save(str(out/'speech-enabled.png'))
        sound_point=sound_toggle.mapToScene(sound_toggle.boundingRect().center()).toPoint()
        stopped=stop.call_count
        QTest.mouseClick(window,Qt.LeftButton,Qt.NoModifier,sound_point)
        assert not pet.config['speechSoundEnabled'] and stop.call_count>stopped,'Muting did not stop playback'
        assert sound_toggle.property('glyph')=='audio-muted'
        wait(lambda:window.property('revealedCaption')=='你好呀','Caption stopped typing after muting')
        window.grabWindow().save(str(out/'speech-muted.png'))
        pet.assistantSpeech.emit('你听好')
        assert sound_toggle.property('visible') and play.call_count==1,'Muted reply should still offer the toggle'
        sound_point=sound_toggle.mapToScene(sound_toggle.boundingRect().center()).toPoint()
        QTest.mouseClick(window,Qt.LeftButton,Qt.NoModifier,sound_point)
        assert pet.config['speechSoundEnabled'] and sound_toggle.property('glyph')=='audio-volume'
        assert play.call_count==1,'Unmuting replayed a caption already on screen'
        pet.assistantSpeech.emit('你好呀')
        assert play.call_count==2,'Next reply did not play after unmuting'
    # Exercise the real asynchronous failure path with no physical output.
    from unittest.mock import Mock
    item = dict(cn='短句', duration_sec=1.0, envelope=[{'open': .5}], path=ROOT / 'missing-clip.ogg')
    with patch.object(pet, 'active_voice_pack', return_value=Mock(select=Mock(return_value=item))), \
            patch.object(pet._voice, '_sink', Mock()), patch.object(pet._voice, '_format', (48000, 1, (0, 2))), \
            patch('app.pet_voice.decoder_available', return_value=True):
        pet.assistantSpeech.emit('继续显示')
        wait(lambda:window.property('revealedCaption')=='继续显示', 'Decode failure froze caption')
        wait(lambda:not window.property('caption'), 'Failed clip left bubble open')
        pet.reaction.emit('短句')
        pet.speechClipStarted.emit('短句', 5560)
        assert speech_timer.property('interval') >= 6060
        pet.reaction.emit('')
    # Identical rows fit the full text area but not the shortened first line.
    # Expect the first to wrap, and the row after the explicit newline to fit.
    speech_text = window.findChild(QObject, 'desktopPetSpeechText')
    assert min(sound_toggle.width(), sound_toggle.height()) >= 24
    pet.ui('configure', {'size': 96})
    QTest.qWait(60)
    metrics = QFontMetricsF(speech_text.property('font'))
    row = 'W' * int((window.width() - 26) / metrics.horizontalAdvance('W'))
    sample = row + '\n' + row
    with patch.object(pet._voice, 'play', return_value=[0] * len(sample)):
        pet.assistantSpeech.emit(sample)
        wait(lambda: window.property('revealedCaption') == sample, 'Short reply did not render')
        QTest.qWait(60)
        assert speech_text.property('lineCount') == 3, 'Only the first line should wrap around the speaker'
        assert speech_text.y() + speech_text.height() <= bubble.height() - 7
        window.grabWindow().save(str(out / 'speech-wrap.png'))
        pet.assistantSpeech.emit('')
    # Long multi-line assistant speech must render completely with zero ellipsis
    # truncation and expand window headroom upward without moving the pet, even
    # on headless runners without wide CJK fonts installed.
    pet.ui('configure', {'size': 192}); QTest.qWait(80)
    base_y, base_h = window.y(), window.height()
    long_reply = (
        '我已经帮你把所有相关模块、接口参数和历史日志都完整排查了一遍，\n'
        '目前核心功能运行正常，\n'
        '只剩最后一项缓存开关需要你确认，\n'
        '接下来我会按步骤分条说明，\n'
        '把具体改动依次发给你！'
    )
    pet.assistantSpeech.emit(long_reply)
    initial_bubble_size = (bubble.width(), bubble.height())
    wait(lambda: window.property('revealedCaption') == long_reply, 'Long reply did not finish revealing')
    QTest.qWait(60)
    assert (bubble.width(), bubble.height()) == initial_bubble_size, 'Typing resized the speech bubble'
    assert not speech_text.property('truncated'), 'Speech bubble truncated long text with ellipsis'
    assert speech_text.property('lineCount') > 4, f'Expected >4 wrapped lines, got {speech_text.property("lineCount")}'
    assert bubble.y() >= 4 and bubble.y() + bubble.height() <= window.height(), 'Long speech bubble clipped'
    picture_top = loader.y() + loader.height() - animation.property('paintedHeight') * (1 - pet.state['contentTop'])
    assert 0 <= picture_top - (bubble.y() + bubble.height()) <= 24, 'Long speech bubble overlapped or detached from pet'
    assert window.y() + window.height() == base_y + base_h, 'Expanding bubble shifted the pet vertically'
    window.grabWindow().save(str(out/'long-speech-full.png'))
    pet.assistantSpeech.emit('')
    wait(lambda: not bubble.property('visible') and window.height() == base_h, 'Window did not restore base height')
    assert window.y() == base_y, f'Window Y drifted after clearing long bubble: {window.y()} vs {base_y}'
    original=(window.x(),window.y())
    QCursor.setPos(window.mapToGlobal(point))
    QTest.mousePress(window,Qt.LeftButton,Qt.NoModifier,point)
    QCursor.setPos(window.mapToGlobal(point+QPoint(-25,-15)))
    QTest.mouseMove(window,point+QPoint(-25,-15),30)
    QTest.mouseRelease(window,Qt.LeftButton,Qt.NoModifier,point)
    assert (window.x(),window.y())!=original,'Drag did not move window'
    QTest.mouseClick(window,Qt.RightButton,Qt.NoModifier,point)
    menu=window.findChild(QObject,'desktopPetContextMenu')
    wait(lambda:menu.property('opened'),'Context menu did not open')
    menu.close()
    wait(lambda:not menu.property('visible'),'Context menu did not close')
    pet.ui('configure',{'size':96});QTest.qWait(100)
    point=pointer.mapToScene(pointer.boundingRect().center()).toPoint()
    for theme in ('white','dark','yanami'):
        backend.setTheme(theme)
        menu.open();wait(lambda:menu.property('opened'),'Themed menu did not open')
        wait(lambda:menu.property('opacity')>.98,'Menu animation did not become visible')
        assert menu.property('width')>window.width(),'Menu squeezed into the small pet window'
        assert menu.property('height')>window.height(),'Menu clipped to the small pet window'
        QTest.qWait(150)
        menu_object(menu,'contentItem.Window.window').grabWindow().save(str(out/('menu-'+theme+'.png')))
        menu.close();wait(lambda:not menu.property('visible'),'Menu did not close')
    pet.ui('configure',{'size':192});QTest.qWait(100)
    point=pointer.mapToScene(pointer.boundingRect().center()).toPoint()
    restored=[]
    pet.restoreRequested.connect(lambda:restored.append(True))
    area=window.screen().availableGeometry()
    saved_position=window.position()
    for x in (area.left(),area.right()-window.width()+1):
        for y in (area.top(),area.bottom()-window.height()+1):
            window.setPosition(x,y)
            menu_object(window,f'openContextMenu(Qt.point({point.x()}, {point.y()}))')
            wait(lambda:menu.property('opened'),'Edge menu did not open')
            wait(lambda:menu.property('opacity')>.98,'Edge menu did not become visible')
            assert_menu_on_screen(menu,area)
            edge_submenu=menu_object(menu,'menuAt(7)')
            menu_object(menu,'itemAt(7).click()')
            wait(lambda:edge_submenu.property('opened'),'Edge submenu did not open')
            assert_menu_on_screen(edge_submenu,area)
            edge_submenu.dismiss()
            wait(lambda:not menu.property('visible') and not edge_submenu.property('visible'),'Edge menus did not close')
    window.setPosition(saved_position)
    sound_index=next(i for i in range(menu.property('count'))
                     if menu_object(menu,f'itemAt({i}).objectName')=='desktopPetSoundAction')
    for enabled,label in ((True,'静音'),(False,'启用声音')):
        open_pet_menu()
        sound_action=menu_object(menu,f'itemAt({sound_index})')
        assert menu_object(menu,f'itemAt({sound_index+1}).text')==menu_object(menu,'I18n.t("隐藏桌面伴侣")')
        assert sound_action.property('text')==menu_object(menu,f'I18n.t("{label}")')
        assert pet.config['speechSoundEnabled'] is enabled
        activate_menu_item(menu,sound_index)
        assert pet.config['speechSoundEnabled'] is not enabled,'Menu did not change the speech setting'
    for toggle in range(50):
        open_pet_menu()
        pinned=pet.config['alwaysOnTop']
        activate_menu_item(menu,6)
        assert pet.config['alwaysOnTop'] is not pinned,'Pin menu action did not toggle the pet'
        open_pet_menu()
        # The first row used to be covered by the pet on Windows.
        activate_menu_item(menu,0)
        assert len(restored)==toggle+1,'Top menu row did not activate'
    open_pet_menu()
    paused=pet.config['paused']
    activate_menu_item(menu,5)
    assert pet.config['paused'] is not paused,'Pause menu action did not respond'
    open_pet_menu()
    size_menu=menu_object(menu,'menuAt(7)')
    menu_object(menu,'itemAt(7).click()')
    wait(lambda:size_menu.property('opened'),'Size submenu did not open')
    assert menu_object(size_menu,'itemAt(3).checked'),'Current pet size was not marked'
    activate_menu_item(size_menu,5)
    wait(lambda:pet.config['size']==256 and window.width()==288,'Size menu did not resize pet')
    wait(lambda:not menu.property('visible'),'Size selection did not dismiss the menu')
    stored=json.loads(backend.desktopPlugins.registry.read_text(encoding='utf-8'))
    assert stored['config']['desktop-pet']['size']==256,'Size selection did not persist'
    point=pointer.mapToScene(pointer.boundingRect().center()).toPoint()
    open_pet_menu()
    menu_object(menu,'itemAt(7).click()')
    wait(lambda:size_menu.property('opened'),'Size submenu did not reopen')
    assert menu_object(size_menu,'itemAt(5).checked'),'New pet size was not marked'
    wait(lambda:size_menu.property('opacity')>.98,'Size submenu animation did not finish')
    menu_object(size_menu,'contentItem.Window.window').grabWindow().save(str(out/'menu-size.png'))
    activate_menu_item(size_menu,3)
    wait(lambda:pet.config['size']==192 and window.width()==224,'Default size did not restore')
    wait(lambda:not menu.property('visible'),'Size selection did not dismiss the menu')
    point=pointer.mapToScene(pointer.boundingRect().center()).toPoint()
    open_pet_menu()
    appearance_menu=menu_object(menu,'menuAt(4)')
    menu_object(menu,'itemAt(4).click()')
    wait(lambda:appearance_menu.property('opened'),'Appearance submenu did not open')
    assert menu_object(appearance_menu,'contentItem.Window.window.flags & Qt.WindowStaysOnTopHint'),'Appearance submenu lost its explicit stay-on-top flag'
    activate_menu_item(appearance_menu,0)
    wait(lambda:not menu.property('visible'),'Appearance selection did not dismiss the menu')
    assert pet.config['appearance']==pet.appearances[0]['id'],'Appearance submenu selection did not respond'
    open_pet_menu()
    reminder_menu=window.findChild(QObject,'desktopPetReminderMenu')
    menu_object(menu,'itemAt(1).click()')
    wait(lambda:reminder_menu.property('opened'),'Reminder submenu did not open')
    assert menu_object(reminder_menu,'contentItem.Window.window.flags & Qt.WindowStaysOnTopHint'),'Reminder submenu lost its explicit stay-on-top flag'
    invoke(reminder_menu.findChild(QObject,'desktopPetReminderNewMenu'),'clicked')
    wait(lambda:not menu.property('visible'),'New reminder did not dismiss the menu')
    wait(lambda:(current:=find('desktopPetReminderManagerContent')) is not None and current.property('editing') and current.property('editId')=='','Reminder submenu did not open the new-item form')
    pet.ui('hide',{})
    wait(lambda:window_loader.property('item') is None,'Hidden pet retained decoder')
    assert pet.running and pet.timer.isActive()
    backend.desktopPlugins.setEnabled('desktop-pet',False)
    wait(lambda:not pet.running,'Disabled pet is still observing')
    assert find('desktopPluginSettingsLoader').property('item') is None
    relevant=[w for w in warnings if any(s in w for s in ('DesktopPet','desktop-pet','DesktopPlugin','ReminderDateTimePicker','ReferenceError','TypeError'))]
    assert not relevant,'\n'.join(relevant)
    assert not notification_calls,'Reminder UI used a task/native/tray notification sender'
    (out/'result.json').write_text(json.dumps({'settings':'passed','reminderCrud':'passed','localDateValidation':'passed','reminderNavigation':'passed','reminderCardStaleAndRemove':'passed','reminderBilingualScreenshots':'passed','notificationCalls':len(notification_calls),'animation':'passed','click':'passed','drag':'passed','contextMenu':'passed','pinToggles':50,'menuActionsAfterPinToggles':len(restored),'sizeSubmenu':'passed','appearanceSubmenu':'passed','reminderSubmenu':'passed','hiddenDecoderReleased':True,'warnings':relevant},indent=2),encoding='utf-8')
    print('Desktop pet offscreen Qt acceptance passed')
finally:
    backend.close()
    import shiboken6
    shiboken6.delete(engine)
    app.processEvents();temp.cleanup()
