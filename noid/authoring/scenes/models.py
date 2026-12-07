import uuid

from django.conf import settings
from django.db import models


class Scene(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    title = models.CharField(max_length=255, default='Untitled Scene')
    spec = models.JSONField(default=dict)
    layout = models.JSONField(default=dict)
    package_dir = models.CharField(max_length=500, blank=True)
    owner = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True, blank=True,
        on_delete=models.SET_NULL,
        related_name='scenes',
    )
    is_public = models.BooleanField(default=False)
    # NULL = current. Archiving only hides the scene from the default lists;
    # an archived scene opens, saves, runs and plays like any other.
    archived_at = models.DateTimeField(null=True, blank=True, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-updated_at']

    def __str__(self):
        return f'{self.title} ({self.id})'

    @property
    def is_archived(self) -> bool:
        return self.archived_at is not None

    def rename(self, title) -> None:
        """Set the title in the record and in the spec, which the editor
        reads first; the caller rewrites scene.json."""
        title = str(title or '').strip()
        if not title:
            raise ValueError('The title cannot be empty.')
        if len(title) > self._meta.get_field('title').max_length:
            raise ValueError('The title is too long.')
        self.title = title
        fields = ['title', 'updated_at']
        if isinstance(self.spec, dict):
            self.spec['title'] = title
            fields.append('spec')
        self.save(update_fields=fields)


class SceneRun(models.Model):
    class Status(models.TextChoices):
        PENDING     = 'pending',     'Pending'
        RUNNING     = 'running',     'Running'
        DONE        = 'done',        'Done'
        FAILED      = 'failed',      'Failed'
        INTERRUPTED = 'interrupted', 'Interrupted'

    id          = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    # run_id is sent to the Processing Machine so it can be addressed for cancel.
    # Stored separately from id so the PK is never exposed in the Processing API.
    run_id      = models.UUIDField(default=uuid.uuid4, editable=False, db_index=True)
    # scene is null for scratch runs started from the editor Play button.
    scene       = models.ForeignKey(
        Scene, on_delete=models.CASCADE,
        null=True, blank=True, related_name='runs',
    )
    # Title stored inline so scratch runs (scene=null) still have a label.
    scratch_title = models.CharField(max_length=255, blank=True, default='')
    status      = models.CharField(max_length=20, choices=Status.choices, default=Status.PENDING)
    output      = models.TextField(blank=True)
    returncode  = models.IntegerField(null=True, blank=True)
    started_at  = models.DateTimeField(null=True, blank=True)
    finished_at = models.DateTimeField(null=True, blank=True)
    dismissed_at = models.DateTimeField(null=True, blank=True)
    created_at  = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']

    def __str__(self):
        label = self.scene_id or self.scratch_title or '(scratch)'
        return f'Run {self.id} — {label} [{self.status}]'
