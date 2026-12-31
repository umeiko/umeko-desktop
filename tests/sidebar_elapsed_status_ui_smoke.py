"""Offscreen QML UI smoke for Issue #538: sidebar elapsed time, unread dots and timer badges."""
import json
import os
from pathlib import Path
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
os.environ["QT_QPA_PLATFORM"] = "offscreen"
os.environ["QT_QUICK_BACKEND"] = "software"
os.environ["UMEKO_PET_TEST_MUTE"] = "1"
os.environ["UMEKO_LANGUAGE"] = "zh"
os.environ["PI_OFFLINE"] = "1"

from PySide6.QtCore import QObject, QUrl, Qt
from PySide6.QtGui import QFont, QWindow
from PySide6.QtQml import QQmlComponent
from PySide6.QtTest import QTest
from app.storage import Store
from main import create_application


def find_item(window, name, root=None):
    pending = [root if root is not None else window.contentItem()]
    while pending:
        item = pending.pop()
        if item.objectName() == name:
            return item
        pending.extend(item.childItems())
    return None


def rect_x(item):
    tl = item.mapToScene(item.boundingRect().topLeft())
    tr = item.mapToScene(item.boundingRect().topRight())
    return tl.x(), tr.x()


def assert_left_of(left_item, right_item, label):
    _, left_end = rect_x(left_item)
    right_start, _ = rect_x(right_item)
    assert left_end <= right_start + 0.5, (label, left_item.objectName(), right_item.objectName(), left_end, right_start)


