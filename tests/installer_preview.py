"""Show the actual installer QML in working/completed/error states for local acceptance."""
import os,sys,tempfile,zipfile
from pathlib import Path
ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
os.environ.setdefault('QT_QUICK_CONTROLS_STYLE','Basic')
from PySide6.QtCore import QObject,Property,Signal,Slot,QTimer,QUrl,QEvent
from PySide6.QtGui import QGuiApplication
from PySide6.QtQml import QQmlApplicationEngine
from PySide6.QtQuick import QQuickWindow
from shiboken6 import delete
from app.plugin_file_actions import reveal_file

app=QGuiApplication(sys.argv)
temporary=tempfile.TemporaryDirectory(prefix='umeko-installer-preview-')
archive=Path(temporary.name)/'Umeko-update-preview.zip'
with zipfile.ZipFile(archive,'w') as file:
    file.writestr('README.txt','A sample package for the installer preview.')
models=[];engines=[];windows=[]
class Preview(QObject):
    changed=Signal()
    def __init__(self,state):
        super().__init__()
        message='安装完成' if state=='complete' else '安装包校验失败，请重试' if state=='error' else '安装中…'
        self.value=dict(state=state,message=message,progress=1 if state=='complete' else .46)
        self.remove_on_exit=False
    @Property('QVariantMap',notify=changed)
    def status(self):return self.value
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
        self.remove_on_exit=selected
    @Slot(result=bool)
    def prepareClose(self):
        if self.hasArchive and self.remove_on_exit:
            archive.unlink()
        return True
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
states=('installing','complete','error')
titles=('安装中预览','安装完成预览','安装失败预览')
for index,(state,title) in enumerate(zip(states,titles)):
    model=Preview(state);models.append(model)
    engine=QQmlApplicationEngine();engines.append(engine)
    engine.rootContext().setContextProperty('installer',model)
    engine.load(QUrl.fromLocalFile(str(ROOT/'app/qml/Installer.qml')))
    assert engine.rootObjects(),'Installer preview did not load'
    window=engine.rootObjects()[0];windows.append(window)
    window.installEventFilter(model)
    window.setTitle('Umeko · '+title)
    window.setPosition(area.x()+max(0,(area.width()-1140)//2)+index*390,area.y()+max(0,(area.height()-430)//2))

def capture():
    out=ROOT/'artifacts/screenshots';out.mkdir(parents=True,exist_ok=True)
    for window,name in zip(windows,('installer-installing','installer-complete-preview','installer-error-preview')):
        assert window.grabWindow().save(str(out/(name+'.png')))
    if '--smoke' in sys.argv: models[1].finish()
QTimer.singleShot(400,capture)
app.exec()
for engine in engines:
    delete(engine)
