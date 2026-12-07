import csv
import io
import json
import mimetypes
import re
import shutil
from pathlib import Path

from django.core.exceptions import ValidationError as DjangoValidationError
from django.http import FileResponse, Http404
from rest_framework import status, viewsets
from rest_framework.decorators import action
from rest_framework.parsers import JSONParser, MultiPartParser
from rest_framework.response import Response

from .models import Resource, filter_hidden
from .provenance import (
    detect_type, file_sha256, normalize_slug, record_app_write, record_upload,
)
from .serializers import ResourceSerializer
from .services import (
    RenameConflict, RenameError, prune_empty_dirs, rename_resource, scenes_using,
    shared_root, storage_path,
)

# ── helpers ───────────────────────────────────────────────────────────────────

# The extension is the last `.xxx`, unless that dot starts the name: as in
# Linux, `.env` is a hidden file with no extension, `.notes.txt` a hidden .txt.
_EXT_RE = re.compile(r'(?<=[^/])\.[a-zA-Z0-9]+$')

# ── write_csv (NoidBridge) limits ───────────────────────────────────────────────
# `name` here is deliberately stricter than the general slug: no slashes, no
# directory indications, and only one dot, as the first character (a hidden
# resource) — the server always appends `.csv`, so an embedded HTML app can
# never control the file extension or write outside data/.
_CSV_NAME_RE        = re.compile(r'^\.?[A-Za-z0-9_-]{1,200}$')
_MAX_CSV_ROWS        = 50_000
_MAX_CSV_COLS        = 200
_MAX_CSV_CELL_CHARS  = 20_000
_MAX_CSV_BYTES       = 10 * 1024 * 1024


def _normalize_slug(name: str) -> str:
    """Turn a bare filename (no extension) into a safe slug (dot prefixes kept)."""
    return normalize_slug(name)


_detect_type = detect_type
_sha256 = file_sha256


_shared_root = shared_root
_storage_path = storage_path


# ── viewset ───────────────────────────────────────────────────────────────────

