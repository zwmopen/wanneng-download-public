# Safety policy

- Process only public links supplied or authorized by the user.
- Do not collect private, deleted, access-controlled, or unrelated account content.
- Do not request or extract account passwords, session cookies, system browser profiles, or API secrets. Collection may use the application’s isolated browser profile after the user manually completes login or verification.
- Store output locally. Do not upload downloaded creator content to GitHub or public storage.
- Treat creator-embedded logos and signatures as part of the original content.
- Rate-limit batches. The agent script defaults to `cautious`; read the configured engine and task state for the actual wait. Respect retry-after and stop repeated requests on login, verification or rate limits.
- Use only configured local engines. The generic adapter may use packaged yt-dlp and FFmpeg but must not import browser cookies. Online parsing sites disclose URLs and browsing interests to third parties and require explicit opt-in.
- Review engine changes and run relevant regression checks before delivery. Record source checks, builds, installation and real downloads separately. Metadata registration alone is not a verified download.
- Respect copyright, privacy, platform terms, and applicable law. Downloading does not transfer reuse rights.
