from rest_framework import serializers

from resources.serializers import ResourceSerializer, user_label

from .models import Folder


class FolderSerializer(serializers.ModelSerializer):
    space = serializers.ReadOnlyField()
    path = serializers.SerializerMethodField()
    count = serializers.SerializerMethodField()

    class Meta:
        model = Folder
        fields = ['id', 'name', 'parent', 'space', 'path', 'count', 'created_at', 'updated_at']
        read_only_fields = fields

    def get_count(self, obj) -> int | None:
        """Items directly in the folder that match the list's filters (list only)."""
        counts = self.context.get('counts')
        return None if counts is None else counts.get(obj.pk, 0)

    def get_path(self, obj) -> list[str]:
        paths = self.context.get('paths')
        if paths is not None and obj.pk in paths:
            return paths[obj.pk]
        names, node = [], obj
        while node is not None:
            names.append(node.name)
            node = node.parent
        return names[::-1]


def scene_item(scene, folder_id, paths) -> dict:
    """A scene as listed in a folder: no spec or layout (fetch the scene to open it)."""
    return {
        'kind': 'scene',
        'id': str(scene.pk),
        'title': scene.title,
        'owner': scene.owner_id,
        'owner_name': user_label(scene.owner),
        'is_public': scene.is_public,
        'archived_at': scene.archived_at,
        'created_at': scene.created_at,
        'updated_at': scene.updated_at,
        'folder': folder_id,
        'folder_path': paths.get(folder_id, []) if folder_id else [],
    }


def resource_item(resource, folder_id, paths) -> dict:
    data = ResourceSerializer(resource).data
    owner = resource.created_by or (resource.scene.owner if resource.scene_id else None)
    data.update({
        'kind': 'resource',
        'owner': owner.pk if owner else None,
        'owner_name': user_label(owner),
        'folder': folder_id,
        'folder_path': paths.get(folder_id, []) if folder_id else [],
    })
    return data