def run(screenshot_dir=None):
    with tempfile.TemporaryDirectory(prefix="umeko-538-ui-") as tmp:
        base = Path(tmp).resolve()
        os.environ["UMEKO_DATA_DIR"] = str(base / "profile")
        os.environ["PI_CODING_AGENT_DIR"] = str(base / "agent")
        store = Store()
        store.data["desktop"]["coworkEnabled"] = True
        store.data["ui"]["language"] = "zh"
        store.data["ui"]["providerWelcomeDismissed"] = True
        store.save()

        app, engine, backend = create_application()
        assert engine.rootObjects(), "Main.qml did not load"
        window = engine.rootObjects()[0]
        window.resize(1320, 860)
        window.show()
        QTest.qWaitForWindowExposed(window, 2000)

        warnings = []
        engine.warnings.connect(lambda errs: warnings.extend(e.toString() for e in errs))

        def settle(ms=160):
            QTest.qWait(ms)

        def wait_for(predicate, label, timeout=5.0):
            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline:
                QTest.qWait(25)
                if predicate():
                    return
            raise AssertionError(label)

        def must_find(name, root=None):
            item = find_item(window, name, root)
            assert item is not None, f"Missing item: {name}"
            return item

        def center_pt(item):
            return item.mapToScene(item.boundingRect().center()).toPoint()

        def capture(name):
            if not screenshot_dir:
                return
            screenshot_dir.mkdir(parents=True, exist_ok=True)
            QTest.mouseMove(window, window.contentItem().boundingRect().center().toPoint())
            settle(200)
            image = window.grabWindow()
            assert image.save(str(screenshot_dir / f"{name}.png")), name

        try:
            workspace = base / "demo-project"
            workspace.mkdir()
            project = backend._ensure_project(str(workspace), reopen=True)
            now_ms = int(time.time() * 1000)
            window.setProperty("sidebarNowMs", now_ms)

            # Historical JSONL file on disk (proves async off-thread disk backfill populates left elapsed time).
            hist_path = base / "historical-disk.jsonl"
            hist_ts_ms = now_ms - 2 * 3600_000 - 15 * 60_000
            hist_path.write_text(
                json.dumps({"type": "session", "id": "s-read-done", "cwd": str(workspace), "timestamp": hist_ts_ms - 60000}) + "\n"
                + json.dumps({"type": "message", "id": "m1", "timestamp": hist_ts_ms, "message": {"role": "assistant", "content": "done"}}) + "\n",
                encoding="utf-8",
            )

            sessions = [
                {"id": "s-running", "title": "正在跑架构重构任务", "workspace": str(workspace), "file": ""},
                {"id": "s-approval", "title": "等待确认删除临时文件", "workspace": str(workspace), "file": ""},
                {"id": "s-unread-done", "title": "接口性能压测报告", "workspace": str(workspace), "file": ""},
                {"id": "s-read-done", "title": "已完成并已读的常规任务", "workspace": str(workspace), "file": str(hist_path)},
                {"id": "s-sched-active", "title": "每日晨报汇总（已启用定时）", "workspace": str(workspace), "file": ""},
                {"id": "s-sched-paused", "title": "周报归档（已暂停定时）", "workspace": str(workspace), "file": ""},
                {"id": "s-failed", "title": "构建打包失败排查", "workspace": str(workspace), "file": ""},
                {"id": "s-stopped", "title": "手动中断的长推理会话", "workspace": str(workspace), "file": ""},
                {"id": "s-legacy-unread", "title": "旧版未读对话", "workspace": str(workspace), "file": ""},
                {"id": "s-blank", "title": "从未运行的新空白任务", "workspace": str(workspace), "file": ""},
                {"id": "s-long-pin-ext", "title": "这是一个非常非常长的标题用来测试侧栏省略与置顶和外Pi和失败图标不重叠", "workspace": str(workspace), "file": "", "runtime": "external-pi"},
                {"id": "s-future-skew", "title": "时钟漂移保护测试", "workspace": str(workspace), "file": ""},
            ]
            backend._sessions = sessions

            meta = backend.store.data["sessionMeta"]
            meta["s-unread-done"] = {"lastTurn": {"state": "finished", "elapsed": 18.0}, "lastRunAt": now_ms - 9 * 60_000, "unread": True}
            meta["s-read-done"] = {"lastTurn": {"state": "finished", "elapsed": 45.0}, "unread": False}
            meta["s-sched-active"] = {"lastTurn": {"state": "finished", "elapsed": 12.0}, "lastRunAt": now_ms - 10 * 60_000, "unread": False}
            meta["s-sched-paused"] = {"lastTurn": {"state": "finished", "elapsed": 9.0}, "lastRunAt": now_ms - 3 * 86400_000, "unread": False}
            meta["s-failed"] = {"lastTurn": {"state": "failed", "elapsed": 6.0}, "lastRunAt": now_ms - 14 * 86400_000, "unread": False}
            meta["s-stopped"] = {"lastTurn": {"state": "stopped", "elapsed": 21.0}, "lastRunAt": now_ms - 335 * 86400_000, "unread": False}
            meta["s-legacy-unread"] = {"unread": True, "lastRunAt": now_ms - 25_000}
            meta["s-long-pin-ext"] = {"lastTurn": {"state": "failed", "elapsed": 8.0}, "lastRunAt": now_ms - 18 * 60_000, "pinned": True, "runtime": "external-pi", "unread": False}
            meta["s-future-skew"] = {"lastTurn": {"state": "finished", "elapsed": 4.0}, "lastRunAt": now_ms + 120_000, "unread": False}

            # Live running & approval records in the pool.
            from app.pi_sessions import SessionState
            rec_running = SessionState(
                id="s-running", workspace=str(workspace), title="正在跑架构重构任务",
                action="prompt", phase="running", ready=True,
                prompt_started=time.monotonic() - 75, prompt_started_at=now_ms - 75_000,
            )
            rec_approval = SessionState(
                id="s-approval", workspace=str(workspace), title="等待确认删除临时文件",
                action="prompt", phase="running", ready=True,
                prompt_started=time.monotonic() - 32, prompt_started_at=now_ms - 32_000,
                approval={"id": "ap-1", "method": "confirm", "title": "Confirm"},
            )
            backend._pool.touch(rec_running)
            backend._pool.touch(rec_approval)

            # Inject scheduled task states (active + paused) via official host_event route.
            backend.desktopPlugins.host_event("scheduled-tasks", {
                "event": "widget.event",
                "arguments": {
                    "topic": "scheduledTasks.sessions",
                    "data": {"enabled": True, "ids": ["s-running", "s-sched-active"]},
                },
            })
            backend.desktopPlugins.host_event("scheduled-tasks", {
                "event": "widget.event",
                "arguments": {
                    "topic": "scheduledTasks.sessionDetails",
                    "data": {
                        "updated": {
                            "s-running": {"state": "active", "activeCount": 1, "pausedCount": 0, "nextAt": now_ms + 3570_000},
                            "s-sched-active": {"state": "active", "activeCount": 2, "pausedCount": 1, "nextAt": now_ms + 38 * 60_000},
                            "s-sched-paused": {"state": "paused", "activeCount": 0, "pausedCount": 1, "nextAt": 0},
                        },
                        "removed": [],
                    },
                },
            })

            backend._view.id = "s-read-done"
            backend.store.data["activeProject"] = project["id"]
            backend.changed.emit()
            backend.chatChanged.emit()
            backend.showMoreProjectSessions(project["id"])

            # Wait for async off-thread JSONL backfill of s-read-done to update sidebar!
            wait_for(
                lambda: (find_item(window, "sidebarElapsed_s-read-done") is not None
                         and find_item(window, "sidebarElapsed_s-read-done").property("text") == "2h"),
                "async JSONL backfill did not populate s-read-done elapsed time",
            )
            settle(120)

            # 1. Verify left elapsed labels & never-run blankness & future skew clamp.
            expected_elapsed = {
                "s-running": "1m",
                "s-approval": "<1m",
                "s-unread-done": "9m",
                "s-read-done": "2h",
                "s-sched-active": "10m",
                "s-sched-paused": "3d",
                "s-failed": "2w",
                "s-stopped": "11mo",
                "s-legacy-unread": "<1m",
                "s-long-pin-ext": "18m",
                "s-future-skew": "<1m",
            }
            for sid, expected_text in expected_elapsed.items():
                el = must_find("sidebarElapsed_" + sid)
                assert el.isVisible(), (sid, "elapsed should be visible")
                assert el.property("text") == expected_text, (sid, el.property("text"), expected_text)
                title = must_find("sidebarTitle_" + sid)
                font = el.property("font")
                assert font.family() == title.property("font").family(), sid
                assert font.weight() == QFont.Weight.Normal and font.pixelSize() < title.property("font").pixelSize(), sid
                assert el.opacity() == 1 and el.property("contentWidth") <= el.width(), sid
                assert_left_of(el, title, f"elapsed vs title ({sid})")

            blank_el = must_find("sidebarElapsed_s-blank")
            assert not blank_el.isVisible(), "never-run session should hide elapsed label"
            assert not must_find("sessionStatus_s-blank").isVisible(), "never-run session should hide right status"

            title_xs = [rect_x(must_find("sidebarTitle_" + s["id"]))[0] for s in sessions]
            assert max(title_xs) - min(title_xs) < 0.5, ("Session titles misaligned", title_xs)

            # 2. Verify right-side persistent completion status & timer indicators + 60m rollover fix.
            st_run = must_find("sessionStatus_s-running")
            assert st_run.isVisible()
            assert must_find("taskScheduledClock", st_run).isVisible()
            assert must_find("taskStatusSpinner", st_run).isVisible()
            assert_left_of(must_find("taskScheduledClock", st_run), must_find("taskStatusSpinner", st_run), "running clock vs spinner")
            assert "s" in must_find("taskStatusText", st_run).property("text") or "m" in must_find("taskStatusText", st_run).property("text")
            # 3570s (59m 30s) must format as "剩余 1h", NEVER "剩余 60m"!
            run_tip = st_run.property("tooltipText")
            assert "剩余 1h" in run_tip and "60m" not in run_tip, run_tip

            st_ap = must_find("sessionStatus_s-approval")
            assert st_ap.isVisible()
            assert must_find("taskWaitingIcon", st_ap).isVisible()
            assert not must_find("taskStatusSpinner", st_ap).isVisible()
            assert "等待你的确认" in st_ap.property("tooltipText")

            st_unread = must_find("sessionStatus_s-unread-done")
            assert st_unread.isVisible() and must_find("taskStatusDot", st_unread).isVisible()
            assert not must_find("taskStatusIcon", st_unread).isVisible()

            st_read = must_find("sessionStatus_s-read-done")
            assert not st_read.isVisible() and st_read.property("unread") is False
            assert st_read.property("fullWidth") == 0
            assert not must_find("taskStatusDot", st_read).isVisible()
            assert not must_find("taskStatusIcon", st_read).isVisible()
            assert not must_find("taskStatusText", st_read).isVisible()

            st_sa = must_find("sessionStatus_s-sched-active")
            assert st_sa.isVisible()
            sa_clock = must_find("taskScheduledClock", st_sa)
            assert sa_clock.isVisible() and not must_find("taskStatusIcon", st_sa).isVisible()
            assert st_sa.width() == sa_clock.width()
            sa_tip = st_sa.property("tooltipText")
            assert "2 个定时任务" in sa_tip and "下次" in sa_tip and "已完成" in sa_tip, sa_tip

            st_sp = must_find("sessionStatus_s-sched-paused")
            assert st_sp.isVisible()
            assert not must_find("taskScheduledClock", st_sp).isVisible()
            sp_paused = must_find("taskScheduledPaused", st_sp)
            assert sp_paused.isVisible() and not must_find("taskStatusIcon", st_sp).isVisible()
            assert st_sp.width() == sp_paused.width()
            assert "定时任务已暂停" in st_sp.property("tooltipText")

            st_fail = must_find("sessionStatus_s-failed")
            assert must_find("taskStatusIcon", st_fail).isVisible() and must_find("taskStatusIcon", st_fail).property("name") == "x"
            st_stop = must_find("sessionStatus_s-stopped")
            assert must_find("taskStatusIcon", st_stop).isVisible() and must_find("taskStatusIcon", st_stop).property("name") == "stop"

            st_lu = must_find("sessionStatus_s-legacy-unread")
            assert must_find("taskStatusIcon", st_lu).property("name") == "chat"
            assert must_find("taskStatusText", st_lu).property("text") == "未读"

            long_title = must_find("sidebarTitle_s-long-pin-ext")
            long_ext = must_find("externalPiRowBadge_s-long-pin-ext")
            long_status = must_find("sessionStatus_s-long-pin-ext")
            assert long_title.property("truncated") is True
            assert long_ext.isVisible() and long_status.isVisible()
            assert_left_of(long_title, long_ext, "long title vs externalPiBadge")
            assert_left_of(long_ext, long_status, "externalPiBadge vs status")

            # 3. Real pointer hover tests (B1): BOTH sidebarElapsedTip and TaskStatus HoverTip activate & show,
            # while suppressing sidebarRowTip_!
            QTest.mouseMove(window, center_pt(must_find("sidebarElapsed_s-long-pin-ext")))
            wait_for(
                lambda: must_find("sidebarElapsedTip_s-long-pin-ext").property("shown") is True,
                "sidebarElapsedTip did not show on real mouse hover",
                timeout=3.0,
            )
            assert must_find("sidebarElapsedTip_s-long-pin-ext").property("active") is True
            assert must_find("sidebarRowTip_s-long-pin-ext").property("active") is False

            QTest.mouseMove(window, center_pt(must_find("sessionStatus_s-sched-active")))
            status_tip = must_find("taskStatusTip", st_sa)
            wait_for(
                lambda: status_tip.property("shown") is True,
                "TaskStatus HoverTip did not show on real mouse hover",
                timeout=3.0,
            )
            assert status_tip.property("active") is True
            assert must_find("sidebarRowTip_s-sched-active").property("active") is False

            QTest.mouseMove(window, center_pt(long_title))
            wait_for(
                lambda: must_find("sidebarRowTip_s-long-pin-ext").property("active") is True,
                "truncated title HoverTip did not activate on mouse hover",
                timeout=3.0,
            )
            assert must_find("sidebarElapsedTip_s-long-pin-ext").property("active") is False
            assert must_find("taskStatusTip", long_status).property("active") is False
            QTest.mouseMove(window, window.contentItem().boundingRect().center().toPoint())
            settle(80)

            # 4. Shared clock refresh (zero backend rebuilds) + page/search/minimize lifecycle (I5)!
            clock_timer = window.findChild(QObject, "sidebarElapsedClock")
            live_timer = st_run.findChild(QObject, "taskStatusLiveTimer")
            assert clock_timer is not None and clock_timer.property("running") is True
            assert live_timer is not None and live_timer.property("running") is True

            # Settings has its own collapsed sidebar. Its clock should follow
            # visibility without changing the chat sidebar preference.
            window.setProperty("page", "settings")
            settle(40)
            assert window.property("sidebarLayoutCollapsed") is True
            assert clock_timer.property("running") is False
            window.toggleSidebar()
            wait_for(lambda: clock_timer.property("running"), "settings sidebar clock did not resume")
            wait_for(lambda: long_title.isVisible() and long_title.isEnabled(), "Settings sidebar did not expand")
            assert clock_timer.property("running") is True
            window.setProperty("page", "chat")
            settle(40)

            # Pauses while conversation search covers the sidebar, resumes when closed.
            window.setProperty("searchVisible", True)
            settle(40)
            assert clock_timer.property("running") is False
            window.setProperty("searchVisible", False)
            settle(40)
            assert clock_timer.property("running") is True

            # Pauses BOTH sidebarElapsedClock and TaskStatus live timer when window is minimized!
            window.setVisibility(QWindow.Minimized)
            settle(60)
            assert clock_timer.property("running") is False
            assert live_timer.property("running") is False
            window.showNormal()
            QTest.qWaitForWindowExposed(window, 2000)
            settle(60)
            assert clock_timer.property("running") is True
            assert live_timer.property("running") is True

            rebuilds = []
            backend.sidebarChanged.connect(lambda: rebuilds.append(True))
            title_x = rect_x(must_find("sidebarTitle_s-unread-done"))[0]
            window.setProperty("sidebarNowMs", now_ms + 60_000)
            settle(50)
            assert must_find("sidebarElapsed_s-unread-done").property("text") == "10m"
            assert rect_x(must_find("sidebarTitle_s-unread-done"))[0] == title_x
            assert rebuilds == [], f"Clock tick triggered backend sidebar rebuilds: {rebuilds}"
            window.setProperty("sidebarNowMs", now_ms)
            settle(50)

            # 5. Component-level check: waitingApproval + finished must NOT show finishedDot/Icon (I6)
            # and non-finite elapsed must not produce NaN!
            comp = QQmlComponent(engine, QUrl.fromLocalFile(str(ROOT / "app/qml/TaskStatus.qml")))
            combo = comp.createWithInitialProperties({
                "boldIcons": True, "compact": True, "waitingApproval": True, "unread": True,
                "status": {"state": "finished", "elapsed": float("nan")},
            })
            assert combo is not None, comp.errorString()
            try:
                assert combo.property("finishedDot") is False
                assert combo.property("finishedRead") is False
                assert combo.findChild(QObject, "taskWaitingIcon").property("visible") is True
                assert combo.findChild(QObject, "taskStatusDotSlot").property("visible") is False
                assert combo.findChild(QObject, "taskStatusIcon").property("visible") is False
                assert "NaN" not in combo.property("tooltipText")
            finally:
                combo.deleteLater()

            # 6. Capture screenshots & validate geometry across themes, languages, narrow width, large fontScale!
            capture("01-light-zh-244")

            backend.setIconStyle("line")
            settle(160)
            capture("01b-line-icons-light-zh-244")
            backend.setIconStyle("color")
            settle(120)

            backend.setTheme("dark")
            settle(160)
            capture("02-dark-zh-244")

            backend.setLanguage("en")
            settle(160)
            assert "Last run: " in must_find("sidebarElapsedTip_s-unread-done").property("text")
            assert "Done" in must_find("sessionStatus_s-sched-active").property("tooltipText")
            assert "Timer paused" in must_find("sessionStatus_s-sched-paused").property("tooltipText")
            assert "in 1h" in must_find("sessionStatus_s-running").property("tooltipText")
            capture("03-dark-en-244")

            backend.setTheme("white")
            settle(160)
            capture("04-light-en-244")

            # Narrow sidebar width (210px and 200px) — zero overlap!
            backend.setLanguage("zh")
            assert backend.saveSidebarLayout(210, False)
            settle(250)
            for sid in ("s-running", "s-approval", "s-sched-active", "s-sched-paused", "s-read-done", "s-long-pin-ext"):
                el = must_find("sidebarElapsed_" + sid)
                title = must_find("sidebarTitle_" + sid)
                st = must_find("sessionStatus_" + sid)
                assert_left_of(el, title, f"210px elapsed vs title ({sid})")
                assert_left_of(title, st, f"210px title vs status ({sid})")
            capture("05-narrow-210-zh")

            # The widest time label still fits when the user changes the UI font.
            assert backend.saveSidebarLayout(200, False)
            backend.setFontFamily("serif")
            backend.setFontScale(1.25)
            settle(220)
            elapsed = must_find("sidebarElapsed_s-stopped")
            assert elapsed.property("font").family() == "serif"
            assert elapsed.property("contentWidth") <= elapsed.width()
            assert_left_of(elapsed, must_find("sidebarTitle_s-stopped"), "11mo vs title")
            backend.setFontFamily("系统默认")

            # Extreme narrow + extreme large fontScale (width=200, fontScale=2.0) (I6):
            # title width stays strictly positive, icons capped <= 20px, zero overlap!
            backend.setFontScale(2.0)
            settle(220)
            for sid in ("s-running", "s-sched-active", "s-read-done", "s-long-pin-ext"):
                title = must_find("sidebarTitle_" + sid)
                st = must_find("sessionStatus_" + sid)
                assert title.width() >= 40, (sid, "title collapsed at 200px / 2.0x", title.width())
                assert_left_of(title, st, f"200px/2.0x title vs status ({sid})")
            assert must_find("taskScheduledClock", must_find("sessionStatus_s-sched-active")).width() <= 20
            assert not must_find("externalPiRowBadge_s-long-pin-ext").isVisible()

            # Large fontScale (1.35x) at 244px — zero overlap!
            assert backend.saveSidebarLayout(244, False)
            backend.setFontScale(1.35)
            settle(220)
            for sid in ("s-running", "s-sched-active", "s-sched-paused", "s-read-done", "s-failed"):
                assert_left_of(must_find("sidebarElapsed_" + sid), must_find("sidebarTitle_" + sid), f"1.35x elapsed vs title ({sid})")
                assert_left_of(must_find("sidebarTitle_" + sid), must_find("sessionStatus_" + sid), f"1.35x title vs status ({sid})")
            capture("06-large-font-135-zh")

            # 7. Cowork grouped view check (elapsed time, hidden read status and draft/session title alignment).
            backend.setFontScale(1.0)
            cowork = backend.cowork
            office_dir = base / "cowork-docs"
            office_dir.mkdir()
            inst = "custom-" + "a" * 32
            cowork.profiles[inst] = cowork._instance(inst, "office", ("文档生成", "Office creator"), str(office_dir))
            cowork._save()
            backend._sessions.insert(0, {"id": "cw-done", "cowork": inst, "workspace": str(office_dir), "title": "季度复盘文档", "file": ""})
            backend._sessions.insert(0, {"id": "cw-blank", "cowork": inst, "workspace": str(office_dir), "title": "空白历史会话", "file": ""})
            meta["cw-done"] = {"lastTurn": {"state": "finished", "elapsed": 14.0}, "lastRunAt": now_ms - 4 * 3600_000, "unread": False}
            cowork.configureTask(inst, str(office_dir), "未发送草稿任务")
            cowork.refresh_rows()
            settle(350)
            assert cowork.active, "Cowork mode did not activate"
            cw_el = must_find("sidebarElapsed_cw-done")
            cw_title = must_find("sidebarTitle_cw-done")
            cw_draft_title = must_find("sidebarTitle_" + inst)
            cw_st = must_find("sessionStatus_cw-done")
            assert cw_el.isVisible() and cw_el.property("text") == "4h"
            assert not cw_st.isVisible() and cw_st.property("fullWidth") == 0
            assert_left_of(cw_el, cw_title, "cowork elapsed vs title")
            assert_left_of(cw_title, cw_st, "cowork title vs status")
            assert abs(rect_x(cw_draft_title)[0] - rect_x(cw_title)[0]) < 0.5, (
                "Cowork draft and session titles misaligned",
                rect_x(cw_draft_title)[0], rect_x(cw_title)[0],
            )
            assert not must_find("sidebarElapsed_cw-blank").isVisible()
            capture("07-cowork-grouped-zh")

            # Cowork time view: feature icon occupies left slot, so elapsed label stays hidden (no overlap).
            cowork.setSidebarView("time")
            settle(250)
            assert not must_find("sidebarElapsed_cw-done").isVisible()
            assert must_find("sidebarGlyph_cw-done").isVisible()
            assert not must_find("sessionStatus_cw-done").isVisible()

            assert not warnings, "QML warnings:\n" + "\n".join(warnings)
            print("SIDEBAR_ELAPSED_STATUS_UI_OK: all tooltips, async backfill, minimize/page clock, 200px/2x, waiting+finished, cowork alignment verified", flush=True)
        finally:
            window.hide()
            backend.close()
            import shiboken6
            shiboken6.delete(engine)
            app.processEvents()


if __name__ == "__main__":
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else None
    run(out)
