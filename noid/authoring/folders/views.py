"""Virtual folders (/noid/api/folders/) and the management tool (/noid/api/manage/).

Views only parse requests and shape responses; folders/services.py decides.
"""
from django.contrib.auth import get_user_model
from django.db.models import Count, Q
from rest_framework import status, viewsets
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response
from rest_framework.views import APIView

from resources.models import Resource
from resources.serializers import user_label
from scenes.models import Scene

from . import services
from .models import Folder
from .permissions import IsManager
from .serializers import FolderSerializer, resource_item, scene_item

_ERROR_STATUS = [
    (services.FolderPermissionError, status.HTTP_403_FORBIDDEN),
    (services.FolderNotFound, status.HTTP_404_NOT_FOUND),
    (services.FolderError, status.HTTP_400_BAD_REQUEST),
]


def _error(exc: services.FolderError) -> Response:
    for cls, code in _ERROR_STATUS:
        if isinstance(exc, cls):
            return Response({'error': str(exc)}, status=code)
    raise exc


def parse_flag_param(request, name):
    """Read a list's `?<name>=true|false|all` (400 on anything else)."""
    try:
        return services.parse_flag(request.query_params.get(name), name)
    except services.FolderError as exc:
        raise ValidationError({name: str(exc)}) from None


def filter_archived_param(request, qs):
    """Apply a list's `?archived=true|false|all` to a Scene or Resource queryset.

    Used by the plain scene and resource lists too; omitted means both.
    """
    return services.filter_archived(qs, parse_flag_param(request, 'archived'))


def _parent(user, raw):
    return None if raw in (None, '', 'root') else services.get_folder(user, raw)


def _items_of(data) -> list:
    """The scenes and resources named by a body's `scenes` and `resources` id lists."""
    scene_ids = list(data.get('scenes') or [])
    res_ids = list(data.get('resources') or [])
    try:
        found = list(Scene.objects.filter(pk__in=scene_ids).select_related('owner')) + \
            list(Resource.objects.filter(pk__in=res_ids).select_related('created_by', 'scene__owner'))
    except Exception:
        raise services.FolderError('Invalid scene or resource id.') from None
    if len(found) != len(set(map(str, scene_ids))) + len(set(map(str, res_ids))):
        raise services.FolderNotFound('Some scenes or resources were not found.')
    return found


def _label(item) -> str:
    return getattr(item, 'title', None) or item.display_name


class FolderViewSet(viewsets.ModelViewSet):
    """Folders of the user's own tree, or of the managed tree (managers).

    GET    /folders/?space=mine|managed   flat list, each with its path and
           [&archived=true|false|all]     the count of items directly in it
           [&kind=scene|resource]         that match archived, kind and hidden
           [&hidden=true|false|all]
    POST   /folders/                      {space, name, parent?}
    PATCH  /folders/{id}/                 {name?, parent?}  (parent null = root)
    DELETE /folders/{id}/                 subfolders go too; items become unfiled
    """
    serializer_class = FolderSerializer
    http_method_names = ['get', 'post', 'patch', 'delete', 'head', 'options']

    def get_queryset(self):
        user = self.request.user
        q = Q(owner=user)
        if services.is_manager(user):
            q |= Q(owner__isnull=True)
        return Folder.objects.filter(q).select_related('parent')

    def list(self, request):
        try:
            p = request.query_params
            owner = services.tree_owner(request.user, p.get('space', 'mine'))
            counts = services.folder_counts(
                owner, archived=services.parse_archived(p.get('archived')),
                kind=p.get('kind') or None, hidden=services.parse_flag(p.get('hidden'), 'hidden'))
        except services.FolderError as exc:
            return _error(exc)
        folders = services.folders_of(owner).order_by('name')
        ctx = {'paths': services.paths_of(owner), 'counts': counts}
        return Response(FolderSerializer(folders, many=True, context=ctx).data)

    def create(self, request):
        data = request.data
        try:
            owner = services.tree_owner(request.user, data.get('space', 'mine'))
            folder = services.create_folder(owner, data.get('name'), _parent(request.user, data.get('parent')))
        except services.FolderError as exc:
            return _error(exc)
        return Response(FolderSerializer(folder).data, status=status.HTTP_201_CREATED)

    def partial_update(self, request, pk=None):
        data = request.data
        try:
            folder = services.get_folder(request.user, pk)
            kwargs = {}
            if 'name' in data:
                kwargs['name'] = data['name']
            if 'parent' in data:
                kwargs['parent'] = _parent(request.user, data['parent'])
            services.update_folder(folder, **kwargs)
        except services.FolderError as exc:
            return _error(exc)
        return Response(FolderSerializer(folder).data)

    def destroy(self, request, pk=None):
        try:
            folder = services.get_folder(request.user, pk)
        except services.FolderError as exc:
            return _error(exc)
        services.delete_folder(folder)
        return Response(status=status.HTTP_204_NO_CONTENT)


