"""Configuration storage for LLM Agents (/agents/api/configs/)."""
import pytest
from django.contrib.auth.models import User
from rest_framework.authtoken.models import Token
from rest_framework.test import APIClient

from accounts.models import Profile
from .models import AgentConfig

pytestmark = pytest.mark.django_db
API = '/agents/api/configs/'


def make_client(email, role='author'):
    user = User.objects.create_user(username=email, email=email, first_name=email.split('@')[0])
    Profile.objects.create(user=user, role=role)
    c = APIClient()
    c.credentials(HTTP_AUTHORIZATION=f'Token {Token.objects.create(user=user).key}')
    c.user = user
    return c


@pytest.fixture
def ann():
    return make_client('ann@example.org')


@pytest.fixture
def bob():
    return make_client('bob@example.org')


@pytest.fixture
def boss():
    return make_client('boss@example.org', role='manager')


def doc(config_id, **fields):
    return {'systemVersion': '2.0', 'id': config_id, 'title': 'Pipeline', 'version': '1.0', 'description': '',
            'previousVersion': None, 'nextVersion': None, 'createdAt': '2026-12-08T10:00:00Z',
            'updatedAt': '2026-12-08T10:00:00Z', 'stack': [[{'type': 'agent', 'kind': 'model'}]],
            'results': {'executionLog': 'ran', 'lastMessages': {}}, **fields}


def put(client, config_id, document, revision=None):
    return client.put(f'{API}{config_id}/', {'document': document, 'revision': revision}, format='json')


def test_sign_in_required(client):
    assert client.get(API).status_code == 401
    assert client.get(f'{API}a1/').status_code == 401
    assert client.put(f'{API}a1/', {}, format='json').status_code == 401


def test_create_list_get(ann):
    r = put(ann, 'a1', doc('a1', title='NER demo', description='d'))
    assert r.status_code == 201
    s = r.json()['config']
    assert (s['title'], s['version'], s['revision'], s['mine'], s['canEdit'], s['isPublic']) == ('NER demo', '1.0', 1, True, True, False)
    assert s['owner']['email'] == 'ann@example.org'
    assert [c['id'] for c in ann.get(API).json()['configs']] == ['a1']
    got = ann.get(f'{API}a1/').json()
    assert got['document']['results']['executionLog'] == 'ran' and got['config']['id'] == 'a1'


def test_private_configs_are_invisible_to_others(ann, bob):
    put(ann, 'a1', doc('a1'))
    assert bob.get(API).json()['configs'] == []
    assert bob.get(f'{API}a1/').status_code == 404
    assert bob.delete(f'{API}a1/').status_code == 404
    # the id is taken, without saying by what
    r = put(bob, 'a1', doc('a1', title='mine now'))
    assert r.status_code == 409 and 'config' not in r.json()
    assert AgentConfig.objects.get(pk='a1').title == 'Pipeline'


def test_shared_configs_are_read_only_for_others(ann, bob):
    put(ann, 'a1', doc('a1'))
    assert ann.post(f'{API}a1/share/', {'public': True}, format='json').json()['config']['isPublic'] is True
    s = bob.get(API).json()['configs'][0]
    assert (s['id'], s['mine'], s['canEdit'], s['owner']['email']) == ('a1', False, False, 'ann@example.org')
    assert bob.get(f'{API}a1/').status_code == 200
    r = put(bob, 'a1', doc('a1', title='changed'), revision=1)
    assert r.status_code == 403 and 'own copy' in r.json()['detail']
    assert bob.delete(f'{API}a1/').status_code == 403
    assert bob.post(f'{API}a1/share/', {'public': False}, format='json').status_code == 403
    # "Save as my copy": a new version of bob's own, linked to ann's
    r = put(bob, 'b1', doc('b1', version='1.1', previousVersion='a1'))
    assert r.status_code == 201 and r.json()['config']['previousVersion'] == 'a1'
    assert AgentConfig.objects.get(pk='a1').next_version == ''      # ann's row untouched
    # unsharing hides it again
    ann.post(f'{API}a1/share/', {'public': False}, format='json')
    assert [c['id'] for c in bob.get(API).json()['configs']] == ['b1']


def test_managers_may_change_shared_configs_only(ann, boss):
    put(ann, 'a1', doc('a1'))
    put(ann, 'a2', doc('a2'))
    ann.post(f'{API}a1/share/', {'public': True}, format='json')
    r = put(boss, 'a1', doc('a1', title='fixed by a manager'), revision=1)
    assert r.status_code == 200 and r.json()['config']['canEdit'] is True
    assert AgentConfig.objects.get(pk='a1').owner.email == 'ann@example.org'   # still ann's
    assert boss.get(f'{API}a2/').status_code == 404                           # private stays private
    assert boss.post(f'{API}a1/share/', {'public': False}, format='json').status_code == 200


def test_stale_revision_is_refused(ann):
    put(ann, 'a1', doc('a1'))
    assert put(ann, 'a1', doc('a1', title='tab 1'), revision=1).json()['config']['revision'] == 2
    r = put(ann, 'a1', doc('a1', title='tab 2'), revision=1)
    assert r.status_code == 409 and r.json()['config']['revision'] == 2 and r.json()['config']['title'] == 'tab 1'
    assert put(ann, 'a1', doc('a1', title='tab 2'), revision=2).status_code == 200


def test_delete_relinks_versions(ann):
    put(ann, 'v1', doc('v1', nextVersion='v2'))
    put(ann, 'v2', doc('v2', version='1.1', previousVersion='v1', nextVersion='v3'))
    put(ann, 'v3', doc('v3', version='1.2', previousVersion='v2'))
    assert ann.delete(f'{API}v2/').status_code == 204
    v1, v3 = AgentConfig.objects.get(pk='v1'), AgentConfig.objects.get(pk='v3')
    assert (v1.next_version, v1.document['nextVersion']) == ('v3', 'v3')
    assert (v3.previous_version, v3.document['previousVersion']) == ('v1', 'v1')
    assert v1.revision == 1 and v3.revision == 1      # link repair, not an edit
    assert ann.delete(f'{API}v3/').status_code == 204
    v1.refresh_from_db()
    assert v1.next_version == '' and v1.document['nextVersion'] is None


def test_invalid_bodies(ann, settings):
    assert put(ann, 'a1', doc('other')).status_code == 400                       # id mismatch
    assert put(ann, 'a1', {'id': 'a1'}).status_code == 400                       # no stack
    assert ann.put(f'{API}a1/', b'not json', content_type='application/json').status_code == 400
    assert ann.get(f'{API}bad%20id/').status_code == 404
    assert ann.post(f'{API}a1/share/', {'public': 'yes'}, format='json').status_code == 400
    settings.AGENTS_MAX_BODY_BYTES = 100
    assert put(ann, 'a1', doc('a1')).status_code == 413


def test_large_configurations_are_accepted(ann):
    """PDF documents make configurations larger than Django's 2.5 MB upload limit."""
    big = doc('a1', stack=[[{'type': 'datasource', 'kind': 'pdf', 'documents': [{'name': 'x.pdf', 'text': 'x' * 3_000_000}]}]])
    assert put(ann, 'a1', big).status_code == 201
    assert len(AgentConfig.objects.get(pk='a1').document['stack'][0][0]['documents'][0]['text']) == 3_000_000
