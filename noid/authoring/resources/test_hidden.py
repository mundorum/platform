"""Hidden resources: a slug segment starting with a dot hides the resource."""
from datetime import timedelta
from pathlib import Path

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.utils import timezone
from rest_framework.test import APIClient

from folders.models import Folder, FolderEntry
from scenes.models import Scene, SceneRun

from .models import Resource, is_hidden_slug
from .provenance import normalize_slug, register_run_outputs

API = '/noid/api'


@pytest.fixture
def user(db, django_user_model):
    return django_user_model.objects.create_user(username='hid', password='x', email='hid@example.org')


@pytest.fixture
def client(user):
    c = APIClient()
    c.force_authenticate(user=user)
    return c


@pytest.fixture
def shared(settings, tmp_path):
    root = tmp_path / 'shared'
    root.mkdir()
    settings.SHARED_RESOURCES_DIR = str(root)
    settings.SCENE_PACKAGES_DIR = str(tmp_path / 'packages')
    return root


def _upload(client, filename, **extra):
    resp = client.post(f'{API}/resources/', {
        'file': SimpleUploadedFile(filename, b'x', content_type='text/plain'),
        'scope': 'shared', **extra,
    }, format='multipart')
    assert resp.status_code == 201, resp.content
    return resp.json()


def _slugs(client, **q):
    return sorted(r['slug'] for r in client.get(f'{API}/resources/', q).json())


@pytest.mark.parametrize('raw, slug', [
    ('.Notes', '.notes'),
    ('data/.Cache Dir/run', 'data/.cache-dir/run'),
    ('../escape', 'escape'),
    ('a/./b', 'a/b'),
    ('...', ''),
    ('v1.2', 'v12'),
])
def test_normalize_slug_keeps_leading_dots_only(raw, slug):
    assert normalize_slug(raw) == slug


def test_hidden_rule():
    assert is_hidden_slug('.notes') and is_hidden_slug('data/.cache/run')
    assert not is_hidden_slug('notes') and not is_hidden_slug('data/run')


def test_upload_dot_file_is_hidden(client, shared):
    data = _upload(client, '.secret.csv')
    assert data['slug'] == '.secret' and data['extension'] == '.csv'
    assert data['address'] == 'shared:.secret.csv' and data['hidden'] is True
    assert (shared / '.secret.csv').exists()


def test_dot_file_without_extension(client, shared):
    data = _upload(client, '.env')
    assert data['slug'] == '.env' and data['extension'] == '' and data['hidden']
    resp = client.get(f'{API}/resources/read/', {'address': 'shared:.env'})
    assert resp.status_code == 200 and resp.json()['content'] == 'x'


def test_slug_given_at_upload_decides(client, shared):
    assert _upload(client, 'run.txt', slug='cache/.run')['hidden'] is True
    assert _upload(client, '.plain.txt', slug='plain')['hidden'] is False


def test_lists_filter_hidden(client, shared):
    _upload(client, 'visible.txt')
    _upload(client, '.hidden.txt')
    _upload(client, 'run.txt', slug='.cache/run')
    assert _slugs(client) == ['.cache/run', '.hidden', 'visible']
    assert _slugs(client, hidden='false') == ['visible']
    assert _slugs(client, hidden='true') == ['.cache/run', '.hidden']
    assert client.get(f'{API}/resources/', {'hidden': 'maybe'}).status_code == 400


def test_read_hidden_by_address(client, shared):
    _upload(client, '.notes.txt')
    resp = client.get(f'{API}/resources/read/', {'address': 'shared:.notes.txt'})
    assert resp.status_code == 200 and resp.json()['content'] == 'x'


def test_write_csv_can_create_hidden_resource(client, shared):
    body = {'scope': 'shared', 'columns': ['a'], 'rows': [['1']]}
    resp = client.post(f'{API}/resources/write_csv/', {**body, 'name': '.answers'}, format='json')
    assert resp.status_code == 200, resp.content
    assert Resource.objects.get(slug='.answers').is_hidden
    assert (shared / '.answers.csv').exists()
    for bad in ('..answers', 'a.b', '.', '.a/b'):
        resp = client.post(f'{API}/resources/write_csv/', {**body, 'name': bad}, format='json')
        assert resp.status_code == 400, bad


def test_run_outputs_keep_dots(user, shared):
    scene = Scene.objects.create(title='S', owner=user)
    data_dir = Path(shared).parent / 'packages' / str(scene.pk) / 'data'
    (data_dir / '.cache').mkdir(parents=True)
    scene.package_dir = str(data_dir.parent)
    scene.save()
    run = SceneRun.objects.create(scene=scene, status='done',
                                  started_at=timezone.now() - timedelta(seconds=1))
    (data_dir / '.cache' / 'tmp.txt').write_text('t')
    (data_dir / '.env').write_text('e')
    (data_dir / 'out.txt').write_text('o')
    register_run_outputs(scene, user, run=run)
    rows = {r.slug: r for r in Resource.objects.all()}
    assert set(rows) == {'.cache/tmp', '.env', 'out'}
    assert rows['.env'].extension == '' and rows['.env'].is_hidden
    assert rows['.cache/tmp'].is_hidden and not rows['out'].is_hidden


def test_folder_items_and_counts_follow_hidden(client, user, shared):
    seen = Resource.objects.get(pk=_upload(client, 'seen.txt')['id'])
    secret = Resource.objects.get(pk=_upload(client, '.secret.txt')['id'])
    scene = Scene.objects.create(title='S', owner=user)
    folder = Folder.objects.create(owner=user, name='F')
    for item in (seen, secret):
        FolderEntry.objects.create(folder=folder, owner=user, resource=item)
    FolderEntry.objects.create(folder=folder, owner=user, scene=scene)

    def listing(**q):
        data = client.get(f'{API}/folders/items/', {'folder': str(folder.pk), **q}).json()
        return [s['title'] for s in data['scenes']], [r['slug'] for r in data['resources']]

    assert listing() == (['S'], ['.secret', 'seen'])  # newest first
    assert listing(hidden='false') == (['S'], ['seen'])
    assert listing(hidden='true') == ([], ['.secret'])

    def count(**q):
        return client.get(f'{API}/folders/', q).json()[0]['count']

    assert count() == 3
    assert count(hidden='false') == 2
    assert count(hidden='false', kind='resource') == 1
    assert count(hidden='true') == 1