class FolderPlaceView(APIView):
    """POST /folders/place/ — file scenes and resources in a folder.

    Body: {space, folder: id | null, scenes: [id…], resources: [id…]}.
    folder null unfiles them in that space.
    """

    def post(self, request):
        data = request.data
        try:
            owner = services.tree_owner(request.user, data.get('space', 'mine'))
            folder = _parent(request.user, data.get('folder'))
            if folder is not None and folder.owner_id != (owner.pk if owner else None):
                raise services.FolderError('The folder belongs to another space.')
            found = _items_of(data)
            for item in found:
                if not services.can_file(request.user, owner, item):
                    raise services.FolderPermissionError(f'You cannot file "{_label(item)}" here.')
            count = services.place(owner, folder, found)
        except services.FolderError as exc:
            return _error(exc)
        return Response({'placed': count, 'folder': str(folder.pk) if folder else None})


class ArchiveView(APIView):
    """POST /folders/archive/ — archive or restore scenes and resources.

    Body: {archived: true|false, scenes: [id…], resources: [id…]}.
    Owners archive their own items, managers anyone's. Folders are kept.
    """

    def post(self, request):
        data = request.data
        try:
            archived = data.get('archived', True)
            if not isinstance(archived, bool):
                raise services.FolderError('archived must be true or false.')
            found = _items_of(data)
            for item in found:
                if not services.can_archive(request.user, item):
                    raise services.FolderPermissionError(
                        f'Only its owner or a manager can archive "{_label(item)}".')
            changed = services.set_archived(found, archived)
        except services.FolderError as exc:
            return _error(exc)
        return Response({'changed': changed, 'archived': archived})


class FolderItemsView(APIView):
    """GET /folders/items/ — the scenes and resources of a folder.

    Query: space=mine|managed, folder=all|unfiled|<id> (default all),
    author=<user id>, kind=scene|resource, search=<text>,
    archived=true|false|all (default all: archived and current),
    hidden=true|false|all (default all: hidden resources and the others).
    """

    def get(self, request):
        p = request.query_params
        try:
            owner = services.tree_owner(request.user, p.get('space', 'mine'))
            raw = p.get('folder', 'all')
            folder = raw if raw in ('all', 'unfiled') else services.get_folder(request.user, raw)
            if isinstance(folder, Folder) and folder.owner_id != (owner.pk if owner else None):
                raise services.FolderNotFound('Folder not found.')
            author = p.get('author') or None
            if author is not None and not str(author).isdigit():
                raise services.FolderError('author must be a user id.')
            scenes, resources, truncated = services.items(
                request.user, owner, folder=folder, author=author,
                kind=p.get('kind') or None, search=p.get('search', '').strip(),
                archived=services.parse_archived(p.get('archived')),
                hidden=services.parse_flag(p.get('hidden'), 'hidden'),
            )
        except services.FolderError as exc:
            return _error(exc)
        paths = services.paths_of(owner)
        scene_map, res_map = services.placements(owner, scenes, resources)
        return Response({
            'scenes': [scene_item(s, scene_map.get(s.pk), paths) for s in scenes],
            'resources': [resource_item(r, res_map.get(r.pk), paths) for r in resources],
            'truncated': truncated,
        })


class ManageAuthorsView(APIView):
    """GET /manage/authors/ — every user with scenes or resources (managers only)."""

    permission_classes = [IsManager]

    def get(self, request):
        User = get_user_model()
        users = (
            User.objects
            .annotate(
                scene_count=Count('scenes', distinct=True),
                resource_count=Count('resources', distinct=True),
            )
            .filter(Q(scene_count__gt=0) | Q(resource_count__gt=0))
            .select_related('profile')
            .order_by('first_name', 'last_name', 'email')
        )
        return Response([
            {
                'id': u.pk,
                'name': user_label(u),
                'email': u.email,
                'role': getattr(getattr(u, 'profile', None), 'role', ''),
                'scene_count': u.scene_count,
                'resource_count': u.resource_count,
            }
            for u in users
        ])
