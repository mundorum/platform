"""Resource storage and renaming.

Renaming a resource can change two things:

- its display name, a free label shown in the lists;
- its address (`scope:slug.ext`): the slug changes, the scope and the
  extension stay. The file moves on disk to the path the new slug names, and
  the old slug is kept in `slug_aliases`, so `resources/read/` still finds the
  resource by its former address.

Scenes refer to resources by address and a run resolves the address on disk,
so a scene that still names the old address no longer finds the file.
`scenes_using()` lists those scenes, so the caller can warn before moving.
"""
from pathlib import Path

from django.conf import settings
from django.db import transaction

from .models import Resource
from .provenance import normalize_slug


class RenameError(Exception):
    """The rename cannot be carried out (→ HTTP 400)."""


class RenameConflict(RenameError):
    """Another resource already holds the new address (→ HTTP 409)."""


def shared_root() -> Path:
    return Path(settings.SHARED_RESOURCES_DIR)


def storage_path(scope: str, slug: str, ext: str, scene_id=None) -> Path:
    """Where a resource with this address lives on disk."""
    if scope == Resource.SCOPE_SHARED:
        return shared_root() / f'{slug}{ext}'
    # scene-scoped: stored inside the scene package data/ directory
    return Path(settings.SCENE_PACKAGES_DIR) / str(scene_id) / 'data' / f'{slug}{ext}'


def prune_empty_dirs(directory: Path) -> None:
    """Remove empty directories from `directory` up to a resource root."""
    roots = {shared_root(), Path(settings.SCENE_PACKAGES_DIR)}
    while directory not in roots and directory.is_dir() and not any(directory.iterdir()):
        directory.rmdir()
        directory = directory.parent


def scenes_using(resource: Resource, address: str | None = None):
    """Scenes whose spec names `address` (default: the resource's own).

    A scene-scoped address only resolves inside its own scene, so only that
    scene is searched for it. The match is on the spec's text, so it may
    over-report (an address that is a prefix of another); it is meant for
    warnings, never for rewriting.
    """
    from scenes.models import Scene
    address = address or resource.address
    qs = Scene.objects.filter(spec__icontains=address)
    if resource.scope == Resource.SCOPE_SCENE:
        qs = qs.filter(pk=resource.scene_id)
    return qs.order_by('title')


def rename_resource(resource: Resource, *, display_name=None, slug=None) -> Resource:
    """Change a resource's display name and/or slug (moving its file).

    `None` leaves a field as it is. The slug is normalized like an upload's;
    a leading dot in a segment makes the resource hidden.
    """
    fields = []
    if display_name is not None:
        display_name = str(display_name).strip()
        if not display_name:
            raise RenameError('The name cannot be empty.')
        if len(display_name) > Resource._meta.get_field('display_name').max_length:
            raise RenameError('The name is too long.')
        if display_name != resource.display_name:
            resource.display_name = display_name
            fields.append('display_name')

    old_path = new_path = None
    if slug is not None:
        new_slug = normalize_slug(str(slug).strip())
        if not new_slug:
            raise RenameError('The address needs a name: letters, digits, "-", "/".')
        if len(new_slug) > Resource._meta.get_field('slug').max_length:
            raise RenameError('The address is too long.')
        if new_slug != resource.slug:
            clash = Resource.objects.filter(scope=resource.scope, slug=new_slug)
            if resource.scope == Resource.SCOPE_SCENE:
                clash = clash.filter(scene_id=resource.scene_id)
            if clash.exclude(pk=resource.pk).exists():
                raise RenameConflict(
                    f'Another resource already uses the name {resource.scope}:{new_slug}.')
            new_path = storage_path(resource.scope, new_slug, resource.extension, resource.scene_id)
            if new_path.exists():
                raise RenameConflict(
                    f'A file already exists at {resource.scope}:{new_slug}{resource.extension}.')
            old_path = Path(resource.storage_path)
            aliases = [a for a in (resource.slug_aliases or []) if a != new_slug]
            if resource.slug not in aliases:
                aliases.append(resource.slug)
            resource.slug_aliases = aliases
            resource.slug = new_slug
            resource.storage_path = str(new_path)
            fields += ['slug', 'slug_aliases', 'storage_path']

    if not fields:
        return resource

    moved = False
    try:
        with transaction.atomic():
            if new_path is not None and old_path.exists():
                new_path.parent.mkdir(parents=True, exist_ok=True)
                old_path.rename(new_path)
                moved = True
            resource.save(update_fields=fields + ['updated_at'])
    except Exception:
        if moved:
            new_path.rename(old_path)
            prune_empty_dirs(new_path.parent)
        raise
    if moved:
        prune_empty_dirs(old_path.parent)
    return resource
