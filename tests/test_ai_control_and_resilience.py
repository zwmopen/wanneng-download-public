# -*- coding: utf-8 -*-
"""Offline regression tests for AI control, resilience, batch queue, and ai_ctl CLI."""

from __future__ import annotations

import json
import sys
import threading
import time
from concurrent.futures import TimeoutError as FuturesTimeoutError
from http.server import HTTPServer
from pathlib import Path
from types import SimpleNamespace
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[1]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from universal_downloader import ai_ctl
from universal_downloader.web import app as web_app
from universal_downloader.web import native_collector
from universal_downloader.web import notifier
from universal_downloader.web import toolbox_store as workbench_store


def _http_json(url: str, method: str = "GET", payload=None):
    data = None
    headers = {}
    if payload is not None:
        data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        headers["Content-Type"] = "application/json"
    req = Request(url, data=data, headers=headers, method=method)
    try:
        with urlopen(req, timeout=5) as resp:
            return resp.status, dict(resp.headers), json.loads(resp.read().decode("utf-8"))
    except HTTPError as err:
        raw = err.read().decode("utf-8", errors="replace")
        try:
            body = json.loads(raw)
        except ValueError:
            body = {"raw": raw}
        return err.code, dict(err.headers), body


def _wait_until(predicate, timeout: float = 8.0, interval: float = 0.05):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        val = predicate()
        if val:
            return val
        time.sleep(interval)
    raise AssertionError(f"Condition not met within {timeout}s")


@pytest.fixture
def isolated_env(monkeypatch, tmp_path):
    """Isolate all persistent files, globals, and notifications away from real user state."""
    state_dir = tmp_path / "state"
    state_dir.mkdir(parents=True, exist_ok=True)
    bridge_dir = tmp_path / "bridge"
    bridge_dir.mkdir(parents=True, exist_ok=True)
    profiles_dir = tmp_path / "profiles"
    profiles_dir.mkdir(parents=True, exist_ok=True)

    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "appdata"))
    monkeypatch.setenv("UNIVERSAL_DOWNLOADER_WORKBENCH_FILE", str(tmp_path / "workbench_hub.json"))
    monkeypatch.setenv("UNIVERSAL_DOWNLOADER_AUTO_SYNC_ARCHIVE", "0")
    monkeypatch.setenv("UNIVERSAL_DOWNLOADER_PROFILES_ROOT", str(profiles_dir))
    monkeypatch.setenv("UNIVERSAL_DOWNLOADER_CLAIM_DIR", str(tmp_path / "claims"))
    monkeypatch.setenv("UNIVERSAL_DOWNLOADER_RUNTIME_DIR", str(tmp_path / "runtime"))

    monkeypatch.setattr(workbench_store, "user_state_dir", lambda: state_dir)
    monkeypatch.setattr(web_app, "user_state_dir", lambda: state_dir)
    monkeypatch.setattr(web_app, "WORKBENCH_BRIDGE_DIR", bridge_dir)
    monkeypatch.setattr(web_app, "DEFAULT_OUTPUT_DIR", str(tmp_path / "downloads"))
    monkeypatch.setattr(web_app, "WEB_HISTORY_FILE", state_dir / "web_history.json")
    monkeypatch.setattr(web_app, "COLLECTION_TASKS_FILE", state_dir / "collection_tasks.json")
    monkeypatch.setattr(web_app, "COLLECTION_BATCHES_FILE", state_dir / "collection_batches.json")
    monkeypatch.setattr(web_app, "COLLECTION_TASKS", {})
    monkeypatch.setattr(web_app, "COLLECTION_BATCHES", {})
    monkeypatch.setattr(web_app, "COLLECTION_BATCH_CONTROLS", {})
    monkeypatch.setattr(web_app, "JOBS", {})
    monkeypatch.setattr(web_app, "JOB_IDEMPOTENCY", {})
    monkeypatch.setattr(web_app, "WEB_HISTORY", [])
    monkeypatch.setattr(web_app, "add_history", lambda *a, **kw: None)
    monkeypatch.setattr(
        notifier,
        "dispatch_workbench_notification",
        lambda *a, **kw: {"desktop": {"sent": True}, "feishu": {"sent": False, "error": "mocked"}},
    )
    return SimpleNamespace(
        tmp_path=tmp_path,
        state_dir=state_dir,
        bridge_dir=bridge_dir,
        profiles_dir=profiles_dir,
    )


