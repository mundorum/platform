import re
import uuid

from django.conf import settings
from django.db import models

# Hidden resources, as in Linux: a slug segment that starts with a dot hides
# the resource (`shared:.notes.txt`, `scene:.cache/run.csv`). Hidden is
# derived from the address, never stored, so a resource is hidden from its
# conception (an upload, a run output, an app write) with no extra control.
# Lists leave hidden resources out only when asked to (?hidden=false); the
# editor asks by default and offers "Show hidden".
HIDDEN_SLUG_REGEX = r'(^|/)\.'


def is_hidden_slug(slug: str) -> bool:
    return re.search(HIDDEN_SLUG_REGEX, slug or '') is not None


def filter_hidden(qs, hidden, prefix=''):
    """Keep hidden resources (True), visible ones (False) or both (None)."""
    if hidden is None:
        return qs
    lookup = {f'{prefix}slug__regex': HIDDEN_SLUG_REGEX}
    return qs.filter(**lookup) if hidden else qs.exclude(**lookup)


class Resource(models.Model):
    SCOPE_SHARED = 'shared'
    SCOPE_SCENE = 'scene'
    SCOPE_CHOICES = [('shared', 'Shared'), ('scene', 'Scene')]

    TYPE_PDF      = 'pdf'
    TYPE_IMAGE    = 'image'
    TYPE_CSV      = 'csv'
    TYPE_PYTHON   = 'python'
    TYPE_TEXT     = 'text'
    TYPE_HTML_APP = 'html_app'
    TYPE_OTHER    = 'other'
    TYPE_CHOICES = [
        ('pdf',      'PDF'),
        ('image',    'Image'),
        ('csv',      'CSV'),
        ('python',   'Python'),
        ('text',     'Text'),
        ('html_app', 'HTML App'),
        ('other',    'Other'),
    ]

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    # ── Address ──────────────────────────────────────────────────────────────
    # slug:      hierarchical label path chosen by the user, e.g. "datasets/census-2024"
    # extension: dot-prefixed file extension, e.g. ".csv"
    # address:   full namespace address used in scene properties: "{scope}:{slug}{ext}"
    slug        = models.CharField(max_length=300)
    slug_aliases = models.JSONField(
        default=list,
        help_text='Former slugs still accepted for reverse-lookup.',
    )
    extension   = models.CharField(max_length=20, blank=True)

    # ── Scope ─────────────────────────────────────────────────────────────────
    scope = models.CharField(max_length=10, choices=SCOPE_CHOICES, default=SCOPE_SHARED)
    scene = models.ForeignKey(
        'scenes.Scene',
        null=True, blank=True,
        on_delete=models.CASCADE,
        related_name='resources',
    )

    # ── Metadata ──────────────────────────────────────────────────────────────
    display_name  = models.CharField(max_length=200)
    description   = models.TextField(blank=True)
    resource_type = models.CharField(max_length=20, choices=TYPE_CHOICES, default=TYPE_OTHER)
    tags          = models.JSONField(default=list)
    mime_type     = models.CharField(max_length=100, blank=True)

    # ── Physical storage ──────────────────────────────────────────────────────
    # Absolute on-disk path.  Slug-based so it's human-readable on the filesystem.
    storage_path = models.CharField(max_length=500)
    size_bytes   = models.PositiveIntegerField(default=0)
    sha256       = models.CharField(max_length=64, blank=True)

    # ── Provenance ────────────────────────────────────────────────────────────
    # origin says how the current content of the file came to exist:
    #   upload     – uploaded by a user through the Resources panel
    #   scene_run  – written by a scene run (Play or Processing-Machine run)
    #   scene_app  – written by an embedded HTML app through NoidBridge
    #   discovered – found on disk by the post-run scan, not attributable
    #   unknown    – registered before provenance was recorded
    # source_scene / source_run point at the producer while it exists;
    # `provenance` keeps a snapshot that survives their deletion (see
    # resources/provenance.py for its keys) plus a short history of earlier
    # productions when a later run overwrote the file.
    ORIGIN_UPLOAD     = 'upload'
    ORIGIN_SCENE_RUN  = 'scene_run'
    ORIGIN_SCENE_APP  = 'scene_app'
    ORIGIN_DISCOVERED = 'discovered'
    ORIGIN_UNKNOWN    = 'unknown'
    ORIGIN_CHOICES = [
        ('upload',     'Uploaded'),
        ('scene_run',  'Produced by a scene run'),
        ('scene_app',  'Written by a scene app'),
        ('discovered', 'Discovered on disk'),
        ('unknown',    'Unknown'),
    ]

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True, on_delete=models.SET_NULL,
        related_name='resources',
    )
    origin = models.CharField(max_length=20, choices=ORIGIN_CHOICES, default=ORIGIN_UPLOAD)
    source_scene = models.ForeignKey(
        'scenes.Scene',
        null=True, blank=True,
        on_delete=models.SET_NULL,
        related_name='produced_resources',
    )
    source_run = models.ForeignKey(
        'scenes.SceneRun',
        null=True, blank=True,
        on_delete=models.SET_NULL,
        related_name='produced_resources',
    )
    provenance = models.JSONField(default=dict, blank=True)
    # NULL = current. Archiving only hides the resource from the default
    # lists; its address keeps resolving and scenes keep using it.
    archived_at = models.DateTimeField(null=True, blank=True, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    @property
    def is_hidden(self) -> bool:
        return is_hidden_slug(self.slug)

    class Meta:
        ordering = ['scope', 'slug']
        constraints = [
            # A slug must be unique among shared resources.
            models.UniqueConstraint(
                fields=['slug'],
                condition=models.Q(scope='shared'),
                name='resource_unique_shared_slug',
            ),
            # Within a scene, each slug must also be unique.
            models.UniqueConstraint(
                fields=['scene', 'slug'],
                condition=models.Q(scope='scene'),
                name='resource_unique_scene_slug',
            ),
        ]

    def __str__(self):
        return self.address

    @property
    def address(self) -> str:
        """Full namespace address for use in scene component properties."""
        return f'{self.scope}:{self.slug}{self.extension}'
