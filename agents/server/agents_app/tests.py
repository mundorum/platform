"""The /agents/ proxy: what is public, what needs sign-in, what is forwarded."""
import pytest
import requests
from django.contrib.auth.models import User
from rest_framework.authtoken.models import Token
from rest_framework.test import APIClient

from accounts.models import Profile


class FakeUpstream:
    def __init__(self, status=200, content_type='application/json', chunks=(b'{}',)):
        self.status_code = status
        self.headers = {'Content-Type': content_type}
        self.chunks = list(chunks)
        self.closed = False

    def iter_content(self, chunk_size=None):
        yield from self.chunks

    def close(self):
        self.closed = True


@pytest.fixture
def calls(monkeypatch, settings):
    """Record what reaches the agents container instead of calling it."""
    settings.AGENTS_URL = 'http://agents.test:7860'
    settings.AGENTS_API_KEY = 'service-key'

    class Calls(list):
        fake = None
    made = Calls()

    def fake_request(method, url, data=None, headers=None, **kwargs):
        made.append({'method': method, 'url': url, 'data': data, 'headers': headers or {}, **kwargs})
        upstream = made[-1]['upstream'] = FakeUpstream(**getattr(fake_request, 'reply', {}))
        return upstream

    monkeypatch.setattr(requests, 'request', fake_request)
    made.fake = fake_request
    return made


@pytest.fixture
def signed_in(db):
    user = User.objects.create_user(username='a@example.org', email='a@example.org')
    Profile.objects.create(user=user)
    c = APIClient()
    c.credentials(HTTP_AUTHORIZATION=f'Token {Token.objects.create(user=user).key}')
    return c


def test_page_and_static_files_are_public_and_carry_no_key(client, calls):
    for path in ['/agents/', '/agents/static/js/app.js', '/agents/platform', '/agents/health']:
        r = client.get(path)
        assert r.status_code == 200, path
        b''.join(r.streaming_content)
    assert [c['url'] for c in calls] == [
        'http://agents.test:7860/', 'http://agents.test:7860/static/js/app.js',
        'http://agents.test:7860/platform', 'http://agents.test:7860/health']
    assert all('Authorization' not in c['headers'] for c in calls)


@pytest.mark.django_db
@pytest.mark.parametrize('method,path', [('get', 'environment'), ('get', 'status'), ('post', 'execute'),
                                         ('post', 'execute/agent'), ('post', 'extract')])
def test_api_needs_sign_in(client, calls, method, path):
    r = getattr(client, method)(f'/agents/{path}')
    assert r.status_code == 401
    r = getattr(client, method)(f'/agents/{path}', HTTP_AUTHORIZATION='Token not-a-token')
    assert r.status_code == 401
    assert calls == []


def test_api_forwarded_with_service_key_body_and_query(signed_in, calls):
    r = signed_in.post('/agents/extract?name=case%20report.pdf', data=b'%PDF-1.4 ...', content_type='application/pdf')
    assert r.status_code == 200
    b''.join(r.streaming_content)
    call = calls[-1]
    assert call['method'] == 'POST'
    assert call['url'] == 'http://agents.test:7860/extract?name=case%20report.pdf'
    assert call['data'] == b'%PDF-1.4 ...'
    assert call['headers'] == {'Authorization': 'Bearer service-key', 'Content-Type': 'application/pdf'}
    assert call['stream'] is True
    assert call['upstream'].closed


def test_events_are_streamed_unbuffered(signed_in, calls):
    calls.fake.reply = {'content_type': 'text/event-stream', 'chunks': [b'data: {"type": "bus_init"}\n\n', b'data: {}\n\n']}
    r = signed_in.post('/agents/execute', data={'agents': []}, format='json')
    assert r.status_code == 200 and r.streaming
    assert r['Content-Type'] == 'text/event-stream'
    assert r['X-Accel-Buffering'] == 'no'
    assert b''.join(r.streaming_content) == b'data: {"type": "bus_init"}\n\ndata: {}\n\n'


def test_upstream_errors_pass_through(signed_in, calls):
    calls.fake.reply = {'status': 422, 'chunks': [b'{"detail": "Only PDF and TXT files can be used."}']}
    r = signed_in.post('/agents/extract?name=a.csv', data=b'a,b', content_type='text/csv')
    assert r.status_code == 422
    assert b'Only PDF' in b''.join(r.streaming_content)


@pytest.mark.django_db
def test_dot_segments_and_unknown_paths_are_refused(client, signed_in, calls):
    assert client.get('/agents/static/../environment').status_code == 404
    assert signed_in.get('/agents/docs').status_code == 404
    assert calls == []


def test_large_bodies_are_refused(signed_in, calls, settings):
    settings.AGENTS_MAX_BODY_BYTES = 10
    r = signed_in.post('/agents/extract?name=a.pdf', data=b'x' * 11, content_type='application/pdf')
    assert r.status_code == 413 and calls == []


def test_unreachable_service(signed_in, monkeypatch, settings):
    def down(*args, **kwargs):
        raise requests.ConnectionError('refused')
    monkeypatch.setattr(requests, 'request', down)
    r = signed_in.get('/agents/environment')
    assert r.status_code == 502


def test_only_get_head_post(client, calls):
    assert client.put('/agents/').status_code == 405
