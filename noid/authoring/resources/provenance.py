"""Provenance of resources: who or what produced a resource's current content.

Three producers write resources:

* a user uploading a file (``origin='upload'``, set by the upload view);
* an embedded HTML app writing a CSV through NoidBridge
  (``origin='scene_app'``, :func:`record_app_write`);
* a scene run writing into its ``data/`` directory or the shared directory
  (``origin='scene_run'``, :func:`register_run_outputs`, called after every
  run by both execution routes).

The ``provenance`` JSON snapshot keeps the facts that must survive the
deletion of the producing scene or run:

    kind            same value as origin
    recorded_at     ISO time the snapshot was taken
    user_id, user   who triggered the production (id, name or email)
    scene_id, scene_title, scene_owner
    spec_sha256     hash of the scene spec that ran (scene_run, scene_app)
    run_id, run_kind, run_started_at, run_finished_at, run_status
                    (scene_run; run_kind is 'managed' or 'scratch')
    app_address     the html_app resource that wrote the file (scene_app)
    original_filename (upload)
    history         earlier snapshots, newest first, at most HISTORY_LIMIT,
                    kept when a later production overwrites the file

This module holds no HTTP logic; it imports Django models only.
"""
from __future__ import annotations

import hashlib
import json
import mimetypes
import re
from datetime import datetime, timedelta
from pathlib import Path

from django.conf import settings
from django.db import IntegrityError, transaction
from django.utils import timezone

from .models import Resource

HISTORY_LIMIT = 10

# A file counts as written by a run when its mtime is no earlier than the
# run's start minus this tolerance (clock granularity, shared volumes).
_MTIME_TOLERANCE = timedelta(seconds=2)

_SLUG_UNSAFE = re.compile(r'[^a-z0-9/\-]')
_MULTI_DASH = re.compile(r'-{2,}')


# ── small helpers ─────────────────────────────────────────────────────────────

def normalize_slug_part(name: str) -> str:
    """Normalize one slug segment. A leading dot is kept: it marks the
    resource hidden (see resources.models). '.' and '..' become empty."""
    hidden = name.startswith('.')
    s = name.lstrip('.').lower().replace('_', '-').replace(' ', '-')
    s = _SLUG_UNSAFE.sub('', s).replace('/', '')
    s = _MULTI_DASH.sub('-', s).strip('-')
    return '.' + s if hidden and s else s


def normalize_slug(path: str) -> str:
    """Normalize a slug path segment by segment, dropping empty segments."""
    return '/'.join(p for p in (normalize_slug_part(x) for x in path.split('/')) if p)


def file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, 'rb') as fh:
        for chunk in iter(lambda: fh.read(65536), b''):
            h.update(chunk)
    return h.hexdigest()


def detect_type(mime: str, ext: str) -> str:
    ext = ext.lower()
    if ext == '.pdf' or mime == 'application/pdf':
        return Resource.TYPE_PDF
    if mime.startswith('image/'):
        return Resource.TYPE_IMAGE
    if ext in ('.csv', '.tsv') or mime in ('text/csv', 'application/vnd.ms-excel'):
        return Resource.TYPE_CSV
    if ext == '.py' or mime in ('text/x-python', 'application/x-python'):
        return Resource.TYPE_PYTHON
    if ext in ('.html', '.htm') or mime == 'text/html':
        return Resource.TYPE_HTML_APP
    if mime.startswith('text/') or ext in ('.txt', '.md', '.rst'):
        return Resource.TYPE_TEXT
    return Resource.TYPE_OTHER


def _user_fields(user) -> dict:
    if user is None or not getattr(user, 'is_authenticated', False):
        return {'user_id': None, 'user': ''}
    return {'user_id': user.pk, 'user': user.get_full_name() or user.email or user.username}


def _iso(dt) -> str | None:
    return dt.isoformat() if dt else None


def _spec_sha256(spec) -> str:
    raw = json.dumps(spec or {}, sort_keys=True, ensure_ascii=False).encode('utf-8')
    return hashlib.sha256(raw).hexdigest()


