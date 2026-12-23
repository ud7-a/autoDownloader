# Security Policy

## Supported versions

Security fixes target the **latest stable release**. Users of older releases should
upgrade before reporting an issue that has already been fixed. Check the
[releases page](https://github.com/ud7-a/autoDownloader/releases/latest) for the
current stable version; prereleases are intended for testing.

## Desktop storage

- The default data directory is `C:\Auto Episodes Downloader`. The installed
  application lives in its `App` subfolder.
- Settings, profiles, browser data, and download history use that data directory.
  Set `AED_APP_DIR` before launch to use a different directory. Downloaded media
  uses the folder selected in the app.
- The keys in `sites_config.json` (Discord webhook, cloud token, and the
  subtitle, translation and captcha keys) are encrypted by Windows for your account
  (DPAPI). Another Windows account or another PC can't read them: enter them
  again there. A program that runs as you still can. Versions up to 5.2.0 only
  disguised them (reversed Base64), so treat an old copy of that file as if it
  held the keys in plain text.
- `backups` in the data directory holds daily copies of `sites_config.json`, with
  the keys encrypted in the same way; older copies are encrypted at the next
  start. `logs` holds the last sessions' logs:
  look through them before sharing.
- Only the video is taken out of a downloaded archive, into the episode's own
  folder. Other files, links and paths that lead elsewhere are ignored, and an
  archive that would fill the disk is refused.
- The download browser runs with Chrome's sandbox. A show imported from a file
  can hold scripts for its website: the app asks first when they aren't its own.
- An update is installed only when its SHA-256 matches the one in the release.
  The installer isn't code-signed, so Windows can show a SmartScreen notice.
- The installer adds no Microsoft Defender exclusion. Versions up to 5.2.0
  excluded the whole data directory: **Settings > Help > Virus scanning** removes
  that. Only administrators and the account that installed the app can change
  the `App` folder.
- Cloud notification setup sends the configured webhook to the service and
  synchronizes followed-show information. Authenticated service calls use the
  subscriber token. This does not synchronize the local download-history database.
- With **Settings > Downloads > Check each new episode's picture** on (the
  default), two or three small still pictures from each new episode are sent to
  [trace.moe](https://trace.moe) to confirm it is the right one. No file name,
  profile or account detail goes with them.

## Cloud service

- Webhook values stored in PostgreSQL are encrypted with Fernet using
  `AED_NOTIFY_KEY`. Subscriber access tokens are stored as SHA-256 hashes and
  compared using `hmac.compare_digest`.
- Registration returns a token and a masked webhook. Plaintext webhooks are not
  returned by the API.
- `/v1/check` and `/v1/test_scrape` need the secret `AED_CHECK_TOKEN` and are closed
  without it. The checker opens supported anime sites only, never an address in
  a private network, also after a redirect.
- Remote download actions use HMAC-SHA256 signatures derived from
  `AED_NOTIFY_KEY`. Losing or replacing the key prevents existing webhook
  decryption and invalidates previously signed actions.
- Configure `DATABASE_URL` for persistent PostgreSQL storage. A local SQLite
  file or container volume is not the service database.
- `/v1/health` reports API availability; it does not verify the database,
  encryption key, source availability, or successful notification delivery.

See the [deployment guide](docs/DEPLOYMENT.md) and
[service README](service/README.md) for configuration.

## Reporting a vulnerability

Report vulnerabilities through the repository's private security advisory flow,
when available, or contact the maintainer privately. Do not include credentials
or exploit details in a public issue. Include the affected version, reproduction
steps, and the impact.
