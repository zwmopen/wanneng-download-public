# Historical OpenClaw installation notes

> Retired deployment reference. OpenClaw is not an active dependency, installation route or supported runtime for this project. Do not execute the commands below or recreate its deployment. Use `../SKILL.md`, `manual.md` and the repository README for the current unified downloader entry points.
>
> The original notes below preserve historical commands and machine paths for traceability only; they do not describe the current source location, package commands or release status.

# OpenClaw shared installation

## Requirements

- OpenClaw 2026.3 or newer
- Node.js 22.19 or newer
- xhs-dl V2 installed and `python scripts/check.py` returns `ready: true`

Do not store tokens, cookies, or account credentials in this skill.

## Install globally

From the cloned xhs-dl repository:

`openclaw skills install D:\AICode\工具开发\projects\xhs-dl\skills\universal-downloader --global`

Then verify:

`openclaw skills info universal-downloader --json`

`openclaw skills check --json`

Start a new OpenClaw session and ask: `用 universal-downloader 下载这个公开分享链接到 D:\Download\万能下载器`.

## Rollback

Remove only the installed managed skill through OpenClaw's skill management command or its `~/.openclaw/skills/universal-downloader` managed directory. Do not remove the application, engine, or downloaded media. Start a new session after rollback.
