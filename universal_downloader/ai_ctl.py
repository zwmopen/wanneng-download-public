"""Unified AI control CLI for the Universal Downloader local HTTP API."""

from __future__ import annotations

import argparse
import json
import os
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence
from urllib.parse import quote

import requests

DEFAULT_BASE_URL = "http://127.0.0.1:5678"
DEFAULT_TIMEOUT = 15.0
NO_PROXY = {"http": None, "https": None}

COLLECTION_ACTIVE_STATUSES = {"queued", "discovering", "download_queued", "running"}
DOWNLOAD_ACTIVE_STATUSES = {"queued", "running"}


class CliError(Exception):
    """Structured error raised during CLI execution."""

    def __init__(
        self,
        message: str,
        *,
        exit_code: int = 1,
        status_code: Optional[int] = None,
        detail: Any = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.exit_code = exit_code
        self.status_code = status_code
        self.detail = detail


class _JsonArgumentParser(argparse.ArgumentParser):
    """ArgumentParser that emits structured JSON errors."""

    def error(self, message: str) -> None:  # pragma: no cover - thin wrapper
        payload: Dict[str, Any] = {"ok": False, "error": message}
        print(json.dumps(payload, ensure_ascii=False), file=sys.stdout)
        self.exit(2)


def _ensure_utf8_stdio() -> None:
    for name in ("stdout", "stderr"):
        stream = getattr(sys, name, None)
        if stream is not None and hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass


def _dump_json(payload: Any, *, compact: bool = False) -> str:
    if compact:
        return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))
    return json.dumps(payload, ensure_ascii=False, indent=2)


def _load_json_payload(data_str: Optional[str] = None, json_file: Optional[str] = None) -> Dict[str, Any]:
    merged: Dict[str, Any] = {}
    if json_file:
        path = Path(json_file).expanduser()
        if not path.is_file():
            raise CliError(f"JSON 文件不存在：{path}")
        try:
            loaded = json.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, ValueError, json.JSONDecodeError) as exc:
            raise CliError(f"读取 JSON 文件失败：{exc}") from exc
        if not isinstance(loaded, dict):
            raise CliError("JSON 文件根节点必须是对象")
        merged.update(loaded)
    if data_str:
        try:
            loaded = json.loads(data_str)
        except (ValueError, json.JSONDecodeError) as exc:
            raise CliError(f"JSON 参数格式无效：{exc}") from exc
        if not isinstance(loaded, dict):
            raise CliError("--data/--json 参数必须是 JSON 对象")
        merged.update(loaded)
    return merged


def _read_lines_file(file_path: str) -> List[str]:
    path = Path(file_path).expanduser()
    if not path.is_file():
        raise CliError(f"文件不存在：{path}")
    try:
        raw = path.read_text(encoding="utf-8-sig")
    except OSError as exc:
        raise CliError(f"读取文件失败：{exc}") from exc
    return [line.strip() for line in raw.replace("\r", "\n").split("\n") if line.strip()]


class ApiClient:
    """HTTP client bypassing system proxies with hard per-request timeouts."""

    def __init__(self, base_url: str, timeout: float = DEFAULT_TIMEOUT) -> None:
        self.base_url = str(base_url or DEFAULT_BASE_URL).strip().rstrip("/")
        if not self.base_url:
            self.base_url = DEFAULT_BASE_URL
        self.timeout = float(timeout) if float(timeout) > 0 else DEFAULT_TIMEOUT
        self.session = requests.Session()
        self.session.trust_env = False
        self.session.proxies = dict(NO_PROXY)

    def request(
        self,
        method: str,
        path: str,
        *,
        params: Optional[Dict[str, Any]] = None,
        json_body: Optional[Dict[str, Any]] = None,
        headers: Optional[Dict[str, str]] = None,
    ) -> Any:
        url = f"{self.base_url}{path}"
        req_headers = {"Accept": "application/json"}
        if headers:
            req_headers.update(headers)
        try:
            resp = self.session.request(
                method=method.upper(),
                url=url,
                params=params,
                json=json_body,
                headers=req_headers,
                timeout=self.timeout,
                proxies=dict(NO_PROXY),
            )
        except requests.Timeout as exc:
            raise CliError(f"请求超时（>{self.timeout}s）：{method.upper()} {url}") from exc
        except requests.RequestException as exc:
            raise CliError(f"请求本地服务失败：{exc}") from exc

        try:
            body: Any = resp.json()
        except ValueError:
            body = {"raw_text": resp.text}

        if resp.status_code >= 400:
            err_msg = (
                str(body.get("error") or body.get("message") or f"HTTP {resp.status_code}")
                if isinstance(body, dict)
                else f"HTTP {resp.status_code}"
            )
            raise CliError(
                err_msg,
                exit_code=1,
                status_code=resp.status_code,
                detail=body,
            )
        return body


def _set_if_not_none(target: Dict[str, Any], key: str, value: Any) -> None:
    if value is not None:
        target[key] = value


def _wait_for_job(
    client: ApiClient,
    status_path: str,
    active_statuses: set[str],
    wait_timeout: float,
    poll_interval: float,
) -> Dict[str, Any]:
    deadline = time.monotonic() + max(1.0, float(wait_timeout))
    interval = max(0.1, float(poll_interval))
    last: Dict[str, Any] = {}
    while True:
        res = client.request("GET", status_path)
        last = res if isinstance(res, dict) else {"result": res}
        status = str(last.get("status") or "").strip().lower()
        if status not in active_statuses:
            return last
        if time.monotonic() >= deadline:
            raise CliError(
                f"等待任务完成超时（>{wait_timeout}s）",
                detail=last,
            )
        time.sleep(min(interval, max(0.05, deadline - time.monotonic())))