def _scene_fields(scene, spec=None) -> dict:
    if scene is None:
        return {'scene_id': None, 'scene_title': '', 'scene_owner': ''}
    owner = scene.owner
    return {
        'scene_id': str(scene.pk),
        'scene_title': scene.title,
        'scene_owner': (owner.get_full_name() or owner.email) if owner else '',
        'spec_sha256': _spec_sha256(spec if spec is not None else scene.spec),
    }


def _run_fields(run) -> dict:
    if run is None:
        return {}
    return {
        'run_id': str(run.pk),
        'run_kind': 'managed' if run.scene_id else 'scratch',
        'run_started_at': _iso(run.started_at),
        'run_finished_at': _iso(run.finished_at),
        'run_status': run.status,
    }


def snapshot(kind: str, *, user=None, scene=None, run=None, spec=None, **extra) -> dict:
    """Build a provenance snapshot (without history)."""
    snap = {'kind': kind, 'recorded_at': timezone.now().isoformat()}
    snap.update(_user_fields(user))
    if kind in (Resource.ORIGIN_SCENE_RUN, Resource.ORIGIN_SCENE_APP):
        snap.update(_scene_fields(scene, spec))
    snap.update(_run_fields(run))
    snap.update({k: v for k, v in extra.items() if v not in (None, '')})
    return snap


def _with_history(previous: dict, new: dict) -> dict:
    """Return `new` carrying `previous` (and its history) as history."""
    if not previous or not previous.get('kind'):
        return new
    history = list(previous.get('history') or [])
    prev = {k: v for k, v in previous.items() if k != 'history'}
    new['history'] = ([prev] + history)[:HISTORY_LIMIT]
    return new


def apply_production(resource: Resource, kind: str, *, user=None, scene=None,
                     run=None, spec=None, **extra) -> None:
    """Set origin, source links and snapshot on `resource` (not saved).

    The snapshot replaces the current one; the current one moves to history.
    """
    new = snapshot(kind, user=user, scene=scene, run=run, spec=spec, **extra)
    resource.provenance = _with_history(resource.provenance or {}, new)
    resource.origin = kind
    resource.source_scene = scene if kind in (
        Resource.ORIGIN_SCENE_RUN, Resource.ORIGIN_SCENE_APP) else None
    resource.source_run = run


# ── producers ─────────────────────────────────────────────────────────────────

def record_upload(resource: Resource, user, original_filename: str) -> None:
    apply_production(resource, Resource.ORIGIN_UPLOAD, user=user,
                     original_filename=original_filename)


def record_app_write(resource: Resource, user, scene=None, app_address: str = '') -> None:
    apply_production(resource, Resource.ORIGIN_SCENE_APP, user=user, scene=scene,
                     app_address=app_address)


