"""Run directly with a prepared Pi runtime. The production ready deadline is 60s."""
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))


# Preserve the original module URL, imports, environment, and private handshake.
# Only the standby stalls. The fallback loads the prepared bridge unmodified.
STALL = """
import {registerHooks} from 'node:module';
import {pathToFileURL} from 'node:url';
const bridge = pathToFileURL(process.argv.splice(2, 1)[0]).href;
registerHooks({load(url, context, next) {
    const result = next(url, context);
    if (url === bridge) {
        const ack = 'desktopEventWriter()({ type: "standbyActivated", claimToken });';
        result.source = result.source.toString().replace(ack,
            ack + ' await new Promise(() => setInterval(() => {}, 10000));');
    }
    return result;
}});
await import(bridge);
"""


def exercise(root):
    profile = root / "profile"
    workspace = root / "示例 项目" / "stream-demo"
    workspace.mkdir(parents=True)
    profile.mkdir()
    os.environ.update(UMEKO_DATA_DIR=str(profile), PI_CODING_AGENT_DIR=str(root / "agent"),
                      USERPROFILE=str(root), HOME=str(root), UMEKO_PET_TEST_MUTE="1")
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    from PySide6.QtCore import QTimer
    from PySide6.QtWidgets import QApplication
    from app.controller import Controller
    from app.storage import protect

    app = QApplication([])
    # Stream-watchdog acceptance profile. Inspect goes through desktop startup
    # and Pi session binding without submitting a generation to the provider.
    config = dict(
        projects=[dict(id="proj-qa", name=workspace.name, path=str(workspace), expanded=True)],
        workspace=str(workspace), activeProject="proj-qa", soundVolume=0,
        selectedProvider="fixture", selectedModel="text-only-main",
        providers=[dict(id="fixture", name="本地回放", api="openai", key=protect("test-local-key"),
                        baseUrl="http://127.0.0.1:1/v1", proxy=dict(mode="direct"),
                        models=[dict(upstream="text-only-main", alias="text-only-main", vision=False,
                                     visionAuto=False, reasoningLevelsAuto=False, reasoningFormatAuto=False)])],
        agent=dict(approvalMode="auto", agentDir=str(root / "agent")),
        desktop=dict(soundVolume=0, taskCompletionSoundEnabled=False, autoTitleEnabled=False,
                     composerSuggestions=False, remoteWorkspaceEnabled=False),
        ui=dict(language="zh", sidebarWidth=260, theme="white", providerWelcomeDismissed=True, sessionCacheSize=3))
    (profile / "desktop-plugins").mkdir()
    for name, value in [
        ("settings.json", config), ("config.json", config),
        ("desktop-plugins/settings.json", {"config": {"desktop-pet": {
            "visible": False, "speechSoundEnabled": False, "speechVoiceMode": "off"}}}),
        ("local-capabilities.json", {"disabledStartup": ["speech-input"]}),
    ]:
        (profile / name).write_text(json.dumps(value), encoding="utf8")
    wrapper = root / "bridge.mjs"
    wrapper.write_text(STALL, encoding="utf8")
    controller = Controller(ROOT)
    pool = controller._pool
    configure = pool._configure_process
    workers, deadlines, events = [], [], []

    def launch(process, *args, **options):
        configure(process, *args, **options)
        if options.get("standby"):
            process.setArguments([str(wrapper), *process.arguments()])
        workers.append(process)

    def submit():
        controller._warm_active_pi()
        controller._command_pi("inspect")

    def receive(record, event):
        events.append(event)
        if event["type"] in ("done", "exit"):
            app.quit()

    activate = pool._activate

    def track_ack(process, data):
        activate(process, data)
        if process not in pool._activations:
            start = pool._starting.get(process)
            if start and start.timer.isActive():
                start.timer.timeout.connect(lambda: deadlines.append(process))

    pool._activate = track_ack
    pool._configure_process = launch
    pool.event.connect(receive)
    try:
        QTimer.singleShot(1500, submit)
        QTimer.singleShot(pool.WORKER_READY_TIMEOUT_MS + 30000, app.quit)
        app.exec()
        assert len(workers) == 2 and deadlines == [workers[0]], (len(workers), len(deadlines))
        assert controller._view.process is workers[1]
        assert not pool._starting and not pool._activations
        assert [e["type"] for e in events if e["type"] in
                ("ready", "error", "exit", "done", "standbyActivated")] == ["ready", "done"]
        assert controller._view.phase == "idle"
    finally:
        controller.close()


if __name__ == "__main__":
    with TemporaryDirectory() as directory:
        exercise(Path(directory))