def _handle_collect_keyword(client: ApiClient, args: argparse.Namespace) -> Any:
    payload = _load_json_payload(args.data, args.json_file)
    _set_if_not_none(payload, "keyword", args.keyword)
    _set_if_not_none(payload, "platform", args.platform)
    _set_if_not_none(payload, "count", args.count)
    _set_if_not_none(payload, "media_type", args.media_type)
    _set_if_not_none(payload, "min_images", args.min_images)
    _set_if_not_none(payload, "max_images", args.max_images)
    _set_if_not_none(payload, "direct_download", args.direct_download)
    _set_if_not_none(payload, "auto_ingest_material", args.auto_ingest)
    _set_if_not_none(payload, "skip_downloaded_history", args.skip_downloaded_history)
    if args.no_filter is not None:
        payload["no_filter"] = args.no_filter
    _set_if_not_none(payload, "web_sort", args.web_sort)
    _set_if_not_none(payload, "web_publish_time", args.web_publish_time)
    _set_if_not_none(payload, "juguang_category", args.juguang_category)
    _set_if_not_none(payload, "output_dir", args.output_dir)
    _set_if_not_none(payload, "mode", args.mode)
    _set_if_not_none(payload, "image_format", args.image_format)
    _set_if_not_none(payload, "title_template", args.title_template)
    if not str(payload.get("keyword") or "").strip():
        raise CliError("collect-keyword 需要提供 --keyword 或 JSON 中的 keyword")

    headers = {"Idempotency-Key": args.idempotency_key} if args.idempotency_key else None
    created = client.request("POST", "/api/v1/collections/keyword", json_body=payload, headers=headers)
    if args.wait and isinstance(created, dict) and created.get("job_id"):
        return _wait_for_job(
            client,
            f"/api/v1/collections/jobs/{quote(str(created['job_id']), safe='')}",
            COLLECTION_ACTIVE_STATUSES,
            args.wait_timeout,
            args.poll_interval,
        )
    return created


def _handle_collect_homepage(client: ApiClient, args: argparse.Namespace) -> Any:
    payload = _load_json_payload(args.data, args.json_file)
    _set_if_not_none(payload, "profile_url", args.profile_url)
    _set_if_not_none(payload, "max_works", args.max_works)
    _set_if_not_none(payload, "min_images", args.min_images)
    _set_if_not_none(payload, "max_images", args.max_images)
    _set_if_not_none(payload, "direct_download", args.direct_download)
    _set_if_not_none(payload, "auto_ingest_material", args.auto_ingest)
    _set_if_not_none(payload, "skip_downloaded_history", args.skip_downloaded_history)
    _set_if_not_none(payload, "output_dir", args.output_dir)
    _set_if_not_none(payload, "mode", args.mode)
    _set_if_not_none(payload, "image_format", args.image_format)
    _set_if_not_none(payload, "title_template", args.title_template)
    if not str(payload.get("profile_url") or "").strip():
        raise CliError("collect-homepage 需要提供 --profile-url 或 JSON 中的 profile_url")

    headers = {"Idempotency-Key": args.idempotency_key} if args.idempotency_key else None
    created = client.request("POST", "/api/v1/collections/homepage", json_body=payload, headers=headers)
    if args.wait and isinstance(created, dict) and created.get("job_id"):
        return _wait_for_job(
            client,
            f"/api/v1/collections/jobs/{quote(str(created['job_id']), safe='')}",
            COLLECTION_ACTIVE_STATUSES,
            args.wait_timeout,
            args.poll_interval,
        )
    return created


def _handle_batch_start(client: ApiClient, args: argparse.Namespace) -> Any:
    payload = _load_json_payload(args.data, args.json_file)
    keywords: List[str] = []
    if isinstance(payload.get("keywords"), list):
        keywords.extend(str(k).strip() for k in payload["keywords"] if str(k).strip())
    if args.keywords:
        keywords.extend(str(k).strip() for k in args.keywords if str(k).strip())
    if args.keywords_file:
        keywords.extend(_read_lines_file(args.keywords_file))
    if keywords:
        # Preserve order while deduplicating empty strings
        payload["keywords"] = list(dict.fromkeys(keywords))
    if not payload.get("keywords"):
        raise CliError("batch-start 需要提供 --keywords 或 --keywords-file")

    _set_if_not_none(payload, "platform", args.platform)
    _set_if_not_none(payload, "count", args.count)
    _set_if_not_none(payload, "media_type", args.media_type)
    _set_if_not_none(payload, "min_images", args.min_images)
    _set_if_not_none(payload, "max_images", args.max_images)
    _set_if_not_none(payload, "direct_download", args.direct_download)
    _set_if_not_none(payload, "auto_ingest_material", args.auto_ingest)
    _set_if_not_none(payload, "skip_downloaded_history", args.skip_downloaded_history)
    _set_if_not_none(payload, "sleep_min", args.sleep_min)
    _set_if_not_none(payload, "sleep_max", args.sleep_max)
    _set_if_not_none(payload, "web_sort", args.web_sort)
    _set_if_not_none(payload, "web_publish_time", args.web_publish_time)
    _set_if_not_none(payload, "juguang_category", args.juguang_category)
    _set_if_not_none(payload, "output_dir", args.output_dir)
    _set_if_not_none(payload, "mode", args.mode)
    _set_if_not_none(payload, "image_format", args.image_format)
    _set_if_not_none(payload, "title_template", args.title_template)
    return client.request("POST", "/api/v1/collections/batch", json_body=payload)


