"""
LLM Agents configurations stored in the platform database.

The app (agents/app) keeps configurations in the browser's local storage when
it runs alone. Inside the platform its Save/Load go through the API in
configs.py instead, and land here. One row per configuration *version*: the
row id is the version's own id, and versions are linked through
previous_version / next_version, as in the browser.
"""
from django.conf import settings
from django.db import models


class AgentConfig(models.Model):
    # The app's id for this version (32 hex chars for new configs; imported
    # files keep theirs).
    id = models.CharField(primary_key=True, max_length=64)
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name='agent_configs',
    )
    # Shared with every signed-in user (read-only for them, as noid's
    # published scenes; they save changes as their own copy).
    is_public = models.BooleanField(default=False, db_index=True)
    # Copies of document fields, for listing without loading documents.
    title = models.CharField(max_length=255, blank=True)
    version = models.CharField(max_length=100, blank=True)
    description = models.TextField(blank=True)
    previous_version = models.CharField(max_length=64, blank=True)
    next_version = models.CharField(max_length=64, blank=True)
    # The whole configuration document, results included (see the app's
    # docs/CONFIG_FORMAT.md).
    document = models.JSONField(default=dict)
    # Bumped on every save: a save based on an older revision is refused (409).
    revision = models.PositiveIntegerField(default=1)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-updated_at']
        verbose_name = 'LLM Agents configuration'

    def __str__(self):
        return f'{self.title} v{self.version}'