def register_run_outputs(scene, user, run=None, started_at: datetime | None = None,
                         spec=None) -> int:
    """Register or update the resources a scene run wrote; return how many.

    Scans the scene's ``data/`` directory (when `scene` is saved) and the
    shared directory. A file whose mtime is not earlier than the run's start
    is attributed to the run (``origin='scene_run'``): a new file becomes a
    new Resource, an already-registered file whose content changed gets its
    size, checksum and provenance updated. Files older than the run that
    are not registered yet are registered as ``origin='discovered'`` with no
    producer: they were put there by something else (a ZIP import, a manual
    copy). Without `started_at` (and `run`), nothing can be attributed.

    `spec` is the spec that actually ran (scratch runs may run unsaved
    edits); it defaults to the saved scene's spec.

    New run outputs are filed next to their scene: in the folder where the
    run's user keeps the scene, if any (see folders.services).

    Attribution is by time, so two runs overlapping in time that write the
    shared directory can both claim a file; the later scan wins.
    """
    if started_at is None and run is not None:
        started_at = run.started_at
    threshold = started_at - _MTIME_TOLERANCE if started_at else None

    dirs: list[tuple[Path, str, object]] = []
    if scene is not None and scene.package_dir:
        data_dir = Path(scene.package_dir) / 'data'
        if data_dir.exists():
            dirs.append((data_dir, Resource.SCOPE_SCENE, scene))
    shared_root = Path(settings.SHARED_RESOURCES_DIR)
    if shared_root.exists():
        dirs.append((shared_root, Resource.SCOPE_SHARED, None))
    if not dirs:
        return 0

    # Resolve so a stray relative storage_path (e.g. legacy data) can't defeat
    # the dedup check and register the same on-disk file twice.
    known: dict[str, int | str] = {}
    for pk, p in Resource.objects.values_list('pk', 'storage_path'):
        known[str(Path(p).resolve())] = pk

    owner = user if (user is not None and getattr(user, 'is_authenticated', False)) else None
    touched = 0
    produced_new: list[Resource] = []

    for root_dir, scope, scope_scene in dirs:
        for file_path in root_dir.rglob('*'):
            if not file_path.is_file():
                continue
            abs_path = str(file_path.resolve())
            stat = file_path.stat()
            mtime = datetime.fromtimestamp(stat.st_mtime, tz=timezone.get_current_timezone())
            produced = threshold is not None and mtime >= threshold

            if abs_path in known:
                if produced and _update_known(known[abs_path], file_path, stat.st_size,
                                              owner, scene, run, spec):
                    touched += 1
                continue

            resource = _create_found(file_path, abs_path, root_dir, scope, scope_scene,
                                     stat.st_size, owner, scene if produced else None,
                                     run if produced else None, produced, spec)
            if resource is not None:
                known[abs_path] = resource.pk
                touched += 1
                if produced:
                    produced_new.append(resource)

    if produced_new and scene is not None and owner is not None:
        from folders.services import file_next_to_scene
        file_next_to_scene(owner, scene, produced_new)

    return touched


def _update_known(pk, file_path: Path, size: int, user, scene, run, spec) -> bool:
    try:
        resource = Resource.objects.get(pk=pk)
    except Resource.DoesNotExist:
        return False
    sha = file_sha256(file_path)
    if sha == resource.sha256 and size == resource.size_bytes:
        return False  # touched but unchanged
    resource.sha256 = sha
    resource.size_bytes = size
    apply_production(resource, Resource.ORIGIN_SCENE_RUN, user=user, scene=scene,
                     run=run, spec=spec)
    resource.save()
    return True


def _create_found(file_path: Path, abs_path: str, root_dir: Path, scope: str,
                  scope_scene, size: int, user, source_scene, run, produced: bool,
                  spec) -> Resource | None:
    ext = file_path.suffix.lower()
    rel_parts = list(file_path.relative_to(root_dir).parts[:-1])
    slug = normalize_slug('/'.join(rel_parts + [file_path.stem]))
    if not slug:
        slug = normalize_slug_part(file_path.stem) or 'file'
    mime = mimetypes.guess_type(abs_path)[0] or ''
    sha = file_sha256(file_path)

    for suffix in range(200):
        candidate = slug if suffix == 0 else f'{slug}-{suffix}'
        resource = Resource(
            slug=candidate,
            extension=ext,
            scope=scope,
            scene=scope_scene,
            display_name=file_path.name,
            resource_type=detect_type(mime, ext),
            mime_type=mime,
            storage_path=abs_path,
            size_bytes=size,
            sha256=sha,
            created_by=user,
        )
        if produced:
            apply_production(resource, Resource.ORIGIN_SCENE_RUN, user=user,
                             scene=source_scene, run=run, spec=spec)
        else:
            resource.origin = Resource.ORIGIN_DISCOVERED
            resource.provenance = snapshot(Resource.ORIGIN_DISCOVERED)
        try:
            with transaction.atomic():
                resource.save()
            return resource
        except IntegrityError:
            continue  # slug taken: try the next suffix
    return None