def _handle_keywords(client: ApiClient, args: argparse.Namespace) -> Any:
    op = str(args.op or "list").strip()
    if op == "list":
        params: Dict[str, Any] = {}
        _set_if_not_none(params, "platform", args.platform)
        _set_if_not_none(params, "search", args.search)
        _set_if_not_none(params, "group", args.group)
        _set_if_not_none(params, "sort_by", args.sort_by)
        _set_if_not_none(params, "sort_dir", args.sort_dir)
        return client.request("GET", "/api/v1/workbench/keywords", params=params or None)

    payload = _load_json_payload(args.data, args.json_file)
    payload["op"] = op
    _set_if_not_none(payload, "platform", args.platform)
    _set_if_not_none(payload, "group", args.group)
    _set_if_not_none(payload, "remark", args.remark)
    _set_if_not_none(payload, "id", args.id)
    _set_if_not_none(payload, "ids", args.ids)
    _set_if_not_none(payload, "checked", args.checked)
    _set_if_not_none(payload, "mode", args.select_mode)
    _set_if_not_none(payload, "text", args.text)
    if args.keyword:
        if op == "edit_item":
            payload["keyword"] = args.keyword
        else:
            existing = list(payload.get("keywords") or []) if isinstance(payload.get("keywords"), list) else []
            existing.append(args.keyword)
            payload["keywords"] = existing
    if args.keywords:
        existing = list(payload.get("keywords") or []) if isinstance(payload.get("keywords"), list) else []
        existing.extend(args.keywords)
        payload["keywords"] = existing
    return client.request("POST", "/api/v1/workbench/keywords", json_body=payload)


def _handle_authors(client: ApiClient, args: argparse.Namespace) -> Any:
    op = str(args.op or "list").strip()
    if op == "list":
        params: Dict[str, Any] = {}
        _set_if_not_none(params, "platform", args.platform)
        _set_if_not_none(params, "search", args.search)
        _set_if_not_none(params, "group", args.group)
        _set_if_not_none(params, "sort_by", args.sort_by)
        _set_if_not_none(params, "sort_dir", args.sort_dir)
        return client.request("GET", "/api/v1/workbench/authors", params=params or None)

    payload = _load_json_payload(args.data, args.json_file)
    payload["op"] = op
    _set_if_not_none(payload, "platform", args.platform)
    _set_if_not_none(payload, "group", args.group)
    _set_if_not_none(payload, "remark", args.remark)
    _set_if_not_none(payload, "name", args.name)
    _set_if_not_none(payload, "url", args.url)
    _set_if_not_none(payload, "urls", args.urls)
    _set_if_not_none(payload, "text", args.text)
    _set_if_not_none(payload, "id", args.id)
    _set_if_not_none(payload, "ids", args.ids)
    _set_if_not_none(payload, "checked", args.checked)
    _set_if_not_none(payload, "mode", args.select_mode)
    return client.request("POST", "/api/v1/workbench/authors", json_body=payload)


def _handle_artworks(client: ApiClient, args: argparse.Namespace) -> Any:
    op = str(args.op or "list").strip()
    if op == "list":
        params: Dict[str, Any] = {}
        _set_if_not_none(params, "mode", args.mode)
        _set_if_not_none(params, "search", args.search)
        _set_if_not_none(params, "platform", args.platform)
        _set_if_not_none(params, "artwork_type", args.artwork_type)
        _set_if_not_none(params, "include_kw", args.include_kw)
        _set_if_not_none(params, "exclude_kw", args.exclude_kw)
        _set_if_not_none(params, "sort_by", args.sort_by)
        _set_if_not_none(params, "sort_dir", args.sort_dir)
        _set_if_not_none(params, "min_likes", args.min_likes)
        _set_if_not_none(params, "min_comments", args.min_comments)
        _set_if_not_none(params, "min_favorites", args.min_favorites)
        _set_if_not_none(params, "min_images", args.min_images)
        return client.request("GET", "/api/v1/workbench/artworks", params=params or None)

    payload = _load_json_payload(args.data, args.json_file)
    payload["op"] = op
    if op == "batch_select" and args.select_mode is not None:
        payload["mode"] = args.select_mode
    elif args.mode is not None:
        payload["mode"] = args.mode
    _set_if_not_none(payload, "id", args.id)
    _set_if_not_none(payload, "ids", args.ids)
    _set_if_not_none(payload, "checked", args.checked)
    _set_if_not_none(payload, "output_dir", args.output_dir)
    _set_if_not_none(payload, "image_format", args.image_format)
    if args.force_redownload is not None:
        payload["force_redownload"] = args.force_redownload
    if args.auto_ingest is not None:
        payload["auto_ingest_material"] = args.auto_ingest
    return client.request("POST", "/api/v1/workbench/artworks", json_body=payload)


def _handle_ingest(client: ApiClient, args: argparse.Namespace) -> Any:
    params = _load_json_payload(args.data, args.json_file)
    if args.package_dirs:
        params["package_dirs"] = list(args.package_dirs)
    _set_if_not_none(params, "auto_ingest_copy_only", args.auto_ingest_copy_only)
    _set_if_not_none(params, "auto_ingest_config_path", args.auto_ingest_config_path)
    return client.request(
        "POST",
        "/api/v1/workbench/engine",
        json_body={"action": "ingest_artworks", "params": params},
    )


