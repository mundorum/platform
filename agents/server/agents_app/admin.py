from django.contrib import admin

from .models import AgentConfig


@admin.register(AgentConfig)
class AgentConfigAdmin(admin.ModelAdmin):
    list_display = ('title', 'version', 'owner', 'is_public', 'revision', 'updated_at')
    list_filter = ('is_public',)
    search_fields = ('title', 'description', 'owner__email', 'id')
    readonly_fields = ('id', 'revision', 'created_at', 'updated_at', 'previous_version', 'next_version')
