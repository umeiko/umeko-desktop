"""Local artifact preview needs no WebEngine: render, bounded fallback, close and session isolation."""
import os,sys,tempfile,time
from unittest.mock import patch
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
os.environ.setdefault('QT_QPA_PLATFORM','offscreen');os.environ.setdefault('QT_QUICK_BACKEND','software')
from PySide6.QtCore import QCoreApplication,QEvent,QMetaObject,Qt,QPointF,QPoint,QTimer
from PySide6.QtTest import QTest
from main import create_application

with tempfile.TemporaryDirectory(prefix='umeko-document-ui-') as temporary:
    base=Path(temporary);os.environ['UMEKO_DATA_DIR']=str(base/'profile');os.environ['UMEKO_WEBVIEW_COMPONENT_DIR']=str(base/'missing-components')
    markdown=base/'Readme.md';markdown.write_text('# 交付物预览\n\n**Markdown 渲染**\n\n| 功能 | 状态 |\n| --- | --- |\n| 文档预览 | 完成 |\n\n![No network](http://127.0.0.1:1/never-fetch.png)\n',encoding='utf-8')
    code=base/'example.py';code.write_text('def hello(name):\n    # 用户产物\n    return f"Hello, {name}"\n',encoding='utf-8')
    large=base/'large.py'
    with large.open('wb') as stream:stream.write(b'print("hello")\n'*30000);stream.truncate(512*1024*1024)
    # Windows can already have the bundled engine; this fixture deliberately
    # verifies document previews without an initialized browser on every OS.
    with patch('app.webview.configure'):
        app,engine,controller=create_application()
    window=engine.rootObjects()[0];warnings=[];engine.warnings.connect(lambda es:warnings.extend(str(e) for e in es))
    assert not controller.webviewAvailable
    def find(name):
        pending=[window.contentItem()]
        while pending:
            item=pending.pop()
            if item.objectName()==name:return item
            if item.objectName()!='webSurfaceLoader':pending.extend(item.childItems())
        raise AssertionError(name)
    def find_all(prefix):
        pending=[window.contentItem()];found=[]
        while pending:
            item=pending.pop()
            if (item.objectName() or '').startswith(prefix):found.append(item)
            if item.objectName()!='webSurfaceLoader':pending.extend(item.childItems())
        return found
    def markdown_ready():
        return (controller.documentPreview.state.get('chunked') and not controller.documentPreview.state.get('busy')
                and not pane.property('moving') and any(i.property('length') for i in find_all('documentBlockText_')))
    def wait(check):
        for _ in range(400):
            # Give the Python reader a turn even when Qt has no UI events to dispatch.
            QTest.qWait(20)
            time.sleep(.005)
            if check():return
        raise AssertionError('Timeout: '+str(warnings))
    def click(name):
        item=find(name);QTest.mouseClick(window,Qt.LeftButton,Qt.NoModifier,item.mapToScene(item.boundingRect().center()).toPoint());QTest.qWait(150)
    def submit(path,kind):
        controller._handle_pi_event(controller._view,{'type':'tool','id':'document-'+path.name,'name':'submit_to_chatbox','state':'done','args':{'items':[{'path':str(path)}]},'media':[{'path':str(path),'title':path.name,'kind':kind}]})
    pane=find('webPane');web=find('webSurfaceLoader');loader=find('documentSurfaceLoader')
    submit(markdown,'markdown');wait(markdown_ready)
    assert pane.property('mode')=='document' and web.property('item') is None and loader.property('item') is not None
    assert all('<img' not in row.get('html','') for row in controller.documentPreview.blocks.rows)
    assert any('Markdown' in str(i.property('text')) for i in find_all('documentBlockText_'))
    # Neither the preview nor the chat reply draws Markdown images; the preview says so on screen.
    notice=find('documentTextOnlyNotice')
    assert notice.isVisible() and controller.documentPreview.state['textOnly']==['image'],notice.property('text')
    # An open preview follows edits on disk instead of keeping the first copy.
    markdown.write_text(markdown.read_text(encoding='utf-8').replace('# 交付物预览','# 交付物预览（第二版）'),encoding='utf-8')
    wait(lambda:markdown_ready() and any('第二版' in str(i.property('text')) for i in find_all('documentBlockText_')))
    output=ROOT/'artifacts/screenshots';output.mkdir(parents=True,exist_ok=True);assert window.grabWindow().save(str(output/'document-markdown.png'))
    # All settings entry points close the entire pane and unload its content.
    for entry in ('button','shortcut','direct'):
        wait(markdown_ready)
        before=pane.width()
        if entry=='button':click('settingsButton')
        elif entry=='shortcut':QTest.keyClick(window,Qt.Key_Comma,Qt.ControlModifier)
        else:window.setProperty('page','settings')
        assert window.property('page')=='settings'
        assert not pane.property('opened') and not pane.isVisible() and not find('webPaneResizeHandle').isVisible()
        assert controller.documentPreview.state=={}
        wait(lambda:loader.property('item') is None and not pane.property('moving'))
        assert pane.width()<0.5 and find('settingsPage').width()==find('mainArea').width()
        if entry=='button':assert window.grabWindow().save(str(output/'settings-preview-dismissed.png'))
        QTest.keyClick(window,Qt.Key_Escape)
        assert window.property('page')=='chat' and not pane.property('opened') and not pane.isVisible()
        QTest.qWait(150)  # Let the full-width chat delegates finish their layout.
        click('openChatbox_document-Readme.md_0')
        wait(markdown_ready)
        assert abs(pane.width()-before)<0.1
    # Regression: scrolling down past a table and back up in a short/medium Markdown
    # preview must never blank out content above the table or corrupt reused code blocks.
    table_md=base/'table-scroll.md'
    table_sections=['# 表格滚动回归\n\n顶部首段内容必须始终可见。']
    for i in range(1,28):
        table_sections.append(f'## 第 {i} 节\n\n这是第 {i} 节正文，用于撑开滚动高度并包含 **加粗** 与 `code_{i}`。')
        if i in (10,20):
            table_sections.append('| 列A | 列B |\n| --- | --- |\n'+'\n'.join(f'| r{i}_{r} | 说明 {r} |' for r in range(8)))
        if i%3==0:
            table_sections.append(f'```html\n<div data-id="{i}"><span>item {i}</span></div>\n```')
    table_md.write_text('\n\n'.join(table_sections),encoding='utf-8')
    submit(table_md,'markdown');wait(lambda:controller.documentPreview.state.get('path')==str(table_md) and markdown_ready())
    lv=find('documentBlockList');dpr=window.devicePixelRatio();sp=lv.mapToScene(QPointF(0,0))
    def preview_ink():
        img=window.grabWindow();bg=img.pixelColor(int(pane.mapToScene(QPointF(10,5)).x()*dpr),int(pane.mapToScene(QPointF(10,5)).y()*dpr))
        x0,x1=int((sp.x()+4)*dpr),int((sp.x()+lv.width()-22)*dpr)
        y0,y1=int((sp.y()+4)*dpr),int((sp.y()+lv.height()-8)*dpr)
        return sum(1 for y in range(y0,y1,4) for x in range(x0,x1,4)
                   if abs(img.pixelColor(x,y).red()-bg.red())+abs(img.pixelColor(x,y).green()-bg.green())+abs(img.pixelColor(x,y).blue()-bg.blue())>15)
    top_ink_before=preview_ink();assert top_ink_before>200,top_ink_before
    from PySide6.QtCore import Q_ARG,Q_RETURN_ARG
    for _ in range(160):
        QMetaObject.invokeMethod(lv,'scrollBy',Q_ARG('QVariant',120.0));QTest.qWait(4)
        if float(lv.property('contentY'))>=float(lv.property('originY'))+float(lv.property('contentHeight'))-float(lv.height())-2:break
    QTest.qWait(80)
    for _ in range(200):
        QMetaObject.invokeMethod(lv,'scrollBy',Q_ARG('QVariant',-120.0));QTest.qWait(4)
        if float(lv.property('contentY'))<=float(lv.property('originY'))+1:break
    QTest.qWait(100)
    top_ink_after=preview_ink();assert top_ink_after>200 and abs(top_ink_after-top_ink_before)<top_ink_before*0.25,(top_ink_before,top_ink_after)
    for ed in find_all('documentBlockText_'):
        parent=ed.parentItem()
        if parent and parent.property('code') and not parent.property('pooled'):
            plain=QMetaObject.invokeMethod(ed,'getText',Qt.DirectConnection,Q_RETURN_ARG(str),Q_ARG(int,0),Q_ARG(int,ed.property('length')))
            assert '<!DOCTYPE' not in plain and '<div data-id=' in plain,plain
    # A change on disk reloads the open preview in place: no busy page, same reading position.
    QMetaObject.invokeMethod(lv,'scrollBy',Q_ARG('QVariant',900.0));QTest.qWait(150)
    def top_block():
        return int(QMetaObject.invokeMethod(lv,'indexAt',Qt.DirectConnection,Q_RETURN_ARG(int),Q_ARG(float,0.0),Q_ARG(float,float(lv.property('contentY'))+1)))
    def top_offset():
        item=QMetaObject.invokeMethod(lv,'itemAtIndex',Qt.DirectConnection,Q_RETURN_ARG('QQuickItem*'),Q_ARG(int,top_block()))
        return float(lv.property('contentY'))-item.y()
    first_index,first_y=top_block(),top_offset();assert first_index>3,first_index
    busy_seen=[];controller.documentPreview.changed.connect(lambda:busy_seen.append(bool(controller.documentPreview.state.get('busy'))))
    def block_text():
        return ''.join(str(i.property('text')) for i in find_all('documentBlockText_'))
    table_md.write_text(table_md.read_text(encoding='utf-8')+'\n\n外部追加的一行。\n',encoding='utf-8')
    wait(lambda:controller.documentPreview.blocks.rowCount()>0 and any('外部追加' in r.get('text','') for r in controller.documentPreview.blocks.rows))
    QTest.qWait(200)
    assert not any(busy_seen),busy_seen
    assert top_block()==first_index and abs(top_offset()-first_y)<4,(first_index,top_block(),first_y,top_offset())
    # Delete and recreate (some editors save this way): the old view stays, then the new text appears.
    table_md.unlink();QTest.qWait(1200)
    assert controller.documentPreview.blocks.rowCount()>0 and not controller.documentPreview.state.get('error') and top_block()==first_index
    table_md.write_text('\n\n'.join(table_sections)+'\n\n重新创建后的内容。\n',encoding='utf-8')
    wait(lambda:any('重新创建' in r.get('text','') for r in controller.documentPreview.blocks.rows))
    assert not any(busy_seen)
    QTest.qWait(200)
    # The top edge in the 8 px spacing between two blocks: the position still comes back.
    def item_y(index):
        return QMetaObject.invokeMethod(lv,'itemAtIndex',Qt.DirectConnection,Q_RETURN_ARG('QQuickItem*'),Q_ARG(int,index)).y()
    gap_index=top_block()+1;lv.setProperty('contentY',item_y(gap_index)-4);QTest.qWait(100)
    assert top_block()<0,top_block()
    gap_y=float(lv.property('contentY'))
    table_md.write_text(table_md.read_text(encoding='utf-8')+'\n\n间距里的第二次追加。\n',encoding='utf-8')
    wait(lambda:any('间距里的' in r.get('text','') for r in controller.documentPreview.blocks.rows));QTest.qWait(200)
    assert abs(float(lv.property('contentY'))-gap_y)<4,(gap_y,lv.property('contentY'))
    # The file got much shorter: the view stays within the new end.
    table_md.write_text('# 只剩一节\n\n很短。\n',encoding='utf-8')
    wait(lambda:controller.documentPreview.blocks.rowCount()<=3);QTest.qWait(300)
    most=float(lv.property('originY'))+max(0.0,float(lv.property('contentHeight'))-float(lv.height()))
    assert float(lv.property('contentY'))<=most+1,(lv.property('contentY'),most)
    assert any('只剩一节' in str(i.property('text')) for i in find_all('documentBlockText_') if i.isVisible())
    # A workbook with several sheets shows one notice line.
    from zipfile import ZipFile
    from app.sheet_preview import SHEET,OFFICE_REL,PACKAGE_REL
    book=base/'季度数据.xlsx'
    with ZipFile(book,'w') as z:
        z.writestr('xl/workbook.xml',f'<workbook xmlns="{SHEET}" xmlns:r="{OFFICE_REL}"><sheets>'+''.join(f'<sheet name="S{i}" r:id="r{i}"/>' for i in (1,2,3))+'</sheets></workbook>')
        z.writestr('xl/_rels/workbook.xml.rels',f'<Relationships xmlns="{PACKAGE_REL}">'+''.join(f'<Relationship Id="r{i}" Type="{OFFICE_REL}/worksheet" Target="worksheets/s{i}.xml"/>' for i in (1,2,3))+'</Relationships>')
        for i in (1,2,3):z.writestr(f'xl/worksheets/s{i}.xml',f'<worksheet xmlns="{SHEET}"><sheetData><row><c r="A1"><v>{i}</v></c></row></sheetData></worksheet>')
    QMetaObject.invokeMethod(pane,'showDocument',Q_ARG('QVariant',{'path':str(book),'kind':'xlsx','name':book.name}),Q_ARG('QVariant',''),Q_ARG('QVariant',None))
    wait(lambda:controller.documentPreview.state.get('kind')=='xlsx' and not controller.documentPreview.state.get('busy'))
    QTest.qWait(100)
    assert find('documentSheetNotice').isVisible() and not find('documentTruncatedNotice').isVisible()
    submit(code,'code');wait(lambda:controller.documentPreview.state.get('kind')=='code' and not controller.documentPreview.state.get('busy'))
    wait(lambda:find('documentPreviewText').property('syntaxColors').property('status')=='highlighted')
    assert window.grabWindow().save(str(output/'document-code.png'))
    click('copyDocumentPreviewButton');assert app.clipboard().text()==code.read_text(encoding='utf-8')
    # Drag follows the pointer and remains bounded while resizing an actual document.
    handle=find('webPaneResizeHandle');start=handle.mapToScene(QPointF(handle.width()/2,100)).toPoint();before=pane.width()
    QTest.mousePress(window,Qt.LeftButton,Qt.NoModifier,start)
    for dx in [25,50,80]:QTest.mouseMove(window,start+QPoint(dx,0));QTest.qWait(40)
    assert handle.property('pressed') and pane.width()<before-65
    QTest.mouseRelease(window,Qt.LeftButton,Qt.NoModifier,start+QPoint(80,0));QTest.qWait(100)
    assert abs(find('chatPage').width()+pane.width()-find('mainArea').width())<0.1
    submit(large,'code');wait(lambda:controller.documentPreview.state.get('truncated'))
    state=controller.documentPreview.state;assert not state['text'] and state['highlight'] and state['chunked']
    wait(lambda:any(i.property('syntaxColors').property('status')=='highlighted' for i in find_all('documentBlockText_')))
    blocks = find('documentBlockList')
    for method in ('positionViewAtEnd', 'positionViewAtBeginning', 'positionViewAtEnd'):
        QMetaObject.invokeMethod(blocks, method)
        QTest.qWait(40)
    last = 'documentBlockText_' + str(controller.documentPreview.blocks.rowCount() - 1)
    wait(lambda:any(i.objectName()==last and i.property('syntaxColors').property('status')=='highlighted'
                    for i in find_all('documentBlockText_')))
    assert len(find_all('documentBlockText_')) < 20
    selection=find('documentSelection')
    QMetaObject.invokeMethod(selection,'selectAll')
    QMetaObject.invokeMethod(selection,'copy')
    wait(lambda:app.clipboard().text()==controller.documentPreview._text)
    ticks=[];timer=QTimer();timer.timeout.connect(lambda:ticks.append(1));timer.start(10);QTest.qWait(150);timer.stop();assert len(ticks)>3
    submit(large,'code');submit(markdown,'markdown');wait(lambda:controller.documentPreview.state.get('kind')=='markdown' and not controller.documentPreview.state.get('busy'))
    click('closeWebPaneButton');wait(lambda:not pane.property('moving'));assert controller.documentPreview.state=={} and loader.property('item') is None
    click('openChatbox_document-Readme.md_0');wait(markdown_ready)
    submit(base/'missing.txt','text');wait(lambda:controller.documentPreview.state.get('error'))
    controller.newSession();wait(lambda:not pane.property('opened'));assert controller.documentPreview.state=={}
    assert not [w for w in warnings if 'DocumentSurface' in w or 'WebPane' in w or 'Main.qml' in w],warnings
    controller.close();engine.deleteLater();QCoreApplication.sendPostedEvents(None,QEvent.DeferredDelete)
    print('DOCUMENT_UI_OK: Markdown, highlighted code, no WebEngine, settings dismiss/unload, no automatic reopen, retained width, drag resize, bounded 512MiB preview, event-loop responsiveness, latest request, close/reopen, missing file, session isolation')