def _handle_download(client: ApiClient, args: argparse.Namespace) -> Any:
    payload = _load_json_payload(args.data, args.json_file)
    urls: List[str] = []
    if isinstance(payload.get("urls"), list):
        urls.extend(str(u).strip() for u in payload["urls"] if str(u).strip())
    if args.urls:
        urls.extend(str(u).strip() for u in args.urls if str(u).strip())
    if args.file:
        urls.extend(_read_lines_file(args.file))
    if urls:
        payload["urls"] = urls
    _set_if_not_none(payload, "text", args.text)
    _set_if_not_none(payload, "output_dir", args.output_dir)
    _set_if_not_none(payload, "mode", args.mode)
    _set_if_not_none(payload, "image_format", args.image_format)
    if not payload.get("urls") and not str(payload.get("text") or "").strip():
        raise CliError("download 需要提供 --urls、--file 或 --text")

    headers = {"Idempotency-Key": args.idempotency_key} if args.idempotency_key else None
    created = client.request("POST", "/api/v1/jobs", json_body=payload, headers=headers)
    if args.wait and isinstance(created, dict) and created.get("job_id"):
        return _wait_for_job(
            client,
            f"/api/v1/jobs/{quote(str(created['job_id']), safe='')}",
            DOWNLOAD_ACTIVE_STATUSES,
            args.wait_timeout,
            args.poll_interval,
        )
    return created


def _handle_browser(client: ApiClient, args: argparse.Namespace) -> Any:
    action_map = {
        "status": "browser_status",
        "login": "open_platform_login",
        "focus": "focus_browser",
        "hide": "hide_browser",
        "profiles": "list_profiles",
        "create-profile": "create_profile",
        "switch-profile": "switch_profile",
        "delete-profile": "delete_profile",
        "reset": "reset_browser",
        "recover": "recover_engine",
        "rule-health": "rule_health",
        "start": "start_engine",
    }
    sub = args.browser_cmd
    action = action_map[sub]
    params = _load_json_payload(getattr(args, "data", None), getattr(args, "json_file", None))
    _set_if_not_none(params, "platform", getattr(args, "platform", None))
    _set_if_not_none(params, "name", getattr(args, "name", None))
    _set_if_not_none(params, "topmost", getattr(args, "topmost", None))
    _set_if_not_none(params, "open_login", getattr(args, "open_login", None))
    return client.request(
        "POST",
        "/api/v1/workbench/engine",
        json_body={"action": action, "params": params},
    )


def _handle_settings(client: ApiClient, args: argparse.Namespace) -> Any:
    sub = getattr(args, "settings_cmd", None) or "get"
    if sub == "get":
        return client.request("GET", "/api/v1/workbench/settings")
    raw_json = getattr(args, "json", None) or getattr(args, "data", None)
    raw_file = getattr(args, "file", None) or getattr(args, "json_file", None)
    payload = _load_json_payload(raw_json, raw_file)
    if not payload:
        raise CliError("settings set 需要通过 --json/--data 或 --file/--json-file 提供设置对象")
    return client.request("POST", "/api/v1/workbench/settings", json_body=payload)


def _dispatch(client: ApiClient, args: argparse.Namespace) -> Any:
    cmd = args.command
    if cmd == "health":
        return client.request("GET", "/api/v1/health")
    if cmd == "capabilities":
        return client.request("GET", "/api/v1/capabilities")
    if cmd == "collection-capabilities":
        return client.request("GET", "/api/v1/collections/capabilities")
    if cmd == "openapi":
        return client.request("GET", "/api/openapi.json")
    if cmd == "shutdown":
        return client.request("POST", "/api/v1/server/shutdown", json_body={})
    if cmd == "recover":
        payload = _load_json_payload(args.data, args.json_file)
        if args.force_close is not None:
            payload["force_close"] = args.force_close
        return client.request("POST", "/api/v1/collections/recover", json_body=payload)
    if cmd == "collect-keyword":
        return _handle_collect_keyword(client, args)
    if cmd == "collect-homepage":
        return _handle_collect_homepage(client, args)
    if cmd == "collect-jobs":
        params = {"limit": args.limit} if args.limit is not None else None
        return client.request("GET", "/api/v1/collections/jobs", params=params)
    if cmd == "collect-job":
        return client.request("GET", f"/api/v1/collections/jobs/{quote(args.job_id, safe='')}")
    if cmd == "collect-cancel":
        return client.request("POST", f"/api/v1/collections/jobs/{quote(args.job_id, safe='')}/cancel", json_body={})
    if cmd == "stop":
        return client.request("POST", "/api/v1/workbench/engine", json_body={"action": "stop_keyword", "params": {}})
    if cmd == "resume":
        return client.request("POST", "/api/v1/workbench/engine", json_body={"action": "resume_keyword", "params": {}})
    if cmd == "batch-start":
        return _handle_batch_start(client, args)
    if cmd == "batch-list":
        return client.request("GET", "/api/v1/collections/batch")
    if cmd == "batch-status":
        return client.request("GET", f"/api/v1/collections/batch/{quote(args.batch_id, safe='')}")
    if cmd == "batch-pause":
        return client.request("POST", f"/api/v1/collections/batch/{quote(args.batch_id, safe='')}/pause", json_body={})
    if cmd == "batch-resume":
        return client.request("POST", f"/api/v1/collections/batch/{quote(args.batch_id, safe='')}/resume", json_body={})
    if cmd == "batch-cancel":
        return client.request("POST", f"/api/v1/collections/batch/{quote(args.batch_id, safe='')}/cancel", json_body={})
    if cmd == "keywords":
        return _handle_keywords(client, args)
    if cmd == "authors":
        return _handle_authors(client, args)
    if cmd == "artworks":
        return _handle_artworks(client, args)
    if cmd == "ingest":
        return _handle_ingest(client, args)
    if cmd == "download":
        return _handle_download(client, args)
    if cmd == "jobs":
        if args.job_id:
            return client.request("GET", f"/api/v1/jobs/{quote(args.job_id, safe='')}")
        params: Dict[str, Any] = {}
        _set_if_not_none(params, "limit", args.limit)
        _set_if_not_none(params, "history_offset", args.history_offset)
        return client.request("GET", "/api/v1/jobs", params=params or None)
    if cmd == "clipboard":
        if args.enabled == "status":
            dashboard = client.request("GET", "/api/v1/jobs")
            collector = dashboard.get("collector", {}) if isinstance(dashboard, dict) else {}
            return {"status": "ok", "collector": collector}
        return client.request(
            "POST",
            "/api/v1/collector",
            json_body={"enabled": args.enabled == "on"},
        )
    if cmd == "browser":
        return _handle_browser(client, args)
    if cmd == "settings":
        return _handle_settings(client, args)
    if cmd == "notify-test":
        return client.request("POST", "/api/v1/workbench/engine", json_body={"action": "test_notification", "params": {}})
    if cmd == "ai-jobs":
        params = {"limit": args.limit} if args.limit is not None else None
        return client.request("GET", "/api/v1/workbench/ai-jobs", params=params)
    raise CliError(f"未知子命令：{cmd}", exit_code=2)


