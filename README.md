# DESYNC 3D Archival

A single-user, local-first archive and asset manager for a MyMiniFactory (MMF) 3D-printing library. It discovers the models you own, catalogs them in SQLite, archives the files to a NAS vault, and builds slicer-ready folders for printing.

## Production and development

Every copy of the app runs in one of two modes, set by `APP_ENV`.

| Mode | Use it for | Settings file | Start it with |
|---|---|---|---|
| `production` | Your one live install, with the real data, NAS and MMF sign-in | `~/.config/desync-archival/production.env` | `scripts/server.sh start` |
| `development` | Every other copy, including a test install on the same machine | `.env` in that copy's folder | `uv run python -m desync_archival.api.server` |

A copy set to `production` ignores its own `.env` and reads the live settings file, so it points at your real data. If the live server is running, the instance lock refuses it. Development refuses every production path, so a second copy can't touch your live data or the NAS.

## Prerequisites

| Tool | Needed for | Install on macOS |
|---|---|---|
| [uv](https://docs.astral.sh/uv/) | Python 3.12 and dependencies | `brew install uv` |
| Node.js and npm | The library scraper | `brew install node` |
| git | Source control | `xcode-select --install` |
| Google Chrome | The scraper's visible browser | Install from google.com/chrome |
| unrar (optional) | RAR archives | `brew install --cask rar` |
| 7-Zip (optional) | 7z archives | `brew install sevenzip` |
| Blender (optional) | Mesh preview renders | `brew install --cask blender` |
| mkcert (optional) | TLS for LAN mode, from Step 7 | `brew install mkcert` |

## Setup

Run these from the project root.

```bash
# 1. Python: installs Python 3.12 if needed, then creates .venv from uv.lock
uv sync

# 2. Node: installs the scraper's dependencies from package-lock.json
npm --prefix scraper ci

# 3. Optional: a Chromium fallback for when the scraper can't launch Chrome
(cd scraper && npx playwright install chromium)

# 4. Browser tests: installs Playwright and its Chromium build
npm --prefix tests/e2e ci
(cd tests/e2e && npx playwright install chromium)

# 5. External tools: symlinks local installs into tools/, and moves nothing
./scripts/link_tools.sh

# 6. Local configuration
cp .env.example .env

# 7. After editing .env as below: create the database. The app never does this itself
uv run python -m desync_archival.dbtool migrate
```

Then edit `.env`. Leave `APP_ENV=development`, as explained above. Set `DESYNC_DATA_DIR` to an absolute path outside this repository. Set `DESYNC_PROTECTED_PATHS` to your NAS, staging and stash folders. The app refuses to start in development without it.

To build a sanitized development copy from production:

```bash
./scripts/build_dev_data.py --protect /path/to/nas --protect /path/to/staging --protect /path/to/stash
```

## Running production

Production runs in the background from `~/DESYNC_Data`, using the settings in `~/.config/desync-archival/production.env`. Run these from this folder:

```bash
scripts/server.sh status    # is it running, and where
scripts/server.sh start     # start it, and wait until it is listening
scripts/server.sh stop      # stop it, and give workers time to finish cleanly
scripts/server.sh restart   # stop, then start
```

The server does not start by itself after a reboot, so run `start`. Stop the dev app first if it is on the same port. The script never stops another program on that port and never forces a stop. Startup output goes to `~/DESYNC_Data/logs/server.out`, and the app log is `~/DESYNC_Data/logs/vault.log`.

For any other production command, use `scripts/production.sh`, for example `scripts/production.sh python -m desync_archival.dbtool status`.

**After a deploy,** a normal reload in each browser picks up the new version, because pages and scripts are checked with the server on every load. Versions before 1.0.5 sent them without that rule, so the first reload after upgrading from one needs **Empty Cache and Hard Reload** once: in Chrome, open DevTools, then right-click the reload button. Otherwise the browser can keep an old script beside new ones, and the app shows only empty figures.

Before anything changes, the app asks in a window whose buttons say what they do, such as **Clear 2 jobs**. Escape or a click outside answers no. A question about deleting or resetting starts on **Cancel**, so Enter alone changes nothing. Results show in the bottom corner and fade. Errors stay until closed.

### Linked libraries

Linked libraries such as Loot Studios are read in place and never changed. In **Manage / Retrieve / Reconcile Assets > Linked Libraries**:

- **Preview New Folders** shows what would be added, and adds nothing. Run it after adding a folder to the library. The preview says when it ran, and each count, column heading and button explains itself when you rest the pointer on it or Tab to it.
- **Review** by clicking a release or model. It opens on **What to check**, which says what's wrong with each flagged card and what to do. Clicking one jumps to it, with its rows in blue and the row causing the concern in red. The tree shows which card owns each folder or file. Tick rows, then use **New Card** or **Move to Card**, and rename or skip cards. Your cards are saved separately, so a new preview keeps them, and only something new reopens the release.
- **Approve and Add Reviewed** adds releases you marked reviewed, plus unflagged models from the rest. Flagged models and unticked releases stay proposed for later, and added models leave the review screen.
- **Approve and Add All** adds everything still proposed. An unticked release is skipped for good.
- **Full Rescan** checks known models against storage. It never adds new folders.

Images and archive peeks then run in the background, with pause and resume. **Settings > Inactive** lists missing folders, unlinked models, unavailable models and failed renders. **Settings > Disk Usage** shows each library's disk figures below the vault's folders, with when they were last refreshed and whether by adding folders or a full rescan, and marks a library that's offline. Only a full rescan counts as the library's last scan.

After upgrading, fill the model levels from stored peeks once. It backs up first and can run again safely:

```bash
scripts/production.sh python -m desync_archival.dbtool build-models --confirm-production
```

When upgrading to 1.0.1, repair the model levels once. The first command only reports what would change, from a copy, and can run with the app up. The second needs the app stopped and backs up first:

```bash
scripts/production.sh python -m desync_archival.dbtool repair-models
scripts/production.sh python -m desync_archival.dbtool repair-models --apply --confirm-production
```

When upgrading to 1.0.5, migrate to schema 19 with the app stopped. It backs up first, and adds the table that remembers merged tag spellings, starting it from the merges and renames already in the audit log:

```bash
scripts/production.sh python -m desync_archival.dbtool migrate --confirm-production
```

**Archive Review**, beside **Linked Libraries**, works the same way for peeked archives. **View Library > Models** browses models, with search across models, model groups and artifacts.

### Downloading from MyMiniFactory

1. **Bring in your library.** Under **Manage / Retrieve / Reconcile Assets > MMF Sync**, run the library scraper, then the metadata ingest. New collections appear with MMF's cover.
2. **Queue.** Under **Download MMF > Pending & Queue Explorer**, tick collections and choose **Queue Selected**. **Active Transfers** shows each file.
3. **What happens next, on its own:** each file downloads to this Mac's staging folder and is checked against MMF's size. Archives are read there: their files listed, their images saved as previews, and models proposed from the file names, each with a matching picture. Then the files are copied to the NAS, read back, and cleared from staging.
4. **Browse.** The new models are in **View Library > Models** at once, as proposals.
5. **Review, if you want.** **External Vault > Archive Review** lists collections nobody has checked. A rebuild never regroups a collection holding a reviewed model.

**When a file won't download cleanly,** the rest of the collection still finishes. A file that brings the same wrong size twice is kept, because MMF's listing is usually what's wrong, and a file that fails twice another way is left out. Both wait in **Vault Reconcile > Download Issues**, with links to the model and file on MMF: keep a kept file, choose **Download Again** for a file that never arrived, or download it yourself and upload it there. The upload replaces the stored copy, which goes to Pending Deletion. **History & Audit Log** shows such a job as Completed with issues, and clicking any error shows it in full. An expired sign-in, a Cloudflare check, a dropped connection or a full disk still stops the job, and **Retry** in History restarts it.

A model with several flagged files gets a summary card with **Keep All** for the ones already on the NAS, after one confirm that lists each file and its real size. When every size MMF lists for that model is another file's real size, the card says the list is out of order and the files are right. A kept file still moving to the NAS says **Keep as is** appears once it's stored.

**Download Again,** in Download Issues, queues files that were never downloaded: on one file, on a model's card, or for everything listed, after one confirm with the count and size. It fetches only a model's missing files, never the ones already stored. A queued file says **In the download queue**, and each issue clears when its file arrives. Queuing a model anywhere else still downloads all of its files. Before **Clear** or **Purge** removes jobs from the queue, its confirm says how many of them still have files in Download Issues. Those stay listed, ready for Download Again.

**When MMF refuses downloads,** the queue stops instead of filing every file as an issue:

- **HTTP 429**, MMF asking for a pause: the queue waits as long as MMF asks, or 15 minutes if it doesn't say, then carries on by itself. If MMF refuses again before a file arrives, or asks for more than an hour, downloads are held until you resume them.
- **A web page in place of the file, three times in a row:** this usually means your session cookies expired. Downloads are held, and the banner asks you to paste fresh cookies in **Settings**.

Either way no issue is filed, and the job goes back to the queue in its place. A banner on every screen says why and offers **Resume Downloads**, or **Resume Now** during a wait, which also says when downloads carry on. The browser tab's title and the **Manage / Retrieve / Reconcile Assets** tab show it too, and so does a pause you chose. Metadata ingest waits out a 429 across all of its requests.

A ZIP whose compression Python can't read, such as Deflate64, is kept with a note in the job's attempts, instead of failing as damaged.

**File names** are saved so Windows, Linux and macOS can all open them. Downloads, uploads in Download Issues, imports and stash exports follow one rule:
- `< > : " / \ | ? *` and control characters become `_`;
- leading spaces and trailing dots and spaces are dropped;
- a Windows device name such as `CON` or `COM1` gets a `_`;
- an accent is always stored in one spelling;
- a name stops at 200 bytes and keeps its extension.

Letters in any language, spaces, brackets and other punctuation stay. Two names that differ only in capitals or accent spelling count as the same, so the second is numbered. The catalog keeps the original name beside the saved one. Linked libraries keep their own names, and nothing already stored is renamed.

### Grouping with an LLM

**Manage / Retrieve / Reconcile Assets > LLM Grouping** lets an LLM such as Claude or ChatGPT do the grouping Archive Review asks of you. It sees file names and sizes only, never the files.

1. **Export.** Choose **Changed since the last answer** or **Everything**, tick archives, linked libraries or both, and choose **Download Export**. The count says how many units and batches go out. Units a person reviewed stay out unless you tick them. **Recent exports** lists each export's batches and where each stands, done, waiting to be confirmed, partly done or not answered, with the answer file that covered it, so a long run can be picked up where it stopped.
2. **Ask the LLM.** Give it the zip, or one batch file with `README.txt`, `prompt.md` and `answer-format.json`, and ask it to follow `prompt.md`. Save its reply.
3. **Check the answer.** Choose **Choose Answer File**, or paste the reply. The dry run shows each unit: what changes ("7 models become 3"), what waits for you, and what's refused and why. Each row shows its main reason, and the rest fold under **Why it waits**. Nothing has changed yet.
4. **Fix it with the LLM, if needed.** A refused unit comes with a fix request. Choose **Copy Fix Request**, paste it to the LLM in the same chat, and check its corrected answer the same way.
5. **Choose, then confirm.** Each unit's **Your choice** starts as the checks decided: units the LLM was sure of apply, and anything it was unsure of, any unit a person reviewed, and anything that looks wrong, such as unrelated files joined or pictured figures folded together, waits under **Waiting for you**. Change any unit to **Wait for me** to review it first, or to **Skip, keep today's** to leave it out; a skipped unit goes out again in the next export. **Review All Myself** holds every unit for review. A unit the checks sent to review can only wait or be skipped. **Review Now** on a row opens just that unit in the review editor, and the rest of the answer waits to be confirmed. Then choose **Confirm and Apply**, or **Confirm** when nothing applies straight away.
6. **Decide what waits.** **Open** shows it in the review editor with the LLM's cards, its reasons, and a picture choice on each card. **Accept** saves it as your review, edited or not. **Reject** keeps today's grouping.
7. **Undo**, under **Recent answers**, puts back every unit that answer changed, except any changed since, and says what changed, such as a renamed model, moved files or a picture you chose.

After every confirm and undo, a line says every file is still listed, with the catalog's counts of files, artifacts, archive members, downloaded files and collections. If any count fell, it says so in red: undo that answer and stop until it's understood.

An answer can't change a creator, collection, file or size, touch a unit it wasn't sent, or remove a file. Every file stays listed in Archive Inspection and in the model's files, and files it left out sit on a skipped **Unplaced files** card. New tags it suggests are only created once you tick them under **Recent answers**. A picture that needs the NAS, such as an image not yet extracted, a linked library's image, or a render, is fetched when the NAS is reachable.

After upgrading to 1.0.1, run **Preview New Folders** once on each linked library, so its releases go out with their images.

### Vault Audit

**Manage / Retrieve / Reconcile Assets > Vault Reconcile > Vault Audit** checks every collection's files on the NAS against the catalog. A finding that isn't a real problem can be set aside with **Dismiss**, and **Dismissed findings** lists them with **Restore**. A dismissed finding stays hidden until an audit reports it differently. The line above the results says when they were saved by another version of the app; run the audit again for current results.

### Checking stored files

To check that every file the catalog points to is where it says, run this from Terminal. It isn't in the web app:

```bash
scripts/production.sh python -m desync_archival.dbtool check-files
```

It changes nothing. It reads the catalog and lists each folder on the NAS once, so it can run while the app does. For every stored file it checks that the file is there, at its stored size, under exactly its stored name. A Mac opens `a.stl` when asked for `A.stl`, and matches both spellings of an accent, but Linux doesn't. So names are compared with each folder's listing, not with `exists()`. It also reports names in the vault that break the naming rule, files in a vault folder the catalog doesn't know, and catalog records that disagree with each other. A share or library that's offline is skipped, not reported missing. Anything found is looked at a second time before it's reported, in case the app moved a file while the check ran.

The summary prints in Terminal. The full report goes to the logs folder as `file-check-<date>-<time>.json` and `.csv`, and the last lines say where. `--skip-library` checks MMF downloads and imports only, and `--out FOLDER` writes the report elsewhere.

### Importing files

Import File, under Manage / Retrieve / Reconcile Assets > External Vault, takes any mix of archives, loose files and folders. Everything is copied to `ad-hoc/` at the vault root, a fixed location apart from the creator folders. A folder becomes one collection and a file its own, and repeats are skipped by hash. Archives are peeked and wait in Archive Review. The picker can only open folders listed in `DESYNC_ALLOWED_ROOTS`. Every folder and file name is saved under the naming rule described under Downloading from MyMiniFactory, and the catalog keeps each file's original name.

### Tags

Tags are made, renamed and deleted on **Stashes > Tags**. Everywhere else, you choose an existing one.

- **Adding a tag:** type in a tag box and existing tags appear under it, as you type. The exact tag comes first, then tags that start with what you typed, then the rest, each with how many items use it. Click one, or use the arrow keys and `Enter`, to add it. When nothing matches, **Add a new tag** opens the Tags page with **New tag** filled in. The same list helps with **New tag**, the **Rename** window and the **Filter by tag** box on **View Library > Collections**.
- **Likely Duplicates,** on the Tags page, groups tags that look like one tag spelled several ways: the same letters with different punctuation or `&`, a plural, or one letter off in a word of six letters or more. There were 681 groups on 2026-11-25. Plurals and same-letter spellings start ticked. One letter off can be another word, such as `battle` and `bottle`, so tick those yourself.
- **Merge** gives every model and collection with the ticked tags the one you keep, after asking, and the items can't be split back apart. The old spellings are remembered in the `tag_merges` table: when metadata ingestion, a library scan or LLM grouping brings one in again, the database writes the kept tag instead. A Rename onto any tag is remembered the same way. **Not duplicates** hides a group until a tag joins or leaves it, and the link above the groups lists them all again.
- **Click a tag** in a group to see the models and collections that have it, on **View Library > Models**. Your ticks are still there when you come back to the Tags page.
- **Check Again** looks for likely duplicates afresh, such as after an ingestion added tags, and says when it last looked. Opening Likely Duplicates, merging and setting a group aside each look again by themselves. Tags the check doesn't group, such as `dragonborn` beside `dragon`, can still be merged with **Rename** onto the tag to keep.
- **Merged spellings,** above the groups, lists each remembered spelling and the tag it becomes. **Make It a Tag Again** stops merging that spelling from then on. Items merged earlier keep the tag they were given.
- **After every metadata ingestion,** a last step sweeps for any merged spelling still on an item and swaps it, and the task's log says how many it swapped. The database's own swap normally leaves it nothing to do.

### Duplicates

Find Duplicates, under Vault Reconcile, compares whole files. Results stay on the card until each pair is acted on. Keep Both and Ignore are remembered, so that pair isn't raised again. Delete moves one file to `.Pending-Deletion` at the vault root, a hidden, fixed folder, and leaves a tombstone in the catalog. Linked library files are read-only and can't be deleted. Settings > Disk Usage lists that folder. Until a file is purged it can be restored to its old path with its catalog rows. A purge lists the files first, asks twice, and only covers files moved over 14 days ago.

Bases and supports are left out by whole word, so `presupported` files are checked, and the results say how many files were left out. **Include shared bases and supports** checks those too.

### PDFs

View Library > PDFs lists every PDF the catalog knows about, from MMF, linked libraries, imports and inside peeked archives. The list reads SQLite only, so it works with the NAS offline. **Update PDFs**, under Manage / Retrieve / Reconcile Assets > Vault Reconcile, records PDFs in linked libraries and makes first page previews with Ghostscript, kept locally. A PDF inside an archive can only be named once that archive is downloaded and peeked, so until then it shows as an archive not read yet.

## Backups

The app backs up monthly while it's running, and catches up if it was off. **Settings > Backups** shows what exists, runs a backup, checks one, and sets the folders. A full backup holds the database, `metadata/` and a local copy of your secrets, and the last 14 are kept. It also goes to the second folder if one is set, without the secrets, so a restore from there means reloading cookies. If that folder isn't available, the local backup still counts. Migrations take a quick database copy first.

```bash
scripts/production.sh python -m desync_archival.dbtool backup
uv run python -m desync_archival.dbtool restore BACKUP_FILE NEW_PATH
```

## Moving to another machine

Files on the NAS and in linked libraries stay where they are and aren't in the bundle. This copies the catalog, metadata and previews:

```bash
scripts/production.sh python -m desync_archival.dbtool export /Volumes/NAS/desync-bundle
```

Add `--with-secrets` to include your secrets, and keep that folder private. On the new machine, install the app, set `DESYNC_DATA_DIR` to an empty folder, then:

```bash
uv run python -m desync_archival.dbtool import /Volumes/NAS/desync-bundle --map /Volumes/STL=/mnt/nas
```

`--map OLD=NEW` rewrites stored paths, and can be repeated. `MANIFEST.json` in the bundle lists the paths in use. A failed import adds no catalog, so the same command can run again.

## Running

```bash
uv run python -m desync_archival.api.server   # web UI at http://localhost:8080
./check.sh                                    # tests, lint, types and dependency audits
uv run python -m desync_archival.dbtool status   # schema version
uv run python -m desync_archival.dbtool migrate  # back up, migrate a copy, check it, swap it in
uv run python -m desync_archival.dbtool backup   # write a verified backup to DESYNC_BACKUP_DIR
uv run python -m desync_archival.dbtool repair-models   # report catalog fixes on a copy; --apply makes them
uv run python -m desync_archival.dbtool check-files   # check every stored file against the catalog; changes nothing
uv run python -m desync_archival.dbtool restore BACKUP_FILE NEW_PATH   # restore to a new path
uv run python -m desync_archival.dbtool export-secrets   # copy secrets from the database to the secrets file
uv run python scripts/cutover.py --help   # staged migration rehearsal and rollback
uv run python scripts/baseline/record_contract.py --compare   # compare the API to the snapshots
```

The app never migrates a database by itself. If the schema is behind, it refuses to start and names the command to run. On production, `migrate` also needs `--confirm-production`. The original only changes if every check on the copy passes. Stop the app first: `dbtool` refuses while the app is listening on its port.

**Cancel** asks a task to stop, and it stays listed as running until its worker exits, so nothing else can start beside it. Both stop a scrape or archive unpacking within a second, and **Force Kill** ends a scrape's browser outright. A stuck Python worker can't be killed from outside, so if a task stays listed, restart the server.

Sign in from Settings with **Connect**, which opens MMF's login page, where you also choose how long the sign-in lasts. Only the Client ID has to be saved first. Metadata and download links use that sign-in through MMF's API. The library scrape and file downloads also need session cookies, because MMF's website sits behind a Cloudflare check. Those go in their own Settings fields, and it runs without a browser window by default. If Cloudflare asks for a check, turn that switch off and scrape in a visible window.

The app and the old app both use port 8080, so stop one before starting the other. `check.sh` runs the browser tests when `~/DESYNC_Data_dev` exists, and they use port 8099.

## LAN mode

By default the app listens on this machine only, with no login. LAN mode lets other devices on your network reach it over HTTPS with a password. The app refuses to start in LAN mode without the password and both certificate files.

**1. Set a password**, at least 8 characters:

```bash
scripts/production.sh python -m desync_archival.dbtool set-password
```

**2. Make a certificate** for this machine's name and address. Find them with `scutil --get LocalHostName` and `ipconfig getifaddr en0`:

```bash
brew install mkcert
mkcert -install
mkdir -p ~/.config/desync-archival/tls && cd ~/.config/desync-archival/tls
mkcert -cert-file vault.pem -key-file vault-key.pem MY-MAC.local 192.168.1.20 localhost 127.0.0.1
```

**3. Set these** in `~/.config/desync-archival/production.env`, using full paths:

```bash
DESYNC_HOST=0.0.0.0
DESYNC_ALLOWED_HOSTS=MY-MAC.local,192.168.1.20
DESYNC_TLS_CERT=/Users/you/.config/desync-archival/tls/vault.pem
DESYNC_TLS_KEY=/Users/you/.config/desync-archival/tls/vault-key.pem
DESYNC_REQUIRE_LOGIN=1
```

**4. Restart** with `scripts/server.sh restart`, and allow incoming connections if macOS asks.

**5. Open it** at `https://MY-MAC.local:8080` from any device on the network. `http://` no longer works in this mode, on this machine either.

**6. Trust the certificate on other devices.** They'll show a warning until they trust mkcert's root certificate, which is `rootCA.pem` in the folder shown by `mkcert -CAROOT`. Copy only that file, never `rootCA-key.pem`, and install it on the device. On an iPhone, also turn it on under Settings > General > About > Certificate Trust Settings.

If the address changes, reserve it in your router, or use the `.local` name. A new address needs a new certificate and an updated `DESYNC_ALLOWED_HOSTS`.

To turn LAN mode off, set `DESYNC_HOST=127.0.0.1`, clear the other four values and restart.

There is one password and no user accounts. It is stored as a salted scrypt hash in `~/.config/desync-archival/secrets.json`, mode 0600, outside the repository and data folder. Sessions last 30 days and live in memory, so restarting the app signs everyone out. Five wrong passwords from one address lock that address out for 15 minutes. Changing the password signs everyone out.

**MMF sign-in:** the redirect URI in Settings must exactly match one registered with MMF, and it has to work from the browser doing the sign-in, because MMF sends that browser there. `http://localhost:8080/api/auth/callback` only works on the server itself. From another computer, register and save something like `https://vault.local:8080/api/auth/callback`, or sign in on the server.

**Scraper on a headless server:** a scrape runs without a window by default, but a Cloudflare check needs a visible window, so a server with no display can't pass one. `cf_clearance` is tied to the IP address and browser that earned it, so a cookie copied from another computer may fail. If scraping fails there, scrape on a computer with a display or paste model IDs into the download queue.

## Configuration

Settings live in two places. Anything in the Settings tab is stored by the app. Server settings, which must be known before the app starts, live in `~/.config/desync-archival/production.env` for production and `.env` for development. Changes apply on restart. The file is shell syntax: `NAME=value` with no spaces around the equals sign, and quotes around a path containing spaces. Passwords and keys don't go in it.

| Setting | What it does | |
|---|---|---|
| `APP_ENV` | `production` in this file. A development copy's `.env` uses `development`, which refuses production paths | Required |
| `DESYNC_DATA_DIR` | Folder for the database, previews, metadata and logs. Keep it off the NAS | Required |
| `DESYNC_ALLOWED_ROOTS` | Colon-separated folders the file browsers and Import File can reach. Defaults to the data folder | Usually set |
| `DESYNC_PROTECTED_PATHS` | Colon-separated folders a development run must never touch | Development |
| `DESYNC_BACKUP_DIR` | Backup folder. Settings > Backups wins over this | Optional |
| `DESYNC_BACKUP_MIRROR_DIR` | Second backup copy. Settings > Backups wins over this | Optional |
| `DESYNC_HOST`, `DESYNC_PORT` | Address and port. Defaults are `127.0.0.1` and `8080` | Optional |
| `DESYNC_ALLOWED_HOSTS` | Comma-separated names devices may use to reach the app | LAN mode |
| `DESYNC_REQUIRE_LOGIN` | `1` requires the password. Always on in LAN mode | LAN mode |
| `DESYNC_TLS_CERT`, `DESYNC_TLS_KEY` | HTTPS certificate and key | LAN mode |
| `DESYNC_SECRETS_FILE` | Moves the secrets file | Rare |
| `DESYNC_BLENDER_BIN`, `DESYNC_UNRAR_BIN`, `DESYNC_7ZIP_BIN`, `DESYNC_GHOSTSCRIPT_BIN` | Tool locations, if not found automatically | Rare |
| `DESYNC_PRODUCTION_ENV` | Moves the settings file. Set it in your shell | Rare |

The Help page in the app has the same reference with examples. Settings > Directories lists every location in use on this machine, with its purpose and how to change it.

## Data

Code and data are kept apart, and no data belongs in this repository.

| Location | Purpose |
|---|---|
| `~/DESYNC_Data_dev` | Development copy, safe to reset |
| `~/DESYNC_Data` | Production |
| `../scrapepage_deprecated` | Deprecated. The old app's data, kept for reference. Its secrets are wiped, so reload them before running it |

Never point a development run at `../scrapepage_deprecated` or `~/DESYNC_Data`.

## Project layout

Directories are added as the migration reaches them.

```text
DESYNC_3D_Archival/
  src/desync_archival/
    api/        FastAPI routers
    services/   Domain logic
    db/         Query modules
    external/   Adapters for unrar, 7-Zip and Blender
  web/          index.html and static files
  scraper/      scrape.js and its Node dependencies
  migrations/   Numbered .sql schema files
  scripts/      Project scripts, including link_tools.sh
  tests/        Test suite, with browser tests in tests/e2e/
  tools/        Symlinks to local installations only
```

## Development

This repository has no remote yet, and all commits are local.

Run `./check.sh` before committing. It covers tests, lint, types and dependency audits.
