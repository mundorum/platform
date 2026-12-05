"""Folder logic: trees, permissions, filing items, archiving, listing items.

A *space* names a tree from the requesting user's point of view:
``'mine'`` is the user's own tree, ``'managed'`` the managers' shared tree.
Views translate a space into a tree owner with :func:`tree_owner` and pass
the owner (a user, or None for the managed tree) to the other functions.
"""
from __future__ import annotations

from django.core.exceptions import ValidationError
from django.db import transaction
from django.db.models import Count, Q
from django.utils import timezone

from resources.models import Resource, filter_hidden
from scenes.models import Scene

from .models import Folder, FolderEntry

SPACE_MINE = 'mine'
SPACE_MANAGED = 'managed'
SPACES = (SPACE_MINE, SPACE_MANAGED)

NAME_MAX = 120
LIST_LIMIT = 500  # per kind, per items() call


class FolderError(Exception):
    """A request about folders that cannot be carried out (→ HTTP 400)."""


class FolderPermissionError(FolderError):
    """The user may not use this tree, folder or item (→ HTTP 403)."""


class FolderNotFound(FolderError):
    """No such folder in a tree the user may use (→ HTTP 404)."""


# ── trees ─────────────────────────────────────────────────────────────────────

def is_manager(user) -> bool:
    if user is None or not getattr(user, 'is_authenticated', False):
        return False
    profile = getattr(user, 'profile', None)
    return getattr(profile, 'role', None) == 'manager'


def tree_owner(user, space: str):
    """Return the owner of the tree `space` names for `user` (None = managed)."""
    if space == SPACE_MINE:
        if not getattr(user, 'is_authenticated', False):
            raise FolderPermissionError('Sign in to use folders.')
        return user
    if space == SPACE_MANAGED:
        if not is_manager(user):
            raise FolderPermissionError('Only managers can use the managed folders.')
        return None
    raise FolderError(f'Unknown space {space!r} (expected "mine" or "managed").')


def _in_tree(qs, owner):
    return qs.filter(owner__isnull=True) if owner is None else qs.filter(owner=owner)


def folders_of(owner):
    return _in_tree(Folder.objects.all(), owner)


def entries_of(owner):
    return _in_tree(FolderEntry.objects.all(), owner)


def get_folder(user, folder_id) -> Folder:
    """Return a folder `user` may change: one of their own, or managed ones for managers."""
    try:
        folder = Folder.objects.get(pk=folder_id)
    except (Folder.DoesNotExist, ValueError, ValidationError):  # bad UUIDs: ValidationError
        raise FolderNotFound('Folder not found.') from None
    if folder.owner_id is None:
        if not is_manager(user):
            raise FolderNotFound('Folder not found.')
    elif folder.owner_id != getattr(user, 'pk', None):
        raise FolderNotFound('Folder not found.')
    return folder


def paths_of(owner) -> dict:
    """Map folder id → list of names from the tree's root down to that folder."""
    rows = {f.pk: (f.name, f.parent_id) for f in folders_of(owner)}
    cache: dict = {}

    def path(pk):
        if pk in cache:
            return cache[pk]
        name, parent = rows[pk]
        result = (path(parent) if parent in rows else []) + [name]
        cache[pk] = result
        return result

    return {pk: path(pk) for pk in rows}


# ── folder CRUD ───────────────────────────────────────────────────────────────

def _clean_name(name) -> str:
    name = str(name or '').strip()
    if not name:
        raise FolderError('A folder needs a name.')
    if len(name) > NAME_MAX:
        raise FolderError(f'Folder names are at most {NAME_MAX} characters.')
    if '/' in name:
        raise FolderError('Folder names cannot contain "/".')
    return name


def _check_sibling_free(owner, parent, name, exclude_pk=None):
    qs = folders_of(owner).filter(parent=parent, name=name)
    if exclude_pk is not None:
        qs = qs.exclude(pk=exclude_pk)
    if qs.exists():
        raise FolderError(f'There is already a folder named "{name}" here.')


def _check_parent(owner, parent):
    if parent is not None and parent.owner_id != (owner.pk if owner else None):
        raise FolderError('The parent folder belongs to another tree.')


def create_folder(owner, name, parent: Folder | None = None) -> Folder:
    name = _clean_name(name)
    _check_parent(owner, parent)
    _check_sibling_free(owner, parent, name)
    return Folder.objects.create(owner=owner, name=name, parent=parent)


