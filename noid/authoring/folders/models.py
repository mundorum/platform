"""Virtual folders for scenes and resources.

Folders are virtual: they never move files on disk, and a resource's address
(`scope:slug.ext`) does not change when it is filed. Every folder belongs to a
*tree*:

* a user's own tree (``owner`` = that user) — how an author organizes the
  scenes and resources they work with;
* the managed tree (``owner`` = NULL) — one tree shared by all managers, used
  by the management tool to organize every author's work.

A scene or resource sits in at most one folder per tree (``FolderEntry``),
so an author's organization and the managers' organization of the same item
are independent. An item with no entry in a tree is "unfiled" in it.
"""
import uuid

from django.conf import settings
from django.db import models
from django.db.models import Q


class Folder(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    name = models.CharField(max_length=120)
    parent = models.ForeignKey(
        'self', null=True, blank=True,
        on_delete=models.CASCADE,
        related_name='children',
    )
    # NULL = the managed tree, shared by every manager.
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.CASCADE,
        related_name='noid_folders',
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['name']
        constraints = [
            models.UniqueConstraint(
                fields=['owner', 'parent', 'name'],
                nulls_distinct=False,
                name='folder_unique_sibling_name',
            ),
        ]

    def __str__(self):
        return self.name

    @property
    def space(self) -> str:
        return 'managed' if self.owner_id is None else 'mine'


class FolderEntry(models.Model):
    """Places one scene or one resource in one folder of one tree."""

    folder = models.ForeignKey(Folder, on_delete=models.CASCADE, related_name='entries')
    # Always equal to folder.owner: stored so "one folder per item per tree"
    # can be a database constraint.
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.CASCADE,
        related_name='noid_folder_entries',
    )
    scene = models.ForeignKey(
        'scenes.Scene', null=True, blank=True,
        on_delete=models.CASCADE,
        related_name='folder_entries',
    )
    resource = models.ForeignKey(
        'resources.Resource', null=True, blank=True,
        on_delete=models.CASCADE,
        related_name='folder_entries',
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.CheckConstraint(
                condition=(
                    Q(scene__isnull=False, resource__isnull=True)
                    | Q(scene__isnull=True, resource__isnull=False)
                ),
                name='folderentry_one_item',
            ),
            models.UniqueConstraint(
                fields=['owner', 'scene'],
                condition=Q(scene__isnull=False),
                nulls_distinct=False,
                name='folderentry_unique_scene_per_tree',
            ),
            models.UniqueConstraint(
                fields=['owner', 'resource'],
                condition=Q(resource__isnull=False),
                nulls_distinct=False,
                name='folderentry_unique_resource_per_tree',
            ),
        ]

    def __str__(self):
        return f'{self.scene_id or self.resource_id} in {self.folder_id}'
