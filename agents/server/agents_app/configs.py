"""
Configuration storage API for LLM Agents, at /agents/api/configs/.

Served by this server (the agents container has no database). Every call
needs the shared sign-in. Visibility and rights follow noid's scenes, with
changes limited to their owner:

- a user sees their own configurations and every shared one (is_public);
- the owner, or a manager for a shared configuration, may save, delete and
  share or unshare it; everyone else saves a copy of their own (a new
  version linked to it), which is the app's "Save as my copy".

GET    api/configs/              {configs: [summary]}
GET    api/configs/<id>/         {config: summary, document}
PUT    api/configs/<id>/         {document, revision}: create, or update when
                                 `revision` is the stored one (else 409 with
                                 the stored summary) → {config: summary}
DELETE api/configs/<id>/         relinks the neighbouring versions → 204
POST   api/configs/<id>/share/   {public: bool} → {config: summary}
"""
import json
import re

from django.conf import settings
from django.db import transaction
from django.db.models import Q
from django.http import HttpResponse, JsonResponse
from django.views.decorators.csrf import csrf_exempt
from rest_framework.authentication import TokenAuthentication
from rest_framework.exceptions import AuthenticationFailed

from .models import AgentConfig

ID_RE = re.compile(r'^[A-Za-z0-9_-]{1,64}$')


def _user(request):
    try:
        result = TokenAuthentication().authenticate(request)
    except AuthenticationFailed:
        return None
    return result[0] if result else None


def _is_manager(user):
    return getattr(getattr(user, 'profile', None), 'role', None) == 'manager'


def can_edit(user, config):
    if config.owner_id is not None and config.owner_id == user.id:
        return True
    return config.is_public and _is_manager(user)


def visible(user):
    return AgentConfig.objects.filter(Q(owner=user) | Q(is_public=True)).select_related('owner')


def summary(user, config):
    owner = config.owner
    return {
        'id': config.id,
        'title': config.title,
        'version': config.version,
        'description': config.description,
        'previousVersion': config.previous_version or None,
        'nextVersion': config.next_version or None,
        'createdAt': config.document.get('createdAt') or config.created_at.isoformat(),
        'updatedAt': config.updated_at.isoformat(),
        'owner': {'name': owner.get_full_name() or owner.email, 'email': owner.email} if owner else None,
        'isPublic': config.is_public,
        'mine': config.owner_id is not None and config.owner_id == user.id,
        'canEdit': can_edit(user, config),
        'revision': config.revision,
    }


def _error(message, status):
    return JsonResponse({'detail': message}, status=status)


def _read_json(request):
    """The request's JSON body, read directly: DATA_UPLOAD_MAX_MEMORY_SIZE
    (2.5 MB) is smaller than a configuration with PDF documents."""
    length = int(request.META.get('CONTENT_LENGTH') or 0)
    if length > settings.AGENTS_MAX_BODY_BYTES:
        raise ValueError('The configuration is too large.')
    try:
        return json.loads(request.read() or b'{}')
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError('The request is not valid JSON.') from exc


def _signed_in(view):
    def wrapper(request, *args, **kwargs):
        user = _user(request)
        if user is None:
            return _error('Authentication credentials were not provided.', 401)
        return view(request, user, *args, **kwargs)
    return csrf_exempt(wrapper)


def _apply_document(config, document):
    text = lambda key: str(document.get(key) or '')
    config.document = document
    config.title = text('title')[:255]
    config.version = text('version')[:100]
    config.description = text('description')
    config.previous_version = text('previousVersion')[:64]
    config.next_version = text('nextVersion')[:64]


@_signed_in
def config_list(request, user):
    if request.method != 'GET':
        return _error('Method not allowed.', 405)
    return JsonResponse({'configs': [summary(user, c) for c in visible(user)]})


@_signed_in
def config_detail(request, user, config_id):
    if not ID_RE.match(config_id):
        return _error('Not found.', 404)
    if request.method == 'GET':
        config = visible(user).filter(pk=config_id).first()
        if config is None:
            return _error('Not found.', 404)
        return JsonResponse({'config': summary(user, config), 'document': config.document})
    if request.method == 'PUT':
        return _save(request, user, config_id)
    if request.method == 'DELETE':
        return _delete(user, config_id)
    return _error('Method not allowed.', 405)


def _save(request, user, config_id):
    try:
        body = _read_json(request)
    except ValueError as exc:
        return _error(str(exc), 413 if 'large' in str(exc) else 400)
    document = body.get('document') if isinstance(body, dict) else None
    if not isinstance(document, dict) or document.get('id') != config_id or not isinstance(document.get('stack'), list):
        return _error('The body must be {document, revision}, with a configuration whose id is this one.', 400)
    revision = body.get('revision')
    with transaction.atomic():
        config = AgentConfig.objects.select_for_update(of=('self',)).select_related('owner').filter(pk=config_id).first()
        if config is None:
            config = AgentConfig(id=config_id, owner=user)
            _apply_document(config, document)
            config.save()
            return JsonResponse({'config': summary(user, config)}, status=201)
        if not can_edit(user, config):
            # Someone else's: say so without revealing a private one.
            if config.is_public:
                return _error('This configuration belongs to someone else: save it as your own copy.', 403)
            return _error('This configuration id is already in use.', 409)
        if revision != config.revision:
            return JsonResponse({'detail': 'This configuration was changed elsewhere since it was opened.',
                                 'config': summary(user, config)}, status=409)
        _apply_document(config, document)
        config.revision += 1
        config.save()
    return JsonResponse({'config': summary(user, config)})


def _delete(user, config_id):
    with transaction.atomic():
        config = visible(user).select_for_update(of=('self',)).filter(pk=config_id).first()
        if config is None:
            return _error('Not found.', 404)
        if not can_edit(user, config):
            return _error('Only its owner or a manager can delete this configuration.', 403)
        prev_id, next_id = config.previous_version, config.next_version
        config.delete()
        # Stitch the neighbours together, as the app does in local storage.
        # A link repair, not an edit: their revision stays, so an open copy
        # can still be saved.
        for neighbour_id, field, key, value in (
                (prev_id, 'next_version', 'nextVersion', next_id),
                (next_id, 'previous_version', 'previousVersion', prev_id)):
            neighbour = AgentConfig.objects.select_for_update().filter(pk=neighbour_id).first() if neighbour_id else None
            if neighbour is not None and getattr(neighbour, field) == config_id:
                setattr(neighbour, field, value)
                neighbour.document = {**neighbour.document, key: value or None}
                neighbour.save(update_fields=[field, 'document', 'updated_at'])
    return HttpResponse(status=204)


@_signed_in
def config_share(request, user, config_id):
    if request.method != 'POST':
        return _error('Method not allowed.', 405)
    try:
        body = _read_json(request)
    except ValueError as exc:
        return _error(str(exc), 400)
    if not isinstance(body, dict) or not isinstance(body.get('public'), bool):
        return _error('The body must be {public: true|false}.', 400)
    config = visible(user).filter(pk=config_id).first()
    if config is None:
        return _error('Not found.', 404)
    if not can_edit(user, config):
        return _error('Only its owner or a manager can share or unshare this configuration.', 403)
    config.is_public = body['public']
    config.save(update_fields=['is_public', 'updated_at'])
    return JsonResponse({'config': summary(user, config)})