def update_folder(folder: Folder, *, name=None, parent=...) -> Folder:
    """Rename and/or move a folder. `parent=None` moves it to the root."""
    owner = folder.owner
    new_name = folder.name if name is None else _clean_name(name)
    new_parent = folder.parent if parent is ... else parent
    _check_parent(owner, new_parent)
    # No cycles: the new parent may not be the folder or one of its descendants.
    node = new_parent
    while node is not None:
        if node.pk == folder.pk:
            raise FolderError('A folder cannot be moved into itself or its subfolders.')
        node = node.parent
    _check_sibling_free(owner, new_parent, new_name, exclude_pk=folder.pk)
    folder.name = new_name
    folder.parent = new_parent
    folder.save()
    return folder


def delete_folder(folder: Folder) -> None:
    """Delete a folder and its subfolders; their items become unfiled.

    Scenes and resources are never deleted with a folder.
    """
    folder.delete()


# ── filing items ──────────────────────────────────────────────────────────────

def can_file(user, owner, item) -> bool:
    """May `user` file `item` in the tree of `owner`?"""
    if owner is None:
        return is_manager(user)
    if owner.pk != getattr(user, 'pk', None):
        return False
    if is_manager(user) or isinstance(item, Resource):
        return True  # every signed-in user can list every resource
    return item.owner_id == user.pk or item.is_public


def _item_field(item) -> str:
    if isinstance(item, Scene):
        return 'scene'
    if isinstance(item, Resource):
        return 'resource'
    raise TypeError(f'Cannot file {item!r}')


@transaction.atomic
def place(owner, folder: Folder | None, items) -> int:
    """File `items` in `folder` of `owner`'s tree; `folder=None` unfiles them.

    Each item leaves whatever folder it had in that tree. Returns the count.
    """
    if folder is not None and folder.owner_id != (owner.pk if owner else None):
        raise FolderError('The folder belongs to another tree.')
    count = 0
    for item in items:
        field = _item_field(item)
        entries_of(owner).filter(**{field: item}).delete()
        if folder is not None:
            FolderEntry.objects.create(folder=folder, owner=owner, **{field: item})
        count += 1
    return count


def folder_of(owner, item) -> Folder | None:
    entry = entries_of(owner).filter(**{_item_field(item): item}).select_related('folder').first()
    return entry.folder if entry else None


def file_next_to_scene(user, scene: Scene, resources) -> None:
    """File new outputs of `scene` in the folder where `user` keeps the scene.

    Only resources not yet filed in the user's tree are moved; nothing
    happens if the scene is unfiled.
    """
    folder = folder_of(user, scene)
    if folder is None:
        return
    filed = set(entries_of(user).filter(resource__in=resources).values_list('resource_id', flat=True))
    place(user, folder, [r for r in resources if r.pk not in filed])


# ── archive ───────────────────────────────────────────────────────────────────
#
# Archiving is organizational only: an archived scene or resource keeps its
# folders, address and content, and opens, saves, runs and plays like a
# current one. It is a property of the item (not of a tree), so it shows the
# same for its author, the managers and anyone who filed it.

def parse_flag(raw, name='archived'):
    """Turn an `archived` or `hidden` query value into True, False or None (= both)."""
    value = str(raw if raw is not None else '').strip().lower()
    if value in ('', 'all', 'any'):
        return None
    if value in ('true', '1', 'yes'):
        return True
    if value in ('false', '0', 'no'):
        return False
    raise FolderError(f'Unknown {name} filter {raw!r} (expected true, false or all).')


def parse_archived(raw):
    return parse_flag(raw, 'archived')


def filter_archived(qs, archived, prefix=''):
    """Keep archived items (True), current ones (False) or both (None)."""
    if archived is None:
        return qs
    return qs.filter(**{f'{prefix}archived_at__isnull': not archived})


def item_owner(item):
    """The user an item belongs to: a scene's owner; a resource's creator,
    else the owner of the scene it is scoped to."""
    if isinstance(item, Scene):
        return item.owner
    if item.created_by_id:
        return item.created_by
    return item.scene.owner if item.scene_id else None


def can_archive(user, item) -> bool:
    """Owners archive their own items; managers archive anyone's."""
    if is_manager(user):
        return True
    owner = item_owner(item)
    return owner is not None and owner.pk == getattr(user, 'pk', None)


def set_archived(targets, archived: bool) -> int:
    """Archive (or restore) scenes and resources; return how many changed state.

    Uses queryset updates so `updated_at` is untouched: archiving does not
    reorder lists sorted by last edit. Re-archiving keeps the first date.
    """
    stamp = timezone.now() if archived else None
    changed = 0
    for model in (Scene, Resource):
        ids = [t.pk for t in targets if isinstance(t, model)]
        if ids:
            changed += model.objects.filter(pk__in=ids, archived_at__isnull=archived) \
                .update(archived_at=stamp)
    return changed


# ── listing ───────────────────────────────────────────────────────────────────

