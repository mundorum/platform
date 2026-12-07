from rest_framework import serializers

from .models import Resource


def user_label(user) -> str:
    if user is None:
        return ''
    return user.get_full_name() or user.email or user.username


class ResourceSerializer(serializers.ModelSerializer):
    address = serializers.ReadOnlyField()
    size_human = serializers.SerializerMethodField()
    created_by_name = serializers.SerializerMethodField()
    source_scene_title = serializers.SerializerMethodField()
    hidden = serializers.BooleanField(source='is_hidden', read_only=True)

    class Meta:
        model = Resource
        fields = [
            'id', 'slug', 'slug_aliases', 'extension', 'address', 'hidden',
            'scope', 'scene',
            'display_name', 'description', 'resource_type', 'tags', 'mime_type',
            'size_bytes', 'size_human', 'sha256',
            'created_by', 'created_by_name',
            'origin', 'source_scene', 'source_scene_title', 'source_run', 'provenance',
            'archived_at', 'created_at', 'updated_at',
        ]
        # The address (slug, extension) changes only through the rename
        # action, which also moves the file; a plain PATCH would not.
        read_only_fields = [
            'id', 'slug', 'slug_aliases', 'extension', 'address', 'hidden', 'mime_type', 'size_bytes', 'sha256',
            'created_by', 'created_by_name',
            'origin', 'source_scene', 'source_scene_title', 'source_run', 'provenance',
            'archived_at', 'created_at', 'updated_at',
        ]

    def get_size_human(self, obj) -> str:
        n = obj.size_bytes
        for unit in ('B', 'KB', 'MB', 'GB'):
            if n < 1024:
                return f'{n:.0f} {unit}'
            n /= 1024
        return f'{n:.1f} TB'

    def get_created_by_name(self, obj) -> str:
        return user_label(obj.created_by)

    def get_source_scene_title(self, obj) -> str:
        # The live title while the scene exists, else the snapshot's.
        if obj.source_scene_id and obj.source_scene is not None:
            return obj.source_scene.title
        return (obj.provenance or {}).get('scene_title', '')
