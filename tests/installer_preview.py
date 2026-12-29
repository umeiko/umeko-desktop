"""Show the actual installer QML in working/completed/error states for local acceptance."""
import os,sys,tempfile,zipfile
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from PySide6.QtCore import QObject,Property,Signal,Slot,QTimer,QUrl,QEvent
from PySide6.QtGui import QFont, QFontDatabase, QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuick import QQuickWindow
from PySide6.QtQuickControls2 import QQuickStyle
from shiboken6 import delete
from app.plugin_file_actions import reveal_file

QQuickStyle.setStyle("UmekoStyle")
QQuickStyle.setFallbackStyle("Basic")
app=QGuiApplication(sys.argv)
if not QFontDatabase.families() and os.name == 'nt':
    for font in ('msyh.ttc', 'segoeui.ttf'):
        QFontDatabase.addApplicationFont(str(Path(os.environ['WINDIR']) / 'Fonts' / font))
if os.name == 'nt':
    app.setFont(QFont('Microsoft YaHei UI', 10))
temporary=tempfile.TemporaryDirectory(prefix='umeko-installer-preview-')
archive=Path(temporary.name)/'Umeko-update-preview.zip'
with zipfile.ZipFile(archive,'w') as file:
    file.writestr('README.txt','A sample package for the installer preview.')
models=[];engines=[];windows=[]
class Preview(QObject):
    changed=Signal()
    def __init__(self,state):
        super().__init__()
        message=(
            '安装完成' if state=='complete'
            else '安装包校验失败，请重试' if state=='error'
            else '安装目录正被这些程序使用：node.exe、cmd.exe。请关闭它们后重试。' if state=='blocked'
            else '安装中…'
        )
        self.value=dict(
            state=state,
            message=message,
            progress=1 if state=='complete' else (-1 if state=='blocked' else .46),
            canStopBlockers=(state=='blocked'),
        )
        self.remove_on_exit=True
    @Property('QVariantMap',notify=changed)
    def status(self):return self.value
    @Property(bool,notify=changed)
    def deleteArchiveOnExit(self):return self.remove_on_exit
    @Property(str,constant=True)
    def language(self):return 'zh'
    @Property(bool,constant=True)
    def migration(self):return False
    @Property(bool,constant=True)
    def canReturn(self):return False
    @Property(bool,notify=changed)
    def hasArchive(self):return self.value['state']=='complete' and archive.is_file()
    @Slot()
    def revealArchive(self):
        if self.hasArchive:
            reveal_file(archive)
    @Slot(bool)
    def setDeleteArchiveOnExit(self,selected):
        self.remove_on_exit=bool(selected)
        self.changed.emit()
    @Slot(result=bool)
    def prepareClose(self):
        if self.hasArchive and self.remove_on_exit:
            archive.unlink()
        return True
    @Slot()
    def retry(self):
        self.value=dict(state='installing',message='正在安装新版本…',progress=0.9)
        self.changed.emit()
    @Slot()
    def stopBlockers(self):
        self.value=dict(state='stopping',message='正在停止占用安装目录的程序…',progress=-1)
        self.changed.emit()
        QTimer.singleShot(800, self, self.retry)
    @Slot()
    def finish(self):
        self.prepareClose()
        for model in models:
            model.value['state']='complete';model.changed.emit()
        app.quit()
    def eventFilter(self,watched,event):
        # This is a visual preview, with no installation job to protect.
        if event.type()==QEvent.Close:
            self.value['state']='complete';self.changed.emit()
        return False

area=app.primaryScreen().availableGeometry()
states=('installing','blocked','complete','error')
titles=('安装中预览','目录占用预览','安装完成预览','安装失败预览')
for index,(state,title) in enumerate(zip(states,titles)):
    model=Preview(state);models.append(model)
    engine=QQmlApplicationEngine();engines.append(engine)
    engine.addImportPath(str(ROOT/'app/qml'))
    engine.rootContext().setContextProperty('installer',model)
    engine.load(QUrl.fromLocalFile(str(ROOT/'app/qml/Installer.qml')))
    assert engine.rootObjects(),'Installer preview did not load'
    window=engine.rootObjects()[0];windows.append(window)
    window.installEventFilter(model)
    window.setTitle('Umeko · '+title)
    window.setPosition(area.x()+max(0,(area.width()-1520)//2)+index*380,area.y()+max(0,(area.height()-460)//2))

def capture():
    out=ROOT/'artifacts/screenshots';out.mkdir(parents=True,exist_ok=True)
    for window,name in zip(windows,('installer-installing','installer-blocked-preview','installer-complete-preview','installer-error-preview')):
        assert window.grabWindow().save(str(out/(name+'.png')))
    if '--smoke' in sys.argv: models[2].finish()
QTimer.singleShot(400,capture)
app.exec()
for engine in engines:
    delete(engine)
