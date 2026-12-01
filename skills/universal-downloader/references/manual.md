# Operator manual

## Current entry points

The current source version is 5.0.0, not yet released. Install dependencies from the complete repository with `pip install -e .` (or `.[stealth]`). Use `启动万能下载器.cmd` for the workbench, `universal-downloader-web` for Web mode, or `universal-downloader` for CLI downloads.

If the dedicated Xiaohongshu engine is not ready, use the repository or verified release's `安装万能下载器引擎.bat`, then run `python scripts/check.py` from this skill folder. A `ready: true` response confirms local engine initialization, not successful access to a particular platform work.

## Collect or download

- Metadata only: use the unified collector workflow and register actual returned fields in the workbench artwork list. Do not submit a media-download job.
- Authorized download: prefer the existing local API at `http://127.0.0.1:5678`; retain the job ID and poll its final state.
- CLI fallback, share text: `python scripts/download.py --text "分享文本" --output "./素材" --mode cautious`.
- CLI fallback, UTF-8 file: `python scripts/download.py --file "./links.txt" --output "./素材" --mode cautious`.

The script prints JSON. Report success only after the returned media files exist. Work folders contain actual media and `文案.txt`; optional metadata follows the chosen interface and settings. Centralized Windows success history is `%LOCALAPPDATA%\UniversalDownloader\history.json`. Workbench/browser state is `~/.universal-downloader`; clipboard and archive paths follow local project configuration.

## Failure handling

- `ready: false`: inspect the reported initialization error and configured engine home; do not submit a job repeatedly.
- No supported URL: check the supplied share text and normalize escaped `https\://` forms.
- Platform login or bot confirmation: preserve progress and report the actual limitation. The workbench may use its own user-authorized isolated browser profile; do not import system browser cookies automatically.
- Transient transport failure: inspect the same task and output first, wait as indicated, then retry once if appropriate. Do not repeatedly retry login walls or unavailable media.
- Never switch to V1 automatically; it may download platform-watermarked media.
- New and old state roots both present: stop migration and reconcile using a recovery point; do not merge or overwrite silently.

## Maintenance

Keep source, launchers, build definitions, configuration examples and this skill in the same project repository. Do not upload private configuration, browser profiles, credentials, runtime queues, logs or media to GitHub. Large business media uses the project's registered manual private Drive synchronization workflow.
