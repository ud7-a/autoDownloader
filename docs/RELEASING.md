# Releasing Auto Episodes Downloader

Use the [Release workflow](../.github/workflows/release.yml) to publish the
Windows installer and portable ZIP. Its checks cover the desktop app; service
changes require separate service tests.

## GitHub Actions release

1. Add user-facing changes under **Unreleased** in [CHANGELOG.md](../CHANGELOG.md)
   and commit them to `main`.
2. Open **Actions → Release → Run workflow** on GitHub.
3. Enter a new, unused `X.Y.Z` version. Optionally select **prerelease**.
4. Run the workflow and inspect its result.

The dispatched workflow checks out `main`, validates the version, runs lint
and desktop tests, bumps `APP_VERSION`, and stamps the changelog. It builds
and [tries the setup](#trying-the-setup) before pushing the version commit and tag,
then publishes the release artifacts.

## Manual tag release

Start from an up-to-date `main` with a clean working tree. Install development
dependencies as described in [CONTRIBUTING.md](../CONTRIBUTING.md).
These commands use PowerShell; replace the example with a new, unused version:

```powershell
$releaseVersion = "5.0.1"
.\.venv\Scripts\python.exe tools/bump_version.py $releaseVersion
.\.venv\Scripts\python.exe tools/release_notes.py --stamp $releaseVersion
.\.venv\Scripts\python.exe tools/lint.py
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
.\.venv\Scripts\python.exe tools/build_release.py --expect-version $releaseVersion
git add -- utils/config.py CHANGELOG.md
git commit -m "chore: release $releaseVersion"
git tag "v$releaseVersion"
git push origin main "v$releaseVersion"
```

The tag workflow builds the tagged commit. It does **not** bump the version or
stamp the changelog for you; prepare both before tagging. The build fails if
`APP_VERSION` and the requested version differ.

## Maintainer-local helper

Some maintainer checkouts include `publish.py`. It is ignored by Git and is
**not included in a clone**. The supported paths available to contributors are
the GitHub workflow and tracked release scripts above.

## Validation and artifacts

| Configuration | Trigger | Checks and outputs |
| --- | --- | --- |
| [CI](../.github/workflows/ci.yml) | Push/PR to `main`, or manual run | Lint, offscreen imports, desktop tests, app/installer build, setup try-out, installer artifact |
| [Release](../.github/workflows/release.yml) | Manual dispatch or `v*` tag | Lint, desktop tests, version validation, build, setup try-out, installer/portable ZIP publication |
| [Cloud checker](../.github/workflows/cloud-checker.yml) | Every 10 minutes or manual run | Calls the configured service; reports cycle statistics |
| [Dependabot](../.github/dependabot.yml) | Monthly | Desktop Python and GitHub Actions dependency update PRs |

Run the [service tests](../service/README.md#tests) separately when a change
affects the cloud service. They require service dependencies, a dedicated
PostgreSQL test database, `DATABASE_URL`, and `AED_NOTIFY_SCHEMA=aed_test`.

The local build script produces `dist/AutoDownloader/` and
`dist/AutoDownloader_Setup.exe`. The Release workflow additionally packages
`AutoDownloader_Portable.zip`.

### Defender scan

The build ends with a Microsoft Defender scan of the app folder and the
installer. A build that Defender flags fails, so it is never published. If it is a
false alarm, [send the file to Microsoft](https://www.microsoft.com/wdsi/filesubmission)
and build again once they have corrected it.

When Defender can't run on the build machine, the build goes on with a "was NOT
scanned by Defender" warning. Look for it in the workflow's summary, and scan the
files on a PC before you announce the release.

### Trying the setup

Both workflows then run `tools/try_setup.py`. On the runner it installs the latest
release and updates it with the new setup while the app is open, installs the new
version from nothing, and updates a portable copy. Each time, the files must be
exactly the build's, the settings must be kept, and the app must open. If not, the
workflow fails and nothing is published.

It also installs two builds broken on purpose: one that can't start at all, and one
that passes the self-test but crashes when it is opened. After both, the version that
was there must be back, unchanged and open, within 2 minutes.

It installs for real, so it refuses to run elsewhere. On your own PC, this updates
a copy of an older version's app folder in a temporary folder, and leaves the
installed app alone:

```powershell
py tools/try_setup.py --portable "C:\Auto Episodes Downloader\App"
```

## How an update is installed

The steps are in `installer.py`; the app's side is `core/updater.py`.

1. The app downloads the setup in the background and checks its SHA-256. The update
   button in the sidebar then opens a panel (`ui/update_panel.py`) that asks when to
   install it. A download that is cut off goes on where it stopped, also after a
   restart. The app runs the setup with `--silent` (and `--no-open` once the app was
   closed, `--dir` for a portable copy).
2. The setup copies the new version beside the old one and starts it there with
   `--self-test`, which builds the app's window on a throwaway data folder without
   showing it (`utils/start_check.py`). The app stays open until this is done: the
   setup says how far it is in the file named by `--status`, and the app calls it off
   by deleting that file.
3. The app closes, and a small window shows that it is updating. The old files are
   moved aside, the new ones moved in, and the app is opened. If it crashes, or
   doesn't say within 3 minutes that it opened, the old files are put back.
4. `install_log.txt` in the data folder has every step, and `install_result.json` has
   how it ended. The app reads that at its next start and says once that an update
   failed. A version that didn't work on this PC (`bad`) is then offered only when the
   user checks for updates, until a newer one is out.

A new version must therefore keep `--self-test` and `utils.start_check.opened()`
working: without them, its setup refuses to install it.

## Version and updater contract

- Keep `APP_VERSION` in `utils/config.py` aligned with the `vX.Y.Z` tag.
- Publish `AutoDownloader_Setup.exe` and `AutoDownloader_Portable.zip`.
  The updater looks for a Setup `.exe` asset; preserve the established name.
- The updater offers only a newer stable release, to the installed app and to
  portable copies.
  Source runs and alternate `AED_APP_DIR` runs do not install updates.
- Release notes come from the version's changelog section, with Unreleased notes
  or GitHub-generated notes as fallbacks when appropriate.