def folder_counts(owner, *, archived=None, kind=None, hidden=None) -> dict:
    """Map folder id → number of items directly in it, in `owner`'s tree.

    `archived`, `kind` and `hidden` filter like in :func:`items`; folders
    with no matching item are absent from the map.
    """
    entries = entries_of(owner)
    if hidden is not None:
        # Only resources can be hidden: hidden=True keeps hidden resources
        # only, hidden=False drops them and keeps every scene.
        hidden_res = filter_hidden(entries.filter(resource__isnull=False), True, 'resource__')
        entries = entries.filter(pk__in=hidden_res.values('pk')) if hidden \
            else entries.exclude(pk__in=hidden_res.values('pk'))
    if kind == 'scene':
        entries = filter_archived(entries.filter(scene__isnull=False), archived, 'scene__')
    elif kind == 'resource':
        entries = filter_archived(entries.filter(resource__isnull=False), archived, 'resource__')
    elif kind:
        raise FolderError(f'Unknown kind {kind!r} (expected "scene" or "resource").')
    elif archived is not None:
        # Each entry holds one kind; the other side's join is NULL, so test both.
        entries = entries.filter(
            Q(scene__isnull=False, scene__archived_at__isnull=not archived)
            | Q(resource__isnull=False, resource__archived_at__isnull=not archived))
    rows = entries.order_by().values('folder').annotate(n=Count('id')).values_list('folder', 'n')
    return dict(rows)


def items(user, owner, *, folder='all', author=None, kind=None, search='', archived=None,
          hidden=None):
    """Return (scenes, resources, truncated) visible in `owner`'s tree.

    folder: 'all' (every item of the tree's population), 'unfiled' (items
    without a folder in this tree) or a Folder (items directly in it).
    archived: True (archived only), False (current only) or None (both).
    hidden: True (hidden resources only, no scenes), False (no hidden
    resources) or None (both); see resources.models for the dot rule.

    The population of a user's tree is what they own (their scenes, the
    resources they created or that belong to their scenes) plus whatever
    they filed; the managed tree's population is everything.
    """
    scenes = Scene.objects.select_related('owner')
    resources = Resource.objects.select_related('created_by', 'source_scene', 'scene')
    tree_entries = entries_of(owner)

    if owner is not None:
        scenes = scenes.filter(
            Q(owner=owner) | Q(pk__in=tree_entries.filter(scene__isnull=False).values('scene'))
        )
        resources = resources.filter(
            Q(created_by=owner) | Q(scene__owner=owner)
            | Q(pk__in=tree_entries.filter(resource__isnull=False).values('resource'))
        )

    if isinstance(folder, Folder):
        scenes = scenes.filter(pk__in=tree_entries.filter(folder=folder).values('scene'))
        resources = resources.filter(pk__in=tree_entries.filter(folder=folder).values('resource'))
    elif folder == 'unfiled':
        scenes = scenes.exclude(pk__in=tree_entries.filter(scene__isnull=False).values('scene'))
        resources = resources.exclude(
            pk__in=tree_entries.filter(resource__isnull=False).values('resource'))
    elif folder != 'all':
        raise FolderError(f'Unknown folder selector {folder!r}.')

    if author:
        scenes = scenes.filter(owner_id=author)
        resources = resources.filter(Q(created_by_id=author) | Q(scene__owner_id=author))
    if search:
        scenes = scenes.filter(title__icontains=search)
        resources = resources.filter(Q(display_name__icontains=search) | Q(slug__icontains=search))
    scenes = filter_archived(scenes, archived)
    resources = filter_hidden(filter_archived(resources, archived), hidden)
    if hidden:
        scenes = scenes.none()  # scenes are never hidden
    if kind == 'scene':
        resources = resources.none()
    elif kind == 'resource':
        scenes = scenes.none()
    elif kind:
        raise FolderError(f'Unknown kind {kind!r} (expected "scene" or "resource").')

    scenes = list(scenes.distinct().order_by('-updated_at')[:LIST_LIMIT + 1])
    resources = list(resources.distinct().order_by('-updated_at')[:LIST_LIMIT + 1])
    truncated = len(scenes) > LIST_LIMIT or len(resources) > LIST_LIMIT
    return scenes[:LIST_LIMIT], resources[:LIST_LIMIT], truncated


def placements(owner, scenes, resources) -> tuple[dict, dict]:
    """Map scene id → folder id and resource id → folder id in `owner`'s tree."""
    entries = entries_of(owner)
    scene_map = dict(entries.filter(scene__in=scenes).values_list('scene_id', 'folder_id'))
    res_map = dict(entries.filter(resource__in=resources).values_list('resource_id', 'folder_id'))
    return scene_map, res_map