@pytest.fixture
def local_server(isolated_env):
    server = HTTPServer(("127.0.0.1", 0), web_app.Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    root = f"http://127.0.0.1:{server.server_port}"
    try:
        yield root
    finally:
        server.shutdown()
        server.server_close()


class _FakeCollectorEngine:
    """Thread-safe fake NativeBrowserCollector for testing store, HTTP APIs, and CLI."""

    def __init__(self, *, desktop_name: str = "Default", interactive_desktop: bool = True):
        self._state_lock = threading.Lock()
        self._busy = False
        self._verification_required = False
        self._paused_job = None
        self._active_platform = "douyin"
        self._active_profile = "default"
        self.desktop_name = desktop_name
        self.interactive_desktop = interactive_desktop
        self.calls = []
        self.recover_calls = []
        self.stop_calls = 0
        self.consume_calls = 0
        self.keyword_handler = None

    def get_capabilities(self):
        with self._state_lock:
            return {
                "available": True,
                "status": "online",
                "engine_mode": "native-playwright",
                "browser_driver": "patchright",
                "browser_channel": "msedge",
                "browser_ready": True,
                "active_profile": self._active_profile,
                "profiles": [{"name": "default", "label": "默认主账号", "active": True, "is_default": True}],
                "active_platform": self._active_platform,
                "verification_required": self._verification_required,
                "busy": self._busy,
                "worker_alive": True,
                "worker_stuck": False,
                "queue_depth": 0,
                "busy_seconds": 0.0,
                "idle_seconds": 0.0,
                "stalled": False,
                "desktop_name": self.desktop_name,
                "interactive_desktop": self.interactive_desktop,
                "keyword_progress": {"phase": "idle", "status": "ready"},
                "rule_health": {
                    "douyin": {"status": "ok", "api_items": 5, "dom_items": 0, "message": "正常"},
                    "xiaohongshu": {"status": "idle", "api_items": 0, "dom_items": 0, "message": "待检"},
                    "juguang": {"status": "idle", "api_items": 0, "dom_items": 0, "message": "待检"},
                },
            }

    def start_engine(self, platform="douyin", proxy_url=""):
        self._active_platform = platform
        return {"status": "ok", "platform": platform, "message": "ok"}

    def open_platform_login(self, platform="douyin", proxy_url="", topmost=False):
        return {"status": "ok", "platform": platform, "windows_focused": 1, "message": "login opened"}

    def bring_verify_browser(self, platform="douyin", topmost=True, open_login=False, proxy_url=""):
        self.calls.append(("bring_verify_browser", platform, topmost, open_login))
        return 1

    def hide_browser(self):
        return {"status": "ok", "windows_hidden": 1}

    def stop_collection(self):
        self.stop_calls += 1
        return {"status": "ok", "message": "stopped"}

    def recover_engine(self, force_close=True):
        self.recover_calls.append(bool(force_close))
        with self._state_lock:
            self._busy = False
            self._verification_required = False
            self._paused_job = None
        return {
            "status": "ok",
            "restarted_worker": False,
            "closed_browser": True,
            "capabilities": self.get_capabilities(),
            "message": "采集引擎状态已恢复就绪",
        }

    def consume_paused_job(self):
        self.consume_calls += 1
        with self._state_lock:
            job = self._paused_job
            self._paused_job = None
            self._verification_required = False
            return dict(job) if isinstance(job, dict) else None

    def list_profiles(self):
        return [{"name": "default", "label": "默认主账号", "active": True, "is_default": True}]

    def collect_douyin_keyword(self, keyword, **kwargs):
        self.calls.append(("collect_douyin_keyword", keyword))
        if callable(self.keyword_handler):
            return self.keyword_handler("douyin", keyword, kwargs)
        return {
            "success": True,
            "discovered_links": [],
            "candidates": [
                {
                    "id": f"note_{len(self.calls)}_{keyword}",
                    "url": f"https://www.douyin.com/note/{1000 + len(self.calls)}",
                    "title": f"{keyword}攻略",
                    "author": "测试达人",
                }
            ],
            "items": [],
        }

    def collect_xhs_keyword(self, keyword, **kwargs):
        self.calls.append(("collect_xhs_keyword", keyword))
        if callable(self.keyword_handler):
            return self.keyword_handler("xiaohongshu", keyword, kwargs)
        return {"success": True, "discovered_links": [], "candidates": [], "items": []}

    def collect_juguang_keyword(self, keyword, **kwargs):
        self.calls.append(("collect_juguang_keyword", keyword))
        if callable(self.keyword_handler):
            return self.keyword_handler("juguang", keyword, kwargs)
        return {"success": True, "discovered_links": [], "candidates": [], "items": []}


# ── 1. NativeBrowserCollector resilience & desktop checks ────────────────────


def test_desktop_name_and_interactive_desktop_helpers(monkeypatch):
    # Non-Windows always reports empty desktop name and interactive_desktop=True
    monkeypatch.setattr(native_collector.os, "name", "posix")
    assert native_collector._current_desktop_name() == ""
    assert native_collector._is_interactive_desktop() is True

    # Windows desktop detection rules
    monkeypatch.setattr(native_collector.os, "name", "nt")
    assert native_collector._is_interactive_desktop("Default") is True
    assert native_collector._is_interactive_desktop("default") is True
    assert native_collector._is_interactive_desktop("WinSta0\\ServiceDesk") is False
    assert native_collector._is_interactive_desktop("") is False

    # Simulate ctypes windll failure -> _current_desktop_name returns ""
    import ctypes

    fake_kernel32 = SimpleNamespace(GetCurrentThreadId=lambda: 1234)
    fake_user32 = SimpleNamespace(
        GetThreadDesktop=lambda tid: 0,
        GetUserObjectInformationW=lambda *a: 0,
    )
    fake_windll = SimpleNamespace(kernel32=fake_kernel32, user32=fake_user32)
    monkeypatch.setattr(ctypes, "windll", fake_windll, raising=False)
    assert native_collector._current_desktop_name() == ""

    # Simulate ctypes windll returning "Default"
    def fake_get_user_obj(h, idx, buf, size, needed_ptr):
        buf.value = "Default"
        return 1

    fake_user32_ok = SimpleNamespace(
        GetThreadDesktop=lambda tid: 99,
        GetUserObjectInformationW=fake_get_user_obj,
    )
    monkeypatch.setattr(ctypes, "windll", SimpleNamespace(kernel32=fake_kernel32, user32=fake_user32_ok), raising=False)
    assert native_collector._current_desktop_name() == "Default"
    assert native_collector._is_interactive_desktop() is True


def test_find_browser_hwnd_excludes_app_titles_and_uses_fallback(monkeypatch):
    import ctypes
    from ctypes import wintypes

    monkeypatch.setattr(ctypes, "WINFUNCTYPE", lambda *a: (lambda fn: fn))

    def _make_user32(windows, fg_hwnd=0):
        win_map = {w[0]: w for w in windows}

        class FakeUser32:
            def EnumWindows(self, cb, lp):
                for w in windows:
                    cb(w[0], lp)
                return 1

            def IsWindowVisible(self, hwnd):
                return win_map[hwnd][1]

            def IsIconic(self, hwnd):
                return win_map[hwnd][2]

            def GetWindowTextW(self, hwnd, buf, n):
                buf.value = win_map[hwnd][3]
                return len(buf.value)

            def GetClassNameW(self, hwnd, buf, n):
                buf.value = win_map[hwnd][4]
                return len(buf.value)

            def GetForegroundWindow(self):
                return fg_hwnd

        return FakeUser32()

    # Excluded titles ("万能下载器" and "万能采集器") and wrong class must be ignored;
    # fallback Chrome_WidgetWin_1 with non-empty title must be chosen.
    u32_fallback = _make_user32([
        (101, True, False, "万能下载器 - 主界面", "Chrome_WidgetWin_1"),
        (102, True, False, "万能采集器 - 桌面壳", "Chrome_WidgetWin_1"),
        (103, True, False, "", "Chrome_WidgetWin_1"),
        (104, True, False, "记事本", "Notepad"),
        (105, True, False, "Generic Search Page", "Chrome_WidgetWin_1"),
    ])
    assert native_collector._find_browser_hwnd(u32_fallback, wintypes) == 105

    # Platform keyword window wins over generic fallback, and title_hint wins over everything
    u32_hint = _make_user32([
        (101, True, False, "万能采集器", "Chrome_WidgetWin_1"),
        (105, True, False, "Generic Search Page", "Chrome_WidgetWin_1"),
        (106, True, False, "抖音搜索 - Edge", "Chrome_WidgetWin_1"),
        (107, True, False, "杭州团建攻略 - 小红书", "Chrome_WidgetWin_1"),
    ])
    assert native_collector._find_browser_hwnd(u32_hint, wintypes) == 106
    assert native_collector._find_browser_hwnd(u32_hint, wintypes, title_hint="杭州团建") == 107


def test_collector_progress_stalled_detection_and_timeout_flag(monkeypatch, isolated_env):
    fake_mono = [1000.0]
    monkeypatch.setattr(native_collector.time, "monotonic", lambda: fake_mono[0])
    monkeypatch.setattr(native_collector, "_current_desktop_name", lambda: "Default")
    monkeypatch.setattr(native_collector, "_is_interactive_desktop", lambda d=None: True)

    eng = native_collector.NativeBrowserCollector()
    cap0 = eng.get_capabilities()
    assert cap0["busy"] is False
    assert cap0["stalled"] is False
    assert cap0["idle_seconds"] == 0.0
    assert cap0["desktop_name"] == "Default"
    assert cap0["interactive_desktop"] is True
    assert cap0["queue_depth"] == 0

    tok = eng._begin_busy("douyin", {"phase": "searching"})
    fake_mono[0] = 1100.0
    cap1 = eng.get_capabilities()
    assert cap1["busy"] is True
    assert cap1["busy_seconds"] == 100.0
    assert cap1["idle_seconds"] == 100.0
    assert cap1["stalled"] is False

    # Updating progress refreshes _last_progress_mono and resets idle_seconds
    eng._set_progress(message="scrolling")
    assert eng._last_progress_mono == 1100.0
    fake_mono[0] = 1120.0
    cap2 = eng.get_capabilities()
    assert cap2["idle_seconds"] == 20.0
    assert cap2["stalled"] is False

    # Exceeding 180s without progress update triggers stalled=True
    fake_mono[0] = 1281.0
    cap3 = eng.get_capabilities()
    assert cap3["idle_seconds"] == 181.0
    assert cap3["stalled"] is True

    eng._end_busy(tok)
    cap4 = eng.get_capabilities()
    assert cap4["busy"] is False
    assert cap4["idle_seconds"] == 0.0
    assert cap4["stalled"] is False

    # _call_browser timeout sets _worker_stuck=True
    blocker = threading.Event()
    monkeypatch.setattr(eng, "_ensure_worker", lambda: None)
    with pytest.raises((FuturesTimeoutError, TimeoutError)):
        eng._call_browser(lambda: blocker.wait(2.0), timeout=0.05)
    assert eng._worker_stuck is True
    assert eng.get_capabilities()["worker_stuck"] is True
    blocker.set()


def test_collector_recover_engine_restarts_stuck_worker_and_releases_busy(monkeypatch, isolated_env):
    eng = native_collector.NativeBrowserCollector()
    eng._ensure_worker()
    stuck_gate = threading.Event()

    # Block the real worker thread so close attempt times out and triggers worker replacement
    def _hang():
        stuck_gate.wait(5.0)

    old_queue = eng._cmd_queue
    with pytest.raises((FuturesTimeoutError, TimeoutError)):
        eng._call_browser(_hang, timeout=0.05)

    assert eng._worker_stuck is True
    with eng._state_lock:
        eng._busy = True
        eng._busy_started_mono = time.monotonic() - 250.0
        eng._last_progress_mono = time.monotonic() - 250.0
        eng._verification_required = True
        eng._paused_job = {"keyword": "卡住任务"}
        eng._pw = object()
        eng._context = object()
        eng._page = object()
        eng._cdp = object()

    # Make the close call inside recover_engine fail fast with TimeoutError instead of waiting 2s
    orig_call = eng._call_browser

    def _fast_timeout_close(fn, timeout=120.0):
        if fn == eng._close_browser_in_worker:
            raise FuturesTimeoutError("simulated stuck worker")
        return orig_call(fn, timeout=timeout)

    monkeypatch.setattr(eng, "_call_browser", _fast_timeout_close)
    res = eng.recover_engine(force_close=True)
    stuck_gate.set()

    assert res["status"] == "ok"
    assert res["restarted_worker"] is True
    assert res["closed_browser"] is False
    assert eng._cmd_queue is not old_queue
    assert eng._pw is None and eng._context is None and eng._page is None and eng._cdp is None
    assert eng._busy is False
    assert eng._verification_required is False
    assert eng._paused_job is None
    assert eng._worker_stuck is False
    assert not eng._cancel_event.is_set()
    assert eng._keyword_progress["phase"] == "idle"
    assert eng._keyword_progress["status"] == "recovered"
    caps = res["capabilities"]
    assert caps["busy"] is False
    assert caps["stalled"] is False
    assert caps["worker_alive"] is True

    # Verify new worker actually executes commands cleanly
    monkeypatch.setattr(eng, "_call_browser", orig_call)
    assert eng._call_browser(lambda: 42, timeout=2.0) == 42
    eng.close()


# ── 2. toolbox_store.run_engine_action() tests ───────────────────────────────


def test_run_engine_action_focus_recover_reset_rule_health(monkeypatch, isolated_env):
    fake_eng = _FakeCollectorEngine(desktop_name="WinSta0\\Isolated", interactive_desktop=False)
    monkeypatch.setattr(native_collector, "get_engine", lambda: fake_eng)

    res_focus_iso = workbench_store.run_engine_action("focus_browser", {"platform": "douyin"}, isolated_env.bridge_dir)
    assert res_focus_iso["status"] == "ok"
    assert res_focus_iso["windows_focused"] == 1
    assert res_focus_iso["desktop_name"] == "WinSta0\\Isolated"
    assert res_focus_iso["interactive_desktop"] is False
    assert "隔离桌面" in res_focus_iso["message"]

    fake_eng.desktop_name = "Default"
    fake_eng.interactive_desktop = True
    res_focus_ok = workbench_store.run_engine_action("focus_browser", {"platform": "xiaohongshu"}, isolated_env.bridge_dir)
    assert res_focus_ok["interactive_desktop"] is True
    assert "隔离桌面" not in res_focus_ok["message"]

    res_rec = workbench_store.run_engine_action("recover_engine", {}, isolated_env.bridge_dir)
    assert res_rec["status"] == "ok"
    assert res_rec["capabilities"]["busy"] is False

    res_rst = workbench_store.run_engine_action("reset_browser", {}, isolated_env.bridge_dir)
    assert res_rst["status"] == "ok"
    assert fake_eng.recover_calls == [True, True]

    res_rh = workbench_store.run_engine_action("rule_health", {}, isolated_env.bridge_dir)
    assert res_rh["status"] == "ok"
    assert res_rh["rule_health"]["douyin"]["status"] == "ok"
    assert "capabilities" in res_rh


def test_run_engine_action_ingest_artworks_auto_and_explicit(monkeypatch, isolated_env, tmp_path):
    fake_eng = _FakeCollectorEngine()
    monkeypatch.setattr(native_collector, "get_engine", lambda: fake_eng)

    pkg1 = tmp_path / "pkg_pending_ingest"
    pkg2 = tmp_path / "pkg_already_ingested"
    pkg1.mkdir()
    pkg2.mkdir()
    (pkg1 / "cover.jpg").write_bytes(b"img1")
    (pkg2 / "cover.jpg").write_bytes(b"img2")

    workbench_store.record_discovered_artworks(
        [
            {
                "id": "art_auto_1",
                "url": "https://www.douyin.com/note/1",
                "title": "待入库图文",
                "author": "作者A",
                "download_status": "已下载 1 张图",
                "ingest_status": "",
                "save_path": str(pkg1),
            },
            {
                "id": "art_done_2",
                "url": "https://www.douyin.com/note/2",
                "title": "已入库图文",
                "author": "作者B",
                "download_status": "已下载 1 张图",
                "ingest_status": "已入库",
                "save_path": str(pkg2),
            },
            {
                "id": "art_undl_3",
                "url": "https://www.douyin.com/note/3",
                "title": "未下载图文",
                "author": "作者C",
                "download_status": "未下载",
                "ingest_status": "",
                "save_path": str(pkg2),
            },
        ],
        platform="douyin",
        source="test",
        mark_current=True,
        bridge_dir=isolated_env.bridge_dir,
    )

    captured_dirs = []

    def fake_ingest(dirs, dl_cfg, source_label="", platform_hint=""):
        captured_dirs.append(list(dirs))
        by_src = {}
        for d in dirs:
            resolved = str(Path(d).resolve())
            by_src[resolved] = {
                "status": "ingested",
                "material_name": Path(d).name,
                "target_dir": str(tmp_path / "material_repo" / Path(d).name),
                "image_count": 1,
                "reason": "入库成功",
                "metadata": {"id": "art_explicit", "title": Path(d).name, "platform": "douyin"},
            }
        return {
            "attempted": len(dirs),
            "ingested": len(dirs),
            "filtered": 0,
            "failed": 0,
            "copy_only": True,
            "results": list(by_src.values()),
            "by_source": by_src,
            "summary": f"成功 {len(dirs)} 个",
        }

    monkeypatch.setattr(workbench_store, "ingest_downloaded_packages", fake_ingest)

    # Auto scan picks only pkg1
    res_auto = workbench_store.run_engine_action("ingest_artworks", {}, isolated_env.bridge_dir)
    assert res_auto["status"] == "ok"
    assert res_auto["ingest"]["ingested"] == 1
    assert res_auto["updated"] >= 1
    assert [str(Path(d).resolve()) for d in captured_dirs[0]] == [str(pkg1.resolve())]

    # Verify history artwork row was updated
    arts = workbench_store.list_artworks(mode="history", bridge_dir=isolated_env.bridge_dir)
    row1 = next(r for r in arts["items"] if r["id"] == "art_auto_1")
    assert row1["ingest_status"]

    # Subsequent auto scan finds nothing pending
    res_empty = workbench_store.run_engine_action("ingest_artworks", {}, isolated_env.bridge_dir)
    assert res_empty["ingest"]["attempted"] == 0
    assert res_empty["updated"] == 0

    # Explicit package_dirs targets pkg2 directly
    res_explicit = workbench_store.run_engine_action(
        "ingest_artworks",
        {"package_dirs": [str(pkg2)]},
        isolated_env.bridge_dir,
    )
    assert res_explicit["status"] == "ok"
    assert res_explicit["ingest"]["ingested"] == 1
    assert [str(Path(d).resolve()) for d in captured_dirs[1]] == [str(pkg2.resolve())]


# ── 3. app.py HTTP API tests (batch queue, verification pause/resume, recover, OpenAPI) ──


def test_app_batch_queue_create_202_and_sequential_completion(monkeypatch, local_server, isolated_env):
    fake_eng = _FakeCollectorEngine()
    exec_order = []

    def handler(plat, kw, kwargs):
        exec_order.append(kw)
        return {
            "success": True,
            "discovered_links": [],
            "candidates": [{"id": f"c_{len(exec_order)}", "url": f"https://www.douyin.com/note/{len(exec_order)}", "title": kw}],
            "items": [],
        }

    fake_eng.keyword_handler = handler
    monkeypatch.setattr(native_collector, "get_engine", lambda: fake_eng)

    # Invalid payload -> 400
    bad_code, _, bad_body = _http_json(local_server + "/api/v1/collections/batch", method="POST", payload={"keywords": []})
    assert bad_code == 400
    assert "error" in bad_body

    # Create batch -> immediate 202
    code, headers, body = _http_json(
        local_server + "/api/v1/collections/batch",
        method="POST",
        payload={
            "keywords": ["西湖团建", "莫干山露营", "安吉漂流"],
            "platform": "douyin",
            "count": 5,
            "direct_download": False,
            "sleep_min": 0,
            "sleep_max": 0,
        },
    )
    assert code == 202
    batch_id = body["batch_id"]
    assert headers.get("Location") == f"/api/v1/collections/batch/{batch_id}"
    assert body["status"] == "running"
    assert [it["keyword"] for it in body["items"]] == ["西湖团建", "莫干山露营", "安吉漂流"]

    def _is_done():
        st_code, _, st_body = _http_json(f"{local_server}/api/v1/collections/batch/{batch_id}")
        assert st_code == 200
        return st_body if st_body.get("status") == "completed" else None

    done_body = _wait_until(_is_done)
    assert exec_order == ["西湖团建", "莫干山露营", "安吉漂流"]
    assert all(it["status"] == "completed" and it["job_id"] for it in done_body["items"])
    assert done_body["summary"]["completed"] == 3

    list_code, _, list_body = _http_json(local_server + "/api/v1/collections/batch")
    assert list_code == 200
    assert list_body["total"] >= 1
    assert any(b["batch_id"] == batch_id for b in list_body["batches"])
    assert web_app.COLLECTION_BATCHES_FILE.is_file()


def test_app_batch_verification_pause_resume_and_manual_pause_cancel(monkeypatch, local_server):
    fake_eng = _FakeCollectorEngine()
    attempts = {"词2": 0}
    gate_slow = threading.Event()
    in_slow_kw = threading.Event()

    def handler(plat, kw, kwargs):
        if kw == "词2":
            attempts["词2"] += 1
            if attempts["词2"] == 1:
                with fake_eng._state_lock:
                    fake_eng._verification_required = True
                    fake_eng._paused_job = {"keyword": kw}
                return {"status": "verification_required", "success": False, "message": "请完成人机滑块验证"}
        if kw == "慢词1":
            in_slow_kw.set()
            gate_slow.wait(3.0)
        return {"success": True, "discovered_links": [], "candidates": [{"id": kw, "url": f"https://www.douyin.com/note/{kw}"}], "items": []}

    fake_eng.keyword_handler = handler
    monkeypatch.setattr(native_collector, "get_engine", lambda: fake_eng)

    # 1) verification_required -> paused_verification -> resume -> completed
    code, _, batch1 = _http_json(
        local_server + "/api/v1/collections/batch",
        method="POST",
        payload={"keywords": ["词1", "词2", "词3"], "direct_download": False, "sleep_min": 0, "sleep_max": 0},
    )
    assert code == 202
    b1_id = batch1["batch_id"]

    paused_v = _wait_until(
        lambda: (lambda b: b if b.get("status") == "paused_verification" else None)(
            _http_json(f"{local_server}/api/v1/collections/batch/{b1_id}")[2]
        )
    )
    assert paused_v["current_index"] == 1
    assert paused_v["items"][0]["status"] == "completed"
    assert paused_v["items"][1]["status"] == "verification_required"

    r_code, _, r_body = _http_json(f"{local_server}/api/v1/collections/batch/{b1_id}/resume", method="POST", payload={})
    assert r_code == 200
    assert r_body["status"] == "running"
    assert fake_eng.consume_calls >= 1
    assert fake_eng._verification_required is False

    completed_b1 = _wait_until(
        lambda: (lambda b: b if b.get("status") == "completed" else None)(
            _http_json(f"{local_server}/api/v1/collections/batch/{b1_id}")[2]
        )
    )
    assert [it["status"] for it in completed_b1["items"]] == ["completed", "completed", "completed"]

    # 2) pause -> paused -> resume -> cancel
    code2, _, batch2 = _http_json(
        local_server + "/api/v1/collections/batch",
        method="POST",
        payload={"keywords": ["慢词1", "词4"], "direct_download": False, "sleep_min": 0, "sleep_max": 0},
    )
    assert code2 == 202
    b2_id = batch2["batch_id"]
    assert in_slow_kw.wait(5.0)

    p_code, _, p_body = _http_json(f"{local_server}/api/v1/collections/batch/{b2_id}/pause", method="POST", payload={})
    assert p_code == 200
    assert p_body["pause_requested"] is True
    gate_slow.set()

    paused_b2 = _wait_until(
        lambda: (lambda b: b if b.get("status") == "paused" else None)(
            _http_json(f"{local_server}/api/v1/collections/batch/{b2_id}")[2]
        )
    )
    assert paused_b2["current_index"] == 1
    assert paused_b2["items"][1]["status"] == "pending"

    c_code, _, c_body = _http_json(f"{local_server}/api/v1/collections/batch/{b2_id}/cancel", method="POST", payload={})
    assert c_code == 200
    assert c_body["status"] == "cancelled"
    assert fake_eng.stop_calls >= 1


def test_app_collection_jobs_cancel_and_recover_endpoint(monkeypatch, local_server):
    fake_eng = _FakeCollectorEngine()
    fake_eng._busy = True
    monkeypatch.setattr(native_collector, "get_engine", lambda: fake_eng)

    now = time.time()
    with web_app.COLLECTION_TASKS_LOCK:
        web_app.COLLECTION_TASKS["job_stuck_1"] = {
            "job_id": "job_stuck_1",
            "kind": "keyword",
            "label": "抖音关键词：卡住1",
            "status": "discovering",
            "stage": "scrolling",
            "created_at": now - 20,
            "updated_at": now - 10,
            "message": "正在采集",
        }
        web_app.COLLECTION_TASKS["job_stuck_2"] = {
            "job_id": "job_stuck_2",
            "kind": "keyword",
            "label": "抖音关键词：卡住2",
            "status": "queued",
            "stage": "queued",
            "created_at": now - 5,
            "updated_at": now - 5,
            "message": "排队中",
        }
    with web_app.COLLECTION_BATCHES_LOCK:
        web_app.COLLECTION_BATCHES["batch_stuck_1"] = {
            "batch_id": "batch_stuck_1",
            "status": "running",
            "current_index": 0,
            "paused_reason": "",
            "pause_requested": False,
            "active_job_id": "job_stuck_2",
            "created_at": now - 5,
            "updated_at": now - 5,
            "finished_at": 0,
            "platform": "douyin",
            "items": [{"keyword": "卡住2", "status": "running", "job_id": "job_stuck_2"}],
        }

    jobs_code, _, jobs_body = _http_json(local_server + "/api/v1/collections/jobs")
    assert jobs_code == 200
    assert jobs_body["total"] == 2
    assert jobs_body["summary"]["active"] == 2

    can_code, _, can_body = _http_json(local_server + "/api/v1/collections/jobs/job_stuck_1/cancel", method="POST", payload={})
    assert can_code == 200
    assert can_body["status"] == "cancelled"
    assert can_body["cancelled"] is True
    assert fake_eng.stop_calls == 1

    rec_code, _, rec_body = _http_json(local_server + "/api/v1/collections/recover", method="POST", payload={"force_close": True})
    assert rec_code == 200
    assert rec_body["status"] == "ok"
    assert rec_body["recovered_jobs"] == ["job_stuck_2"]
    assert rec_body["recovered_count"] == 1
    assert rec_body["paused_batches"] == ["batch_stuck_1"]
    assert fake_eng.recover_calls == [True]
    assert rec_body["capabilities"]["busy"] is False


def test_openapi_and_capabilities_include_new_endpoints_and_actions(local_server):
    cap_code, _, cap = _http_json(local_server + "/api/v1/capabilities")
    assert cap_code == 200
    for action in ("focus_browser", "recover_engine", "reset_browser", "rule_health", "ingest_artworks"):
        assert action in cap["engine_actions"]
    for ep_key in (
        "collection_batch_create",
        "collection_batch_list",
        "collection_batch_status",
        "collection_batch_pause",
        "collection_batch_resume",
        "collection_batch_cancel",
        "collection_jobs",
        "collection_job_cancel",
        "collection_recover",
    ):
        assert ep_key in cap["endpoints"]

    oa_code, _, spec = _http_json(local_server + "/api/openapi.json")
    assert oa_code == 200
    paths = spec["paths"]
    for p in (
        "/api/v1/collections/batch",
        "/api/v1/collections/batch/{batch_id}",
        "/api/v1/collections/batch/{batch_id}/pause",
        "/api/v1/collections/batch/{batch_id}/resume",
        "/api/v1/collections/batch/{batch_id}/cancel",
        "/api/v1/collections/jobs",
        "/api/v1/collections/jobs/{job_id}/cancel",
        "/api/v1/collections/recover",
    ):
        assert p in paths
    assert "BatchCollectionRequest" in spec["components"]["schemas"]
    assert "BatchCollectionStatus" in spec["components"]["schemas"]
    engine_enum = paths["/api/v1/workbench/engine"]["post"]["requestBody"]["content"]["application/json"]["schema"]["properties"]["action"]["enum"]
    for action in ("focus_browser", "recover_engine", "reset_browser", "rule_health", "ingest_artworks"):
        assert action in engine_enum


# ── 4. universal_downloader.ai_ctl CLI tests ─────────────────────────────────


def test_ai_ctl_cli_commands_and_proxy_bypass(monkeypatch, local_server, isolated_env, tmp_path, capsys):
    # Set bogus system proxies to verify ai_ctl bypasses HTTP_PROXY/HTTPS_PROXY
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:9")
    monkeypatch.setenv("HTTPS_PROXY", "http://127.0.0.1:9")

    fake_eng = _FakeCollectorEngine()
    hold_batch = threading.Event()

    def slow_handler(plat, kw, kwargs):
        if kw == "暂停测试词1":
            hold_batch.wait(2.0)
        return {"success": True, "discovered_links": [], "candidates": [], "items": []}

    fake_eng.keyword_handler = slow_handler
    monkeypatch.setattr(native_collector, "get_engine", lambda: fake_eng)
    monkeypatch.setattr(
        workbench_store,
        "ingest_downloaded_packages",
        lambda dirs, cfg, source_label="", platform_hint="": {
            "attempted": len(dirs),
            "ingested": 0,
            "filtered": 0,
            "failed": 0,
            "copy_only": True,
            "results": [],
            "by_source": {},
            "summary": "模拟入库",
        },
    )

    def _run_cli(argv):
        capsys.readouterr()
        rc = ai_ctl.main(argv, base_url=local_server)
        out = capsys.readouterr().out.strip()
        assert out, f"No JSON output for {argv}"
        parsed = json.loads(out)
        return rc, parsed

    rc, health = _run_cli(["health"])
    assert rc == 0 and health["status"] == "ok"

    rc, caps = _run_cli(["capabilities"])
    assert rc == 0 and "collection_recover" in caps["endpoints"]

    rc, ccaps = _run_cli(["collection-capabilities"])
    assert rc == 0 and ccaps["available"] is True

    rc, openapi = _run_cli(["openapi"])
    assert rc == 0 and "/api/v1/collections/batch" in openapi["paths"]

    rc, rec = _run_cli(["recover"])
    assert rc == 0 and rec["status"] == "ok"

    # Batch start -> status -> pause -> resume -> cancel
    rc, b_created = _run_cli([
        "batch-start",
        "--keywords", "暂停测试词1", "词2",
        "--platform", "douyin",
        "--no-direct-download",
        "--sleep-min", "0",
        "--sleep-max", "0",
    ])
    assert rc == 0
    bid = b_created["batch_id"]

    rc, b_list = _run_cli(["batch-list"])
    assert rc == 0 and b_list["total"] >= 1

    rc, b_stat = _run_cli(["batch-status", "--batch-id", bid])
    assert rc == 0 and b_stat["batch_id"] == bid

    rc, b_pause = _run_cli(["batch-pause", "--batch-id", bid])
    assert rc == 0 and b_pause["batch_id"] == bid
    hold_batch.set()

    _wait_until(
        lambda: _run_cli(["batch-status", "--batch-id", bid])[1].get("status") in {"paused", "completed"}
    )
    if _run_cli(["batch-status", "--batch-id", bid])[1].get("status") == "paused":
        rc, b_res = _run_cli(["batch-resume", "--batch-id", bid])
        assert rc == 0 and b_res["status"] == "running"

    # Create a second batch specifically to test batch-cancel cleanly
    hold_batch.clear()
    rc, b2 = _run_cli([
        "batch-start",
        "--keywords", "暂停测试词1", "词3",
        "--no-direct-download",
        "--sleep-min", "0",
        "--sleep-max", "0",
    ])
    assert rc == 0
    rc, b2_cancel = _run_cli(["batch-cancel", "--batch-id", b2["batch_id"]])
    hold_batch.set()
    assert rc == 0 and b2_cancel["status"] == "cancelled"

    rc, cjobs = _run_cli(["collect-jobs"])
    assert rc == 0 and "jobs" in cjobs

    # Workbench & ingest
    rc, kw_add = _run_cli(["keywords", "--op", "add", "--keyword", "千岛湖团建", "--platform", "douyin"])
    assert rc == 0
    rc, kw_list = _run_cli(["keywords", "--op", "list"])
    assert rc == 0 and any(it["keyword"] == "千岛湖团建" for it in kw_list["items"])

    rc, au_list = _run_cli(["authors", "--op", "list"])
    assert rc == 0 and "items" in au_list

    rc, aw_list = _run_cli(["artworks", "--op", "list", "--mode", "history"])
    assert rc == 0 and "items" in aw_list

    pkg_dir = tmp_path / "sample_pkg"
    pkg_dir.mkdir()
    rc, ing_res = _run_cli(["ingest", "--package-dirs", str(pkg_dir)])
    assert rc == 0 and ing_res["status"] == "ok"

    # Browser subcommands
    for sub in ("status", "focus", "recover", "reset", "rule-health"):
        rc, br_res = _run_cli(["browser", sub])
        assert rc == 0 and isinstance(br_res, dict)

    # Settings get/set
    rc, set_get = _run_cli(["settings", "get"])
    assert rc == 0 and "software" in set_get
    rc, set_put = _run_cli(["settings", "set", "--json", json.dumps({"software": {"theme": "dark"}})])
    assert rc == 0 and set_put["software"]["theme"] == "dark"

    # Clipboard / jobs / notify-test
    rc, clip_res = _run_cli(["clipboard", "--enabled", "status"])
    assert rc == 0 and clip_res["status"] == "ok"
    rc, jobs_res = _run_cli(["jobs"])
    assert rc == 0 and "queue" in jobs_res
    rc, notif_res = _run_cli(["notify-test"])
    assert rc == 0 and notif_res["status"] == "ok"

    # Error responses emit structured JSON and non-zero exit code
    rc_err, err_json = _run_cli(["batch-status", "--batch-id", "does-not-exist"])
    assert rc_err != 0
    assert err_json["ok"] is False
    assert "error" in err_json


def test_recent_collection_zone_hardlink_and_7day_prune(tmp_path):
    import os
    from datetime import date, datetime
    import material_ingestor as mi

    mat_root = tmp_path / "图文原料"
    recent_root = mat_root / "00-最近采集区（7天自动清理）"
    mat_root.mkdir(parents=True)
    recent_root.mkdir(parents=True)

    # Create pre-existing 8-day-old, 7-day-old, today, and non-date dirs
    old_8 = recent_root / "2026-11-23" / "old_pkg"
    keep_7 = recent_root / "2026-11-24" / "edge_pkg"
    keep_0 = recent_root / "2026-12-01" / "today_pkg"
    keep_other = recent_root / "手动保留说明"
    for d in (old_8, keep_7, keep_0, keep_other):
        d.mkdir(parents=True)
        (d / "note.txt").write_text("keep", encoding="utf-8")

    # Also test pruning does not remove real archived target file
    archived_real = mat_root / "01月" / "衢州" / "old_pkg"
    archived_real.mkdir(parents=True)
    real_img = archived_real / "1.png"
    real_img.write_bytes(b"real-image-bytes")
    os.link(real_img, old_8 / "1.png")

    prune_res = mi.prune_recent_collection_zone(
        recent_root, retention_days=7, now_date=date(2026, 12, 1)
    )
    assert prune_res["pruned_dates"] == ["2026-11-23"]
    assert not (recent_root / "2026-11-23").exists()
    assert (recent_root / "2026-11-24").is_dir()
    assert (recent_root / "2026-12-01").is_dir()
    assert keep_other.is_dir()
    assert real_img.read_bytes() == b"real-image-bytes"

    # End-to-end ingest_work_package creates hardlink in recent_collection_dir
    src_pkg = tmp_path / "downloads" / "评2-赞10-衢州冬季团建温泉攻略-测试号"
    src_pkg.mkdir(parents=True)
    png_bytes = (
        b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x02\x00\x00\x00\x02\x08\x02\x00\x00\x00\xfd\xd4\x9as"
        b"\x00\x00\x00\x14IDATx\x9cc\xf8\xcf\xc0\x80\x01\x01\x00\x00\x00\x00\xff\xff\x03\x00\x07\x85\x01\x81"
        b"\x7f\x92\xbd\xd2\x00\x00\x00\x00IEND\xaeB`\x82"
    )
    (src_pkg / "P1.png").write_bytes(png_bytes + b"\x00" * 220)

    (mat_root / "12月").mkdir(exist_ok=True)
    (mat_root / "12月" / "江浙沪周边").mkdir(exist_ok=True)
    cfg = {
        "storage": {
            "material_root_dir": str(mat_root),
            "unclassified_downloads_dir": str(tmp_path / "00-待识别"),
            "recent_collection_dir": str(recent_root),
            "recent_collection_retention_days": 7,
        },
        "filter_rules": {"min_images_allowed": 1},
    }
    res = mi.ingest_work_package(src_pkg, config=cfg, copy_only=True, write_metadata=True)
    assert res["success"] is True
    target_dir = Path(res["target_dir"])
    recent_dir = Path(res["recent_collection_dir"])
    assert recent_dir.parent.name == datetime.now().strftime("%Y-%m-%d")
    assert recent_dir.is_dir()
    st_t = os.stat(target_dir / "P1.png")
    st_r = os.stat(recent_dir / "P1.png")
    assert st_t.st_ino == st_r.st_ino
    assert st_r.st_nlink >= 2