def _add_json_body_flags(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--data", default=None, help="直接传入 JSON 对象字符串")
    parser.add_argument("--json-file", default=None, help="从 JSON 文件读取请求参数")


def build_parser() -> argparse.ArgumentParser:
    """Build the argparse parser for universal_downloader.ai_ctl."""
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--base-url", default=argparse.SUPPRESS, help="本地服务地址（默认读取 UNIVERSAL_DOWNLOADER_URL 或 http://127.0.0.1:5678）")
    common.add_argument("--timeout", type=float, default=argparse.SUPPRESS, help="单次 HTTP 请求超时秒数（默认 15）")
    common.add_argument("--compact", action="store_true", default=argparse.SUPPRESS, help="输出单行紧凑 JSON")

    parser = _JsonArgumentParser(
        prog="ai_ctl",
        description="万能采集器 / 万能下载器 统一 AI 控制 CLI（强制 UTF-8、绕过系统代理、硬超时、严格 JSON 输出）",
    )
    parser.add_argument(
        "--base-url",
        default=None,
        help="本地服务地址（默认读取 UNIVERSAL_DOWNLOADER_URL 或 http://127.0.0.1:5678）",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=DEFAULT_TIMEOUT,
        help="单次 HTTP 请求超时秒数（默认 15）",
    )
    parser.add_argument("--compact", action="store_true", help="输出单行紧凑 JSON")

    subparsers = parser.add_subparsers(dest="command", required=True)

    # 系统与防卡死
    subparsers.add_parser("health", parents=[common], help="检查本地服务健康状态")
    subparsers.add_parser("capabilities", parents=[common], help="读取 API 能力与端点清单")
    subparsers.add_parser("collection-capabilities", parents=[common], help="读取原生采集内核在线与心跳状态")
    subparsers.add_parser("openapi", parents=[common], help="读取 OpenAPI 3.1 规范")
    subparsers.add_parser("shutdown", parents=[common], help="空闲时关闭本地服务")

    p_recover = subparsers.add_parser("recover", parents=[common], help="一键自愈释放卡死采集任务与引擎锁")
    p_recover.add_argument("--force-close", action=argparse.BooleanOptionalAction, default=None, help="是否强制关闭并重启浏览器工作线程")
    _add_json_body_flags(p_recover)

    # 采集任务
    p_ck = subparsers.add_parser("collect-keyword", parents=[common], help="提交关键词采集任务")
    p_ck.add_argument("--keyword", default=None, help="采集关键词")
    p_ck.add_argument("--platform", default=None, help="平台：douyin / xiaohongshu / juguang")
    p_ck.add_argument("--count", type=int, default=None, help="采集数量（0 表示全部）")
    p_ck.add_argument("--media-type", choices=["image", "video", "all"], default=None, help="媒体类型")
    p_ck.add_argument("--min-images", type=int, default=None, help="最少图片数")
    p_ck.add_argument("--max-images", type=int, default=None, help="最多图片数")
    p_ck.add_argument("--direct-download", action=argparse.BooleanOptionalAction, default=None, help="发现后是否直接下载")
    p_ck.add_argument("--auto-ingest", action=argparse.BooleanOptionalAction, default=None, help="是否自动入库")
    p_ck.add_argument("--skip-downloaded-history", action=argparse.BooleanOptionalAction, default=None, help="是否跳过历史已下载")
    p_ck.add_argument("--no-filter", action=argparse.BooleanOptionalAction, default=None, help="是否关闭过滤")
    p_ck.add_argument("--web-sort", default=None, help="排序方式")
    p_ck.add_argument("--web-publish-time", default=None, help="发布时间范围")
    p_ck.add_argument("--juguang-category", default=None, help="聚光类目")
    p_ck.add_argument("--output-dir", default=None, help="保存目录")
    p_ck.add_argument("--mode", default=None, help="下载节奏模式")
    p_ck.add_argument("--image-format", choices=["keep", "jpg", "png"], default=None, help="图片输出格式")
    p_ck.add_argument("--title-template", default=None, help="保存文件夹命名模板")
    p_ck.add_argument("--idempotency-key", default=None, help="幂等键")
    p_ck.add_argument("--wait", action="store_true", help="轮询等待采集任务结束")
    p_ck.add_argument("--wait-timeout", type=float, default=600.0, help="--wait 总等待秒数上限")
    p_ck.add_argument("--poll-interval", type=float, default=1.5, help="--wait 轮询间隔秒数")
    _add_json_body_flags(p_ck)

    p_ch = subparsers.add_parser("collect-homepage", parents=[common], help="提交主页采集任务")
    p_ch.add_argument("--profile-url", default=None, help="作者主页链接")
    p_ch.add_argument("--max-works", type=int, default=None, help="最多采集作品数")
    p_ch.add_argument("--min-images", type=int, default=None, help="最少图片数")
    p_ch.add_argument("--max-images", type=int, default=None, help="最多图片数")
    p_ch.add_argument("--direct-download", action=argparse.BooleanOptionalAction, default=None, help="发现后是否直接下载")
    p_ch.add_argument("--auto-ingest", action=argparse.BooleanOptionalAction, default=None, help="是否自动入库")
    p_ch.add_argument("--skip-downloaded-history", action=argparse.BooleanOptionalAction, default=None, help="是否跳过历史已下载")
    p_ch.add_argument("--output-dir", default=None, help="保存目录")
    p_ch.add_argument("--mode", default=None, help="下载节奏模式")
    p_ch.add_argument("--image-format", choices=["keep", "jpg", "png"], default=None, help="图片输出格式")
    p_ch.add_argument("--title-template", default=None, help="保存文件夹命名模板")
    p_ch.add_argument("--idempotency-key", default=None, help="幂等键")
    p_ch.add_argument("--wait", action="store_true", help="轮询等待采集任务结束")
    p_ch.add_argument("--wait-timeout", type=float, default=600.0, help="--wait 总等待秒数上限")
    p_ch.add_argument("--poll-interval", type=float, default=1.5, help="--wait 轮询间隔秒数")
    _add_json_body_flags(p_ch)

    p_cjobs = subparsers.add_parser("collect-jobs", parents=[common], help="查看最近采集任务列表")
    p_cjobs.add_argument("--limit", type=int, default=None, help="返回条数上限")

    p_cjob = subparsers.add_parser("collect-job", parents=[common], help="查看单个采集任务状态")
    p_cjob.add_argument("--job-id", required=True, help="采集任务 ID")

    p_ccancel = subparsers.add_parser("collect-cancel", parents=[common], help="取消指定采集任务")
    p_ccancel.add_argument("--job-id", required=True, help="采集任务 ID")

    subparsers.add_parser("stop", parents=[common], help="停止当前关键词采集（engine stop_keyword）")
    subparsers.add_parser("resume", parents=[common], help="继续已验证暂停的采集任务（engine resume_keyword）")

    # 批量队列
    p_bs = subparsers.add_parser("batch-start", parents=[common], help="创建非阻塞多关键词批量采集队列")
    p_bs.add_argument("--keywords", nargs="+", default=None, help="关键词列表")
    p_bs.add_argument("--keywords-file", default=None, help="每行一个关键词的文件路径")
    p_bs.add_argument("--platform", default=None, help="平台：douyin / xiaohongshu / juguang")
    p_bs.add_argument("--count", type=int, default=None, help="每个关键词采集条数")
    p_bs.add_argument("--media-type", choices=["image", "video", "all"], default=None, help="媒体类型")
    p_bs.add_argument("--min-images", type=int, default=None, help="最少图片数")
    p_bs.add_argument("--max-images", type=int, default=None, help="最多图片数")
    p_bs.add_argument("--direct-download", action=argparse.BooleanOptionalAction, default=None, help="是否直接下载")
    p_bs.add_argument("--auto-ingest", action=argparse.BooleanOptionalAction, default=None, help="是否自动入库")
    p_bs.add_argument("--skip-downloaded-history", action=argparse.BooleanOptionalAction, default=None, help="是否跳过已下载历史")
    p_bs.add_argument("--sleep-min", type=float, default=None, help="词间最小等待秒数")
    p_bs.add_argument("--sleep-max", type=float, default=None, help="词间最大等待秒数")
    p_bs.add_argument("--web-sort", default=None, help="排序方式")
    p_bs.add_argument("--web-publish-time", default=None, help="发布时间范围")
    p_bs.add_argument("--juguang-category", default=None, help="聚光类目")
    p_bs.add_argument("--output-dir", default=None, help="保存目录")
    p_bs.add_argument("--mode", default=None, help="下载节奏模式")
    p_bs.add_argument("--image-format", choices=["keep", "jpg", "png"], default=None, help="图片输出格式")
    p_bs.add_argument("--title-template", default=None, help="保存文件夹命名模板")
    _add_json_body_flags(p_bs)

    subparsers.add_parser("batch-list", parents=[common], help="列出批量采集队列")

    p_bst = subparsers.add_parser("batch-status", parents=[common], help="查看单个批量队列详细进度")
    p_bst.add_argument("--batch-id", required=True, help="批量队列 ID")

    p_bp = subparsers.add_parser("batch-pause", parents=[common], help="暂停批量队列")
    p_bp.add_argument("--batch-id", required=True, help="批量队列 ID")

    p_br = subparsers.add_parser("batch-resume", parents=[common], help="恢复批量队列")
    p_br.add_argument("--batch-id", required=True, help="批量队列 ID")

    p_bc = subparsers.add_parser("batch-cancel", parents=[common], help="取消批量队列")
    p_bc.add_argument("--batch-id", required=True, help="批量队列 ID")

    # 工作台管理与入库
    p_kw = subparsers.add_parser("keywords", parents=[common], help="管理工作台关键词")
    p_kw.add_argument("--op", default="list", help="操作：list / add / delete / toggle / batch_select / update_group 等")
    p_kw.add_argument("--platform", default=None, help="平台筛选或目标平台")
    p_kw.add_argument("--search", default=None, help="搜索关键词")
    p_kw.add_argument("--group", default=None, help="分组名称")
    p_kw.add_argument("--sort-by", default=None, help="排序字段")
    p_kw.add_argument("--sort-dir", default=None, help="排序方向 asc/desc")
    p_kw.add_argument("--keyword", default=None, help="单个关键词")
    p_kw.add_argument("--keywords", nargs="+", default=None, help="多个关键词")
    p_kw.add_argument("--text", default=None, help="多行关键词文本")
    p_kw.add_argument("--remark", default=None, help="备注")
    p_kw.add_argument("--id", default=None, help="记录 ID")
    p_kw.add_argument("--ids", nargs="+", default=None, help="多条记录 ID")
    p_kw.add_argument("--checked", action=argparse.BooleanOptionalAction, default=None, help="勾选状态")
    p_kw.add_argument("--select-mode", default=None, help="batch_select 模式 all/none/invert")
    _add_json_body_flags(p_kw)

    p_au = subparsers.add_parser("authors", parents=[common], help="管理工作台作者主页")
    p_au.add_argument("--op", default="list", help="操作：list / add / delete / toggle / batch_select / update_meta 等")
    p_au.add_argument("--platform", default=None, help="平台筛选或目标平台")
    p_au.add_argument("--search", default=None, help="搜索作者")
    p_au.add_argument("--group", default=None, help="分组名称")
    p_au.add_argument("--sort-by", default=None, help="排序字段")
    p_au.add_argument("--sort-dir", default=None, help="排序方向 asc/desc")
    p_au.add_argument("--name", default=None, help="作者名称")
    p_au.add_argument("--url", default=None, help="主页链接")
    p_au.add_argument("--urls", nargs="+", default=None, help="多个主页链接")
    p_au.add_argument("--text", default=None, help="多行主页链接文本")
    p_au.add_argument("--remark", default=None, help="备注")
    p_au.add_argument("--id", default=None, help="记录 ID")
    p_au.add_argument("--ids", nargs="+", default=None, help="多条记录 ID")
    p_au.add_argument("--checked", action=argparse.BooleanOptionalAction, default=None, help="勾选状态")
    p_au.add_argument("--select-mode", default=None, help="batch_select 模式 all/none/invert")
    _add_json_body_flags(p_au)

    p_aw = subparsers.add_parser("artworks", parents=[common], help="管理工作台作品列表")
    p_aw.add_argument("--op", default="list", help="操作：list / download / ingest / toggle / delete / export_csv 等")
    p_aw.add_argument("--mode", default=None, help="视图模式 current / history")
    p_aw.add_argument("--search", default=None, help="搜索文本")
    p_aw.add_argument("--platform", default=None, help="平台筛选")
    p_aw.add_argument("--artwork-type", default=None, help="作品类型筛选")
    p_aw.add_argument("--include-kw", default=None, help="包含词")
    p_aw.add_argument("--exclude-kw", default=None, help="排除词")
    p_aw.add_argument("--sort-by", default=None, help="排序字段")
    p_aw.add_argument("--sort-dir", default=None, help="排序方向")
    p_aw.add_argument("--min-likes", type=int, default=None, help="最少点赞")
    p_aw.add_argument("--min-comments", type=int, default=None, help="最少评论")
    p_aw.add_argument("--min-favorites", type=int, default=None, help="最少收藏")
    p_aw.add_argument("--min-images", type=int, default=None, help="最少图片数")
    p_aw.add_argument("--id", default=None, help="单条作品 ID")
    p_aw.add_argument("--ids", nargs="+", default=None, help="多条作品 ID")
    p_aw.add_argument("--checked", action=argparse.BooleanOptionalAction, default=None, help="勾选状态")
    p_aw.add_argument("--select-mode", default=None, help="batch_select 模式 all/none/invert")
    p_aw.add_argument("--output-dir", default=None, help="下载保存目录")
    p_aw.add_argument("--image-format", choices=["keep", "jpg", "png"], default=None, help="图片输出格式")
    p_aw.add_argument("--force-redownload", action=argparse.BooleanOptionalAction, default=None, help="是否强制重新下载")
    p_aw.add_argument("--auto-ingest", action=argparse.BooleanOptionalAction, default=None, help="下载后是否自动入库")
    _add_json_body_flags(p_aw)

    p_ing = subparsers.add_parser("ingest", parents=[common], help="触发素材入库（engine ingest_artworks）")
    p_ing.add_argument("--package-dirs", nargs="+", default=None, help="待入库素材目录列表；省略时自动扫描已下载未入库目录")
    p_ing.add_argument("--auto-ingest-copy-only", action=argparse.BooleanOptionalAction, default=None, help="入库时是否仅复制不删原目录")
    p_ing.add_argument("--auto-ingest-config-path", default=None, help="入库规则配置文件路径")
    _add_json_body_flags(p_ing)

    # 单作品下载与剪贴板
    p_dl = subparsers.add_parser("download", parents=[common], help="提交单作品/批量链接下载任务")
    p_dl.add_argument("--urls", nargs="*", default=None, help="待下载公开作品链接列表")
    p_dl.add_argument("-f", "--file", default=None, help="从文件读取链接")
    p_dl.add_argument("--text", default=None, help="整段分享文案")
    p_dl.add_argument("--output-dir", default=None, help="保存目录")
    p_dl.add_argument("--mode", default=None, help="下载节奏模式")
    p_dl.add_argument("--image-format", choices=["keep", "jpg", "png"], default=None, help="图片输出格式")
    p_dl.add_argument("--idempotency-key", default=None, help="幂等键")
    p_dl.add_argument("--wait", action="store_true", help="轮询等待下载任务结束")
    p_dl.add_argument("--wait-timeout", type=float, default=600.0, help="--wait 总等待秒数上限")
    p_dl.add_argument("--poll-interval", type=float, default=1.5, help="--wait 轮询间隔秒数")
    _add_json_body_flags(p_dl)

    p_jobs = subparsers.add_parser("jobs", parents=[common], help="查询单作品下载看板或单个任务")
    p_jobs.add_argument("--job-id", default=None, help="可选下载任务 ID")
    p_jobs.add_argument("--limit", type=int, default=None, help="列表条数上限")
    p_jobs.add_argument("--history-offset", type=int, default=None, help="历史偏移量")

    p_clip = subparsers.add_parser("clipboard", parents=[common], help="查看或控制剪贴板守护采集器")
    p_clip.add_argument("--enabled", choices=["on", "off", "status"], default="status", help="on/off/status")

    # 浏览器/登录/设置/通知
    p_br = subparsers.add_parser("browser", parents=[common], help="控制内置浏览器与引擎状态")
    br_sub = p_br.add_subparsers(dest="browser_cmd", required=True)
    for name, help_text in (
        ("status", "查看浏览器与采集能力状态"),
        ("hide", "隐藏内置浏览器窗口"),
        ("profiles", "列出浏览器隔离配置档"),
        ("reset", "重置浏览器引擎（reset_browser）"),
        ("recover", "恢复卡死引擎（recover_engine）"),
        ("rule-health", "查看平台规则与元素健康度"),
    ):
        sp = br_sub.add_parser(name, parents=[common], help=help_text)
        _add_json_body_flags(sp)

    for name, help_text in (
        ("login", "打开平台登录窗口"),
        ("start", "启动引擎并切换平台"),
    ):
        sp = br_sub.add_parser(name, parents=[common], help=help_text)
        sp.add_argument("--platform", default=None, help="平台：douyin / xiaohongshu / juguang")
        _add_json_body_flags(sp)

    sp_focus = br_sub.add_parser("focus", parents=[common], help="置顶聚焦内置浏览器窗口")
    sp_focus.add_argument("--platform", default=None, help="平台")
    sp_focus.add_argument("--topmost", action=argparse.BooleanOptionalAction, default=None, help="是否置顶")
    sp_focus.add_argument("--open-login", action=argparse.BooleanOptionalAction, default=None, help="若未启动是否自动打开登录页")
    _add_json_body_flags(sp_focus)

    for name, help_text in (
        ("create-profile", "新建浏览器隔离配置档"),
        ("switch-profile", "切换浏览器隔离配置档"),
        ("delete-profile", "删除浏览器隔离配置档"),
    ):
        sp = br_sub.add_parser(name, parents=[common], help=help_text)
        sp.add_argument("--name", required=True, help="配置档名称")
        _add_json_body_flags(sp)

    p_set = subparsers.add_parser("settings", parents=[common], help="读取或更新工作台设置")
    set_sub = p_set.add_subparsers(dest="settings_cmd", required=False)
    set_sub.add_parser("get", parents=[common], help="读取当前全部设置")
    sp_set = set_sub.add_parser("set", parents=[common], help="更新工作台设置")
    sp_set.add_argument("--json", default=None, help="JSON 设置补丁字符串")
    sp_set.add_argument("--file", default=None, help="JSON 设置文件路径")
    _add_json_body_flags(sp_set)

    subparsers.add_parser("notify-test", parents=[common], help="发送桌面与飞书测试通知")

    p_aijobs = subparsers.add_parser("ai-jobs", parents=[common], help="查看 AI 与后台采集流水")
    p_aijobs.add_argument("--limit", type=int, default=None, help="返回条数上限")

    return parser


def main(argv: Optional[Sequence[str]] = None, base_url: Optional[str] = None) -> int:
    """CLI entrypoint returning an integer exit code."""
    _ensure_utf8_stdio()
    parser = build_parser()
    try:
        args = parser.parse_args(list(argv) if argv is not None else None)
    except SystemExit as exc:
        return int(exc.code) if isinstance(exc.code, int) else 1

    compact = bool(getattr(args, "compact", False))
    resolved_url = (
        base_url
        or getattr(args, "base_url", None)
        or os.environ.get("UNIVERSAL_DOWNLOADER_URL")
        or DEFAULT_BASE_URL
    )
    timeout = float(getattr(args, "timeout", DEFAULT_TIMEOUT))

    try:
        client = ApiClient(base_url=resolved_url, timeout=timeout)
        result = _dispatch(client, args)
        print(_dump_json(result, compact=compact), file=sys.stdout)
        return 0
    except CliError as exc:
        err_payload: Dict[str, Any] = {"ok": False, "error": exc.message}
        if exc.status_code is not None:
            err_payload["status_code"] = exc.status_code
        if exc.detail is not None:
            err_payload["detail"] = exc.detail
        print(_dump_json(err_payload, compact=compact), file=sys.stdout)
        return exc.exit_code
    except Exception as exc:  # pragma: no cover - defensive fallback
        print(_dump_json({"ok": False, "error": str(exc)}, compact=compact), file=sys.stdout)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
