---
name: universal-downloader
description: Download public media from Xiaohongshu/RedNote, Douyin, X/Twitter, Bilibili, YouTube, TikTok, Instagram, Facebook, Pinterest, Reddit, Vimeo, Bluesky, and other locally supported public sites. Use when asked to download, save, batch archive, extract media or captions, retry a public link, or invoke the 万能下载器 through the unified local collector and downloader. Never use for private, access-controlled, DRM-protected, or unauthorized content.
---

# 万能下载器

Download only public works the user explicitly provides or authorizes. Mixed supported links are accepted. Xiaohongshu and Douyin use dedicated engines; other listed platforms use the local yt-dlp adapter. Keep all media local by default. Collection and downloading are separate actions: collecting links or metadata does not mean media is saved. Use the same workbench store for all AI collection; MCP is a metadata adapter within this flow, not a second collector.

## Workflow

For a user-provided public work, use the existing local 万能下载器 API at `http://127.0.0.1:5678` when available. For metadata only, use the collector metadata workflow and import the actual fields into its artwork list; do not submit a download job. For an authorized download, retain its job ID and poll through a terminal status. Inspect the output folder when status is unknown. Use the CLI below when the local API is unavailable.

1. Run `python scripts/check.py` and stop if `ready` is false.
2. Choose an output folder inside the user's requested scope. Default to `./universal_downloads` only when none is given.
3. Run `python scripts/download.py --text "<share text or links>" --output "<folder>" --mode cautious`.
   For a UTF-8 text file, replace `--text` with `--file <path>`.
4. Read the JSON printed by the script. Report success only when `success` is positive and the listed local files exist. Image format follows the configured engine; filenames use `封面-标题`, `内页1-标题` naming; videos use `视频-标题`.
5. Point the user to the downloaded media, `文案.txt`, and centralized `%LOCALAPPDATA%\UniversalDownloader\history.json` when history is needed.

## Video references

- Normalize escaped share URLs such as `https\://` before submission. Keep
  the input link and the resolved work ID as evidence. A matching title from
  search is insufficient to identify a work.
- An accepted job, resolved URL, empty directory, or partial file is not a
  verified download. For video analysis, verify the reported file with
  `ffprobe` and check that it has a video stream and positive duration.
- On failure, distinguish bridge or subprocess errors from platform page
  errors. Check the same job and local output first. Retry once through the
  configured local engine if the first run had a transient transport or
  bridge error. Report a persistent media-unavailable or platform access
  state with the exact stage and ask for a local reference file if needed.
- Keep reference media in the task work directory. For format adaptation,
  use the verified source to log timing, shot roles, transitions, captions,
  and audio cues. Use the user's own venue media and original production
  assets for the new video.

## Guardrails

- Do not request, extract, or reuse login credentials or cookies for normal public downloads.
- Do not silently use the legacy V1 watermark engine.
- Do not send links to third-party parsing websites unless the user explicitly opts in after a privacy warning.
- Do not bypass private-note, deleted-note, age, regional, or access controls.
- Use `cautious` by default. Use `fast` only for a small user-approved test batch.
- Preserve creator-embedded marks; remove only the platform-delivered watermark by selecting original media.
- If a platform demands login or bot confirmation, return the limitation and never import browser cookies automatically.
- Read `references/safety.md` before changing engines, network behavior, or installation scripts.
- Read `references/visual-language.md` before changing any Web, Windows, Android, or iPhone interface.

## Interfaces

- Recommended workbench: run `启动万能下载器.cmd`; Web mode uses `universal-downloader-web` or `python -m universal_downloader.web.app`. The workbench uses its isolated persistent browser profiles for collection.
- Standalone desktop UI: run `universal-downloader-desktop` or the packaged app; it is a separate frontend to the same download core.
- Android UI: build/install “万能下载器” from `android/`, then paste or share text. Read its current platform router before claiming parity with desktop.
- iPhone UI: build the SwiftUI client under `ios/`; use its local Files default or a user-authorized Files/iCloud Drive directory. It is independent from the other clients.
- Human CLI: run `universal-downloader "<share text>"`. The old `xhs-dl` command is no longer declared.
- Agent fallback: use `scripts/check.py` then `scripts/download.py`.
- Installation details: `references/manual.md`; older OpenClaw notes are historical and are not an active deployment requirement. Confirm current commands in `pyproject.toml`.
