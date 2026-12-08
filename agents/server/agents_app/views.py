"""
LLM Agents at /agents/.

The app itself is the git submodule agents/app (the "Pub/Sub Multi-Agent
System", a FastAPI server that also runs standalone as a HuggingFace Space).
Here it runs in its own container (`agents` in docker-compose.yml), reachable
only from this server. This view passes /agents/<path> through to it:

- the page, its static files, `platform` (says the page must sign in) and
  `health` are public: they hold no data and call no model;
- the API (`environment`, `status`, `execute`, `execute/agent`, `extract`)
  needs a signed-in user (the shared DRF token, as for noid and vp) and is
  forwarded with the service key the container requires (AGENTS_API_KEY).

Responses are streamed, so the server-sent events of a run reach the browser
as they happen. Like noid's scene runs, a run holds one gunicorn worker while
it streams (see WEB_CONCURRENCY in server/Dockerfile).
"""
import logging

import requests
from django.conf import settings
from django.http import HttpResponseNotAllowed, JsonResponse, StreamingHttpResponse
from django.views.decorators.csrf import csrf_exempt
from rest_framework.authentication import TokenAuthentication
from rest_framework.exceptions import AuthenticationFailed

log = logging.getLogger('agents')

PUBLIC_PATHS = {'', 'platform', 'health'}
PUBLIC_PREFIX = 'static/'
API_PATHS = {'environment', 'status', 'execute', 'execute/agent', 'extract'}
COPIED_HEADERS = ('Content-Type', 'Cache-Control', 'Last-Modified', 'ETag')


def _signed_in_user(request):
    try:
        result = TokenAuthentication().authenticate(request)
    except AuthenticationFailed:
        return None
    return result[0] if result else None


def _closing(upstream):
    """Stream the upstream body and always release its connection."""
    try:
        yield from upstream.iter_content(chunk_size=None)
    finally:
        upstream.close()


@csrf_exempt   # token auth, no session cookie
def proxy(request, path=''):
    if request.method not in ('GET', 'HEAD', 'POST'):
        return HttpResponseNotAllowed(['GET', 'HEAD', 'POST'])
    # No dot segments: "static/../execute" must not reach the API as public.
    if any(part in ('.', '..') for part in path.split('/')):
        return JsonResponse({'detail': 'Not found.'}, status=404)

    is_public = path in PUBLIC_PATHS or path.startswith(PUBLIC_PREFIX)
    headers = {}
    if not is_public:
        if path not in API_PATHS:
            return JsonResponse({'detail': 'Not found.'}, status=404)
        user = _signed_in_user(request)
        if user is None:
            return JsonResponse({'detail': 'Authentication credentials were not provided.'}, status=401)
        # Public paths never carry the key, so nothing they reach can use it.
        headers['Authorization'] = f'Bearer {settings.AGENTS_API_KEY}'

    body = None
    if request.method == 'POST':
        length = int(request.META.get('CONTENT_LENGTH') or 0)
        if length > settings.AGENTS_MAX_BODY_BYTES:
            return JsonResponse({'detail': 'The request is too large.'}, status=413)
        # request.read(), not request.body: DATA_UPLOAD_MAX_MEMORY_SIZE
        # (2.5 MB) is smaller than a PDF the app accepts (20 MB).
        body = request.read()
        if request.META.get('CONTENT_TYPE'):
            headers['Content-Type'] = request.META['CONTENT_TYPE']

    url = f"{settings.AGENTS_URL.rstrip('/')}/{path}"
    if request.META.get('QUERY_STRING'):
        url += '?' + request.META['QUERY_STRING']
    try:
        # No read timeout: a run streams for as long as its agents take
        # (gunicorn's --timeout is the ceiling).
        upstream = requests.request(request.method, url, data=body, headers=headers,
                                    stream=True, timeout=(10, None))
    except requests.RequestException as exc:
        log.warning('agents service unreachable at %s: %s', settings.AGENTS_URL, exc)
        return JsonResponse({'detail': 'The LLM Agents service is not reachable.'}, status=502)

    response = StreamingHttpResponse(_closing(upstream), status=upstream.status_code)
    for name in COPIED_HEADERS:
        if name in upstream.headers:
            response[name] = upstream.headers[name]
    if upstream.headers.get('Content-Type', '').startswith('text/event-stream'):
        response['Cache-Control'] = 'no-cache'
        response['X-Accel-Buffering'] = 'no'   # reverse proxies: don't buffer the events
    return response
