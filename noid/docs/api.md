# API Reference

---

## Authoring (shared Django server, mounted at `/noid/`)

noid's authoring apps run inside the platform's shared Django server (see
[the platform architecture](../../docs/architecture.md)), so every path
below is under `/noid/api/`. Sign-in endpoints are shared by all
subprojects and live at `/auth/`. `/api/…` (without `/noid`) is a temporary
alias kept for one release.

### Scene lifecycle

| Method | Path | Body | Response |
|--------|------|------|----------|
| `POST` | `/noid/api/scenes/` | JSON spec, optional `folder` (one of your folders) | `{id, title, owner, owner_name, created_at, …}`; with `folder`, the new scene is filed there |
| `POST` | `/noid/api/scenes/import/` | ZIP (multipart) | `{id, …}` |
| `GET` | `/noid/api/scenes/` | query: `archived=true\|false\|all?` | list of scene summaries (archived and current unless `archived` is given; also on `scenes/mine/` and `scenes/public/`) |
| `GET` | `/noid/api/scenes/{id}/` | — | scene record |
| `PUT` | `/noid/api/scenes/{id}/` | JSON spec | updated record |
| `POST` | `/noid/api/scenes/{id}/rename/` | `{title}` | updated record; sets the title in the record and in the spec (`scene.json`). Owner or manager only (403); empty title → 400 |
| `GET` | `/noid/api/scenes/{id}/export/` | — | ZIP download (`Content-Disposition: attachment`) |
| `DELETE` | `/noid/api/scenes/{id}/` | — | 204 — removes DB record and all package files |

### Execution (proxy to Processing Machine)

Authoring forwards these requests to Processing and passes the response back.
`SceneRun` records are written to the DB for both endpoints.

| Method | Path | Body | Description |
|--------|------|------|-------------|
| `POST` | `/noid/api/scenes/{id}/run/` | — | Run scene; block until done; return `{stdout, stderr, returncode, run_id}` |
| `POST` | `/noid/api/scenes/{id}/run/stream/` | — | Stream output lines (chunked transfer); creates and updates a `SceneRun` record |