class ResourceViewSet(viewsets.ModelViewSet):
    queryset = Resource.objects.select_related('created_by', 'source_scene').all()
    serializer_class = ResourceSerializer
    parser_classes = [MultiPartParser, JSONParser]

    def get_queryset(self):
        qs = super().get_queryset()
        p = self.request.query_params

        scope = p.get('scope')
        scene_id = p.get('scene_id')
        rtype = p.get('type')
        tags = p.getlist('tag')
        search = p.get('search', '').strip()

        if scope:
            qs = qs.filter(scope=scope)
        if scene_id:
            qs = qs.filter(scene_id=scene_id)
        if rtype:
            qs = qs.filter(resource_type=rtype)
        for tag in tags:
            qs = qs.filter(tags__contains=[tag])
        if search:
            qs = qs.filter(slug__icontains=search) | qs.filter(display_name__icontains=search)
        origin = p.get('origin')
        if origin:
            qs = qs.filter(origin=origin)
        source_scene = p.get('source_scene')
        if source_scene:
            qs = qs.filter(source_scene_id=source_scene)
        if self.action == 'list':
            from folders.views import filter_archived_param, parse_flag_param
            qs = filter_archived_param(self.request, qs)
            qs = filter_hidden(qs, parse_flag_param(self.request, 'hidden'))
        return qs

    # ── upload ────────────────────────────────────────────────────────────────

    def create(self, request):
        uploaded = request.FILES.get('file')
        if not uploaded:
            return Response({'error': 'No file provided (field: file)'}, status=400)

        # ── parse metadata ────────────────────────────────────────────────────
        scope = request.data.get('scope', Resource.SCOPE_SHARED)
        if scope not in (Resource.SCOPE_SHARED, Resource.SCOPE_SCENE):
            return Response({'error': f'Invalid scope: {scope!r}'}, status=400)

        scene_id = request.data.get('scene_id') or None
        if scope == Resource.SCOPE_SCENE and not scene_id:
            return Response({'error': 'scene_id required for scope=scene'}, status=400)

        original_name = uploaded.name
        m = _EXT_RE.search(original_name)
        ext = m.group(0).lower() if m else ''
        bare_name = original_name[:-len(ext)] if ext else original_name

        raw_slug = request.data.get('slug', '').strip()
        slug = _normalize_slug(raw_slug) if raw_slug else _normalize_slug(bare_name)
        if not slug:
            return Response({'error': 'Could not derive a slug from the filename'}, status=400)

        display_name = request.data.get('display_name', original_name).strip() or original_name

        try:
            tags = json.loads(request.data.get('tags', '[]'))
            if not isinstance(tags, list):
                tags = []
        except (json.JSONDecodeError, ValueError):
            tags = []

        description = request.data.get('description', '').strip()

        # ── MIME / type detection ─────────────────────────────────────────────
        mime = uploaded.content_type or mimetypes.guess_type(original_name)[0] or ''
        resource_type = _detect_type(mime, ext)

        # ── write to disk ─────────────────────────────────────────────────────
        dest = _storage_path(scope, slug, ext, scene_id)
        dest.parent.mkdir(parents=True, exist_ok=True)

        if dest.exists():
            return Response(
                {'error': f'A resource already exists at {scope}:{slug}{ext}'},
                status=status.HTTP_409_CONFLICT,
            )

        try:
            with open(dest, 'wb') as fh:
                for chunk in uploaded.chunks():
                    fh.write(chunk)
        except OSError as exc:
            return Response({'error': str(exc)}, status=500)

        checksum = _sha256(dest)

        # ── create DB record ──────────────────────────────────────────────────
        scene_obj = None
        if scope == Resource.SCOPE_SCENE:
            from scenes.models import Scene
            try:
                scene_obj = Scene.objects.get(pk=scene_id)
            except Scene.DoesNotExist:
                dest.unlink(missing_ok=True)
                return Response({'error': f'Scene {scene_id!r} not found'}, status=404)

        folder = None
        folder_id = request.data.get('folder') or None
        if folder_id:
            from folders.services import FolderError, get_folder
            try:
                folder = get_folder(request.user, folder_id)
            except FolderError as exc:
                dest.unlink(missing_ok=True)
                return Response({'error': str(exc)}, status=400)

        resource = Resource(
            slug=slug,
            extension=ext,
            scope=scope,
            scene=scene_obj,
            display_name=display_name,
            description=description,
            resource_type=resource_type,
            tags=tags,
            mime_type=mime,
            storage_path=str(dest),
            size_bytes=uploaded.size,
            sha256=checksum,
            created_by=request.user if request.user.is_authenticated else None,
        )
        record_upload(resource, request.user, original_name)
        resource.save()
        if folder is not None:
            from folders.services import place
            place(folder.owner, folder, [resource])

        return Response(ResourceSerializer(resource).data, status=status.HTTP_201_CREATED)

    def destroy(self, request, pk=None):
        resource = self.get_object()
        path = Path(resource.storage_path)
        if path.exists():
            path.unlink()
            prune_empty_dirs(path.parent)
        resource.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)

    # ── rename ────────────────────────────────────────────────────────────────

    @action(detail=True, methods=['post'])
    def rename(self, request, pk=None):
        """POST /resources/{id}/rename/ — change the display name and/or slug.

        Body: {display_name?, slug?, force?}. A new slug moves the file and
        changes the address; scenes that name the old address are listed in
        a 409 `{error, used_by}` unless `force` is true. Owners rename their
        own resources, managers anyone's.
        """
        from folders.services import can_archive
        resource = self.get_object()
        if not can_archive(request.user, resource):
            return Response({'error': 'Only its owner or a manager can rename this resource.'},
                            status=status.HTTP_403_FORBIDDEN)
        data = request.data
        slug = data.get('slug')
        if slug is not None and not data.get('force'):
            new_slug = normalize_slug(str(slug).strip())
            if new_slug and new_slug != resource.slug:
                used_by = [{'id': str(s.id), 'title': s.title} for s in scenes_using(resource)]
                if used_by:
                    return Response({
                        'error': f'{len(used_by)} scene(s) use {resource.address}.',
                        'used_by': used_by,
                    }, status=status.HTTP_409_CONFLICT)
        try:
            rename_resource(resource, display_name=data.get('display_name'), slug=slug)
        except RenameConflict as exc:
            return Response({'error': str(exc)}, status=status.HTTP_409_CONFLICT)
        except RenameError as exc:
            return Response({'error': str(exc)}, status=400)
        except OSError as exc:
            return Response({'error': f'Could not move the file: {exc}'}, status=500)
        return Response(ResourceSerializer(resource).data)

    # ── download ──────────────────────────────────────────────────────────────

    @action(detail=True, methods=['get'])
    def download(self, request, pk=None):
        resource = self.get_object()
        path = Path(resource.storage_path)
        if not path.exists():
            raise Http404('File not found on disk')
        return FileResponse(
            open(path, 'rb'),
            as_attachment=True,
            filename=f'{resource.slug.split("/")[-1]}{resource.extension}',
            content_type=resource.mime_type or 'application/octet-stream',
        )

    # ── read by address ───────────────────────────────────────────────────────

    @action(detail=False, methods=['get'])
    def read(self, request):
        """Return UTF-8 text content of a resource identified by its address.

        Query params:
            address  – full address, e.g. ``scene:output/result.txt``
            scene_id – disambiguates scene-scoped resources when address alone
                       matches multiple records (rare)
        """
        address = request.query_params.get('address', '').strip()
        if not address:
            return Response({'error': 'address parameter is required'}, status=400)
        if ':' not in address:
            return Response(
                {'error': 'address must have the form scope:slug[.ext]'}, status=400
            )

        scope, rest = address.split(':', 1)
        m = _EXT_RE.search(rest)
        if m:
            ext  = m.group(0).lower()
            slug = rest[: -len(ext)]
        else:
            ext  = ''
            slug = rest

        scene_id = request.query_params.get('scene_id')

        # ── 1. Try DB lookup first ────────────────────────────────────────────
        qs = Resource.objects.filter(scope=scope, slug=slug, extension=ext)
        if scene_id:
            qs = qs.filter(scene_id=scene_id)

        resource = None
        try:
            resource = qs.get()
        except Resource.DoesNotExist:
            pass
        except Resource.MultipleObjectsReturned:
            resource = qs.order_by('-updated_at').first()
        if resource is None and not _storage_path(scope, slug, ext, scene_id).exists():
            # A renamed resource is still found by a former slug.
            former = Resource.objects.filter(
                scope=scope, slug_aliases__contains=[slug], extension=ext)
            if scene_id:
                former = former.filter(scene_id=scene_id)
            resource = former.order_by('-updated_at').first()

        # ── 2. Resolve the file path ──────────────────────────────────────────
        if resource:
            path = Path(resource.storage_path)
            rtype = resource.resource_type
        else:
            # File written by a scene component at runtime — not in DB yet.
            # Re-use the same path convention that the upload endpoint uses.
            path  = _storage_path(scope, slug, ext, scene_id)
            rtype = _detect_type('', ext)

        if not path.exists():
            raise Http404(f'File not found on disk: {address!r}')

        try:
            content = path.read_text(encoding='utf-8', errors='replace')
        except OSError as exc:
            return Response({'error': str(exc)}, status=500)

        return Response({
            'content': content,
            'address': address,
            'resource_type': rtype,
        })

    # ── write structured CSV (NoidBridge) ───────────────────────────────────────

    @action(detail=False, methods=['post'])
    def write_csv(self, request):
        """Write a CSV resource from structured data — never raw bytes.

        Used by embedded HTML apps (via the parent frame's NoidBridge proxy) to
        hand back results as data, not files: a column-name list and a row
        matrix. The server always serializes with `csv.writer` and always
        appends `.csv` itself, so the caller can never control file bytes,
        extension, or path — that's what makes this safe to expose to
        sandboxed third-party JS that never sees an auth token directly.

        Body: {scope, name, columns: [str], rows: [[str|num, ...], ...],
               scene_id?, display_name?}
        `name` must match `^\.?[A-Za-z0-9_-]{1,200}$` (a leading `.` makes a
        hidden resource; no other dots, no `/`) — rejected outright, never
        sanitized, so behavior is
        predictable to the caller. `display_name` is free text (matches the
        Resource model's own distinction between `slug` and `display_name`);
        it defaults to `name` when omitted.
        """
        data = request.data

        scope = data.get('scope')
        if scope not in (Resource.SCOPE_SHARED, Resource.SCOPE_SCENE):
            return Response({'error': f'Invalid scope: {scope!r}'}, status=400)

        name = str(data.get('name', ''))
        if not _CSV_NAME_RE.match(name):
            return Response(
                {'error': 'name must contain only letters, digits, "-", "_", '
                           'optionally after one leading "." (hidden); '
                           'no other dots, slashes, or extensions'},
                status=400,
            )
        display_name = str(data.get('display_name', '') or '').strip() or name

        scene_id = data.get('scene_id') or None
        scene_obj = None
        if scope == Resource.SCOPE_SCENE and not scene_id:
            return Response({'error': 'scene_id required for scope=scene'}, status=400)
        if scene_id:
            # For scope=scene this is where the file goes; for scope=shared it
            # only records which scene's app wrote it (provenance).
            from scenes.models import Scene
            try:
                scene_obj = Scene.objects.get(pk=scene_id)
            except (Scene.DoesNotExist, ValueError, DjangoValidationError):
                if scope == Resource.SCOPE_SCENE:
                    return Response({'error': f'Scene {scene_id!r} not found'}, status=404)
        app_address = str(data.get('app_address', '') or '')[:500]

        columns = data.get('columns')
        if not isinstance(columns, list) or not columns:
            return Response({'error': 'columns must be a non-empty array'}, status=400)
        if len(columns) > _MAX_CSV_COLS:
            return Response({'error': f'columns exceeds limit of {_MAX_CSV_COLS}'}, status=400)
        columns = [str(c) for c in columns]

        rows = data.get('rows')
        if not isinstance(rows, list):
            return Response({'error': 'rows must be an array'}, status=400)
        if len(rows) > _MAX_CSV_ROWS:
            return Response({'error': f'rows exceeds limit of {_MAX_CSV_ROWS}'}, status=400)

        str_rows = []
        for i, row in enumerate(rows):
            if not isinstance(row, list) or len(row) != len(columns):
                return Response(
                    {'error': f'row {i} has {len(row) if isinstance(row, list) else "?"} '
                               f'cells, expected {len(columns)} (matching columns)'},
                    status=400,
                )
            str_row = []
            for cell in row:
                cell = str(cell)
                if len(cell) > _MAX_CSV_CELL_CHARS:
                    return Response(
                        {'error': f'row {i} has a cell exceeding {_MAX_CSV_CELL_CHARS} characters'},
                        status=400,
                    )
                # Formula-injection guard: neutralize leading =,+,-,@ so a human
                # opening this in Excel/Sheets later doesn't execute a formula.
                if cell[:1] in ('=', '+', '-', '@'):
                    cell = "'" + cell
                str_row.append(cell)
            str_rows.append(str_row)

        buf = io.StringIO()
        writer = csv.writer(buf, quoting=csv.QUOTE_MINIMAL)
        writer.writerow(columns)
        writer.writerows(str_rows)
        content = buf.getvalue().encode('utf-8')
        if len(content) > _MAX_CSV_BYTES:
            return Response(
                {'error': f'serialized CSV exceeds limit of {_MAX_CSV_BYTES} bytes'},
                status=413,
            )

        dest = _storage_path(scope, name, '.csv', scene_id)
        dest.parent.mkdir(parents=True, exist_ok=True)
        try:
            with open(dest, 'wb') as fh:
                fh.write(content)
        except OSError as exc:
            return Response({'error': str(exc)}, status=500)

        checksum = _sha256(dest)
        resource, _created = Resource.objects.update_or_create(
            scope=scope,
            slug=name,
            extension='.csv',
            scene=scene_obj if scope == Resource.SCOPE_SCENE else None,
            defaults={
                'display_name': display_name,
                'resource_type': Resource.TYPE_CSV,
                'mime_type': 'text/csv',
                'storage_path': str(dest),
                'size_bytes': len(content),
                'sha256': checksum,
                'created_by': request.user if request.user.is_authenticated else None,
            },
        )
        record_app_write(resource, request.user, scene=scene_obj, app_address=app_address)
        resource.save(update_fields=['origin', 'source_scene', 'source_run', 'provenance'])
        if _created and scene_obj is not None and request.user.is_authenticated:
            from folders.services import file_next_to_scene
            file_next_to_scene(request.user, scene_obj, [resource])

        return Response(ResourceSerializer(resource).data, status=200)

    # ── tag autocomplete ──────────────────────────────────────────────────────

    @action(detail=False, methods=['get'])
    def tags(self, request):
        """Return the sorted list of all unique tags across all resources."""
        seen: set[str] = set()
        for row in Resource.objects.values_list('tags', flat=True):
            seen.update(row)
        return Response(sorted(seen))