Both endpoints resolve the timeout from the scene's `timeout` field (see
[Scene JSON — timeout field](#scene-json--timeout-field)).

### Run history

| Method | Path | Body | Description |
|--------|------|------|-------------|
| `GET` | `/noid/api/scenes/{id}/runs/` | — | 50 most recent runs for a specific scene |
| `GET` | `/noid/api/scenes/runs/` | — | All non-dismissed runs across all scenes (monitoring panel) |

### Run lifecycle — cancel and dismiss

Once a run is created it moves through the following states:

```
pending → running → done
                 → failed
                 → interrupted   (via cancel)
```

Finished, failed, and interrupted runs persist until the user dismisses them.

| Method | Path | Description |
|--------|------|-------------|
| `POST` | `/noid/api/scenes/runs/{run_id}/cancel/` | Interrupt a `running` scene — signals Processing to kill the subprocess, sets status to `interrupted` |
| `POST` | `/noid/api/scenes/runs/{run_id}/dismiss/` | Mark a finished/failed/interrupted run as dismissed so it no longer appears in the monitoring panel |

`run_id` is the UUID from the `SceneRun.run_id` field (not `SceneRun.id`).

#### SceneRun object

```json
{
  "id":           "uuid",
  "run_id":       "uuid",
  "scene":        "uuid",
  "scene_title":  "My Scene",
  "status":       "running | done | failed | interrupted",
  "output":       "…last 200 KB of output…",
  "returncode":   0,
  "started_at":   "2025-06-29T10:23:45Z",
  "finished_at":  "2025-06-29T10:24:12Z",
  "dismissed_at": null,
  "created_at":   "2025-06-29T10:23:44Z"
}
```

### Resources

Files attached to a scene (`scope=scene`) or shared across scenes (`scope=shared`),
addressed as `{scope}:{slug}{ext}`. Backed by `resources/models.py::Resource`;
`scope=scene` files live under `SCENE_PACKAGES_DIR/{scene_id}/data/`, `scope=shared`
under `SHARED_RESOURCES_DIR/`.

| Method | Path | Body | Description |
|--------|------|------|-------------|
| `GET` | `/noid/api/resources/` | query: `scope?`, `scene_id?`, `type?`, `tag?`, `search?`, `origin?`, `source_scene?`, `archived=true\|false\|all?`, `hidden=true\|false\|all?` | List resources (every user sees every resource) |
| `POST` | `/noid/api/resources/` | multipart (`file`, `scope`, `scene_id?`, `slug?`, `folder?`, ...) | Upload a file; 409 if the address already exists. `folder` files it in one of your folders |
| `GET` | `/noid/api/resources/{id}/download/` | — | Download the raw file |
| `GET` | `/noid/api/resources/read/` | query: `address`, `scene_id?` | Return UTF-8 text content: `{content, address, resource_type}` |
| `POST` | `/noid/api/resources/write_csv/` | JSON: `{scope, name, columns, rows, scene_id?, display_name?, app_address?}` | Write/overwrite a CSV from structured data — see below |
| `POST` | `/noid/api/resources/{id}/rename/` | JSON: `{display_name?, slug?, force?}` | Rename: the display name and/or the address — see below |
| `DELETE` | `/noid/api/resources/{id}/` | — | Delete the resource (DB record + file) |
| `GET` | `/noid/api/resources/tags/` | — | Sorted list of all tags in use |

The address (`slug`, `extension`) is read-only on `PATCH`/`PUT`: it changes
only through `rename/`, which also moves the file.

#### `rename` — display name and address

Owners rename their own resources, managers anyone's (403 otherwise).
`display_name` is a free label. `slug` changes the address: it is normalized
like an upload's slug (a leading dot hides the resource), the scope and the
extension stay, and the file moves to the new path on disk (emptied old
folders are pruned). The old slug is appended to `slug_aliases`, so
`resources/read/` still finds the resource by its former address when no
file exists there.

A run resolves addresses on disk, so a scene that still names the old
address no longer finds the file. When the slug changes, scenes whose spec
contains the old address (for a scene-scoped resource, only its own scene)
are reported first: `409 {error, used_by: [{id, title}]}`, and nothing
moves. Send the same request with `force: true` to rename anyway; scenes
are never rewritten. Other errors: 409 when another resource or an
unregistered file already holds the new address, 400 for an empty name.

#### `write_csv` — structured CSV write

Used by the [embedded web-app view field](scene-package.md#view--platform-only)
to hand back results as data rather than a file. The server always serializes
with a real CSV writer and always appends `.csv` itself — the caller supplies
`name` (no extension, no path) and `columns`/`rows`, never raw bytes:

```json
// request
{
  "scope": "scene",           // "scene" | "shared"
  "name": "results",          // \.?[A-Za-z0-9_-]+ only — one optional leading dot (hidden), no slashes (this becomes the Resource slug)
  "columns": ["age", "risk"],
  "rows": [["45", "12.3"], ["61", "28.9"]],
  "scene_id": "…",            // required when scope="scene"; with scope="shared" it is recorded as provenance
  "display_name": "Patient risk results",  // optional, free text — defaults to `name`
  "app_address": "scene:apps/risk.html"   // optional: the html_app that wrote it (provenance); the editor sets it, not the app
}
```

`name` and `display_name` map onto the same `slug` / `display_name` distinction
every other `Resource` uses (see `resources/models.py`): `name` is constrained
to a safe, addressable slug (`{scope}:{name}.csv`), while `display_name` is
whatever human-readable label the app wants to show in the Resources UI — free
text, not validated beyond being cast to a string.

```json
// response 200
{ "id": "…", "address": "scene:results.csv", "resource_type": "csv", … }
```

Validation (400 on any failure — rejected, never silently sanitized): `name`
against `^\.?[A-Za-z0-9_-]{1,200}$` (a leading `.` writes a hidden resource); up to 200 columns, 50,000 rows, 20,000 chars/cell,
10 MB serialized; every row must match the column count exactly. Cells starting
with `=`, `+`, `-`, or `@` are prefixed with `'` (CSV/formula-injection guard).
Unlike the upload endpoint, this action **upserts** — a second call with the same
`(scope, name)` overwrites, since it's meant to be called once per app run.

#### Hidden resources

As in Linux, a resource is **hidden** when a segment of its slug starts with
a dot: `shared:.notes.txt`, `scene:.cache/run.csv` (everything under a
dot-folder is hidden too). Hidden is derived from the address, never stored,
so a resource is hidden from its conception: an upload named `.notes.txt`, a
run that writes `data/.cache/…`, or an app calling `writeCsv('.answers', …)`.
The display name plays no part: rename the slug to change it. Resources
carry a read-only `hidden` flag.

Hidden resources behave like any other: their address resolves, scenes use
them, and they can be filed, archived, downloaded and deleted. Lists leave
them out only when asked to (`hidden=false`); the editor asks by default and
offers **Show hidden** in the Resources modal and the management tool.
`hidden=true` lists hidden resources only.

Slugs keep one leading dot per segment and drop `.` and `..` segments; other
dots are removed as before. A file name's extension is its last `.xxx`
unless that dot starts the name: `.env` is a hidden resource with no
extension, `.notes.txt` a hidden `.txt`. Resources registered before this
rule lost their leading dot when slugged, so they stay visible.

#### Provenance

Every resource records how its current content came to exist
(`resources/provenance.py`). The serializer adds these read-only fields:

| Field | Meaning |
|-------|---------|
| `origin` | `upload` · `scene_run` (written by a scene run) · `scene_app` (written by an embedded app through `write_csv`) · `discovered` (found on disk after a run, but older than the run) · `unknown` (registered before provenance existed) |
| `source_scene`, `source_scene_title` | The producing scene; the title comes from the snapshot once the scene is deleted |
| `source_run` | The producing `SceneRun` (null once deleted, and for non-streaming Play runs, which keep no run record) |
| `provenance` | Snapshot that survives deletions: `kind`, `recorded_at`, `user_id`, `user`, `scene_id`, `scene_title`, `scene_owner`, `spec_sha256` (hash of the spec that ran, which for Play may include unsaved edits), `run_id`, `run_kind` (`managed` / `scratch`), `run_started_at`, `run_finished_at`, `run_status`, `app_address`, `original_filename`, and `history`: up to 10 earlier snapshots, newest first |
| `created_by`, `created_by_name` | The user who registered the resource |

After every run (Processing-Machine runs and Play runs) the server scans the
scene's `data/` directory and the shared directory. A file whose mtime is not
earlier than the run's start (2 s tolerance) is attributed to that run: a new
file becomes a resource with `origin=scene_run`; an already-registered file
whose bytes changed gets new size, checksum and provenance, and its previous
snapshot moves to `history`. Older unregistered files become `discovered`.
Attribution is by time, so two overlapping runs writing the shared directory
can both claim a file (the later scan wins). New run outputs are filed in the
folder where the running user keeps the scene, if any.

### Virtual folders

Folders organize scenes and resources without touching the disk: filing never
changes a resource's address. Each folder belongs to a **tree**. Every user
has their own tree (`space=mine`). Managers also share one **managed** tree
(`space=managed`) for the management tool. A scene or resource is in at most
one folder per tree, so an author's filing and the managers' filing of the
same item are independent. Deleting a folder deletes its subfolders. The
scenes and resources inside are **not** deleted: they become unfiled.
Backed by `folders/models.py` (`Folder`, `FolderEntry`), with all logic in
`folders/services.py`.

| Method | Path | Body / query | Description |
|--------|------|--------------|-------------|
| `GET` | `/noid/api/folders/` | `space=mine\|managed`, `archived?`, `kind?`, `hidden?` | Flat list of the tree's folders: `{id, name, parent, space, path: [names…], count}`. `count` = items directly in the folder that match `archived`, `kind` and `hidden` |
| `POST` | `/noid/api/folders/` | `{space, name, parent?}` | Create a folder; names are unique among siblings, max 120 chars, no `/` |
| `PATCH` | `/noid/api/folders/{id}/` | `{name?, parent?}` | Rename and/or move (`parent: null` = top level); cycles are rejected |
| `DELETE` | `/noid/api/folders/{id}/` | — | Delete with subfolders; items become unfiled |
| `POST` | `/noid/api/folders/place/` | `{space, folder: id\|null, scenes: [ids], resources: [ids]}` | File items in a folder (`null` unfiles them). Each item leaves its previous folder in that tree |
| `GET` | `/noid/api/folders/items/` | `space`, `folder=all\|unfiled\|{id}`, `author?`, `kind=scene\|resource?`, `search?`, `archived=true\|false\|all?`, `hidden=true\|false\|all?` | `{scenes, resources, truncated}`. Each item carries `kind`, `owner`, `owner_name`, `folder`, `folder_path`, `archived_at`. At most 500 of each kind |
| `POST` | `/noid/api/folders/archive/` | `{archived: true\|false, scenes: [ids], resources: [ids]}` | Archive or restore items: `{changed, archived}`. Owners archive their own items, managers anyone's (else 403) |

What a tree lists (`folder=all`): in `mine`, your scenes, the resources you
created or that belong to your scenes, and anything else you filed; in
`managed`, every scene and resource of every author.

Who may file what: in your own tree, your scenes, any public scene, and any
resource. In the managed tree, a manager may file anything. A folder of one tree
cannot receive items in another (400). Using `space=managed` without the
manager role returns 403. Someone else's folder returns 404.

#### Archive

Scenes and resources are **current** when created and can be **archived**
(`archived_at`, a timestamp; `null` = current). Archiving is organizational
only: it hides an item from the lists filtered with `archived=false`, which
is what the editor shows by default (Current · Archived · Both). An archived
item keeps its folders in every tree and its address, and opens, saves, runs
and plays exactly like a current one; a run that overwrites an archived
resource leaves it archived. The state belongs to the item, so its author,
the managers and anyone who filed it see the same state. Archiving does not
change `updated_at`, and archiving an already archived item keeps the first
date. Public scenes stay in the public gallery when archived. Owners archive
their own items (a resource belongs to its creator, else to the owner of its
scene); managers archive anyone's. `archived_at` is read-only on the scene
and resource endpoints: change it through `folders/archive/`.

In the editor's folder lists, each folder shows how many matching items it
and its subfolders hold. The Archived view hides folders without archived
items (except the selected one).

### Management tool (managers only)

The role comes from `accounts.Profile.role` (shared server). The tool is the
**Manage** button of the editor (shown to managers), built on the managed
tree above plus:

| Method | Path | Description |
|--------|------|-------------|
| `GET` | `/noid/api/manage/authors/` | Users with scenes or resources: `{id, name, email, role, scene_count, resource_count}` |

Managers can already read and update any scene through `/noid/api/scenes/{id}/`.
The tool opens a scene either as itself, so Save updates the author's scene
and the top bar shows the owner's name, or as an unsaved copy.

### Editor (scratch runner — backward-compatible)

Accepts raw scene JSON directly; no DB record is created. Used by the editor's
"Quick Run" panel. URL patterns must not change (existing frontend depends on them).
`catalog/` is public; `play/` and `play/stream/` run code on the server and
require the sign-in token (`Authorization: Token <key>`), like every other
authoring endpoint.

| Method | Path | Description |
|--------|------|-------------|
| `GET` | `/noid/api/catalog/` | Component catalog and load errors |
| `POST` | `/noid/api/play/` | Run raw scene JSON; return result when done |
| `POST` | `/noid/api/play/stream/` | Stream raw scene JSON output |

---

## Processing Machine (FastAPI — port 8001)

All requests must carry `Authorization: Bearer <PROCESSING_API_KEY>`.
Swagger UI available at `/docs` (disable in production via `DOCS_ENABLED=false`).

### Scene deployment

Deploy loads the scene package into `SceneRegistry` so subsequent `/run` calls
skip the unpack and module-loading overhead.

| Method | Path | Body | Description |
|--------|------|------|-------------|
| `POST` | `/deploy/{id}` | ZIP (multipart) | Unpack to temp dir; load into SceneRegistry; warm worker process |
| `DELETE` | `/deploy/{id}` | — | Evict from SceneRegistry; stop warm worker; remove files |

### Execution

| Method | Path | Query params | Description |
|--------|------|-------------|-------------|
| `POST` | `/run/once` | `timeout`, `run_id` | Unpack ZIP, run, delete — no registry entry |
| `POST` | `/run/once/stream` | `timeout`, `verbose`, `run_id` | Unpack ZIP, stream output, delete |
| `POST` | `/run/{id}` | `timeout` | Run deployed scene; return `{stdout, stderr, returncode}` |
| `POST` | `/run/{id}/stream` | `timeout`, `verbose` | Stream output from a deployed scene |

`run_id` (optional UUID string) enables cancel and status lookup for ephemeral runs.

### Run cancel and status (ephemeral runs)

| Method | Path | Description |
|--------|------|-------------|
| `DELETE` | `/run/once/{run_id}` | Kill the active subprocess for this `run_id`; returns `{cancelled: bool, run_id}` |
| `GET` | `/run/once/{run_id}/active` | Check whether an ephemeral run is still executing; returns `{active: bool, run_id}` |

### Monitoring

| Method | Path | Description |
|--------|------|-------------|
| `GET` | `/health` | Server status: loaded scenes, active workers |

---

## Scene JSON — timeout field

The `timeout` field in `scene.json` controls how long the runner waits before
killing the scene process. It is read by both the Authoring scratch runner
(`/noid/api/play/stream/`) and the managed runner (`/noid/api/scenes/{id}/run/stream/`).

| Value | Seconds | Notes |
|-------|---------|-------|
| `"short"` | 60 | Quick validation runs |
| `"medium"` | 600 | Default for new scenes |
| `"long"` | 3600 | Long-running pipelines |
| `null` or `"none"` | — | No limit; process runs until `player/done` |
| integer | exact | Custom value in seconds (set via the H:MM:SS picker in the editor) |

```json
{
  "title": "My Pipeline",
  "timeout": "medium",
  "imports": ["noid:data.text_source"],
  "components": [...]
}
```

```json
{ "timeout": 7265 }   // 2 h 0 m 5 s
{ "timeout": null  }  // no limit
```
