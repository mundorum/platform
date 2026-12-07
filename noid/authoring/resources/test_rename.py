"""Renaming resources: display name, and address (slug) with the file moving."""
from pathlib import Path

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from rest_framework.test import APIClient

from scenes.models import Scene

from .models import Resource

API = '/noid/api'


@pytest.fixture
def user(db, django_user_model):
    return django_user_model.objects.create_user(username='ren', password='x', email='ren@example.org')


@pytest.fixture
def client(user):
    c = APIClient()
    c.force_authenticate(user=user)
    return c


@pytest.fixture
def dirs(settings, tmp_path):
    shared = tmp_path / 'shared'
    packages = tmp_path / 'packages'
    shared.mkdir()
    packages.mkdir()
    settings.SHARED_RESOURCES_DIR = str(shared)
    settings.SCENE_PACKAGES_DIR = str(packages)
    return shared, packages


def _upload(client, filename, content=b'a,b\n1,2\n', **extra):
    resp = client.post(f'{API}/resources/', {
        'file': SimpleUploadedFile(filename, content, content_type='text/csv'),
        'scope': 'shared', **extra,
    }, format='multipart')
    assert resp.status_code == 201, resp.content
    return resp.json()


def _rename(client, rid, **body):
    return client.post(f'{API}/resources/{rid}/rename/', body, format='json')


def test_rename_display_name_only_keeps_the_file(client, dirs):
    shared, _ = dirs
    r = _upload(client, 'data.csv', slug='data')
    resp = _rename(client, r['id'], display_name='  Census 2024  ')
    assert resp.status_code == 200, resp.content
    data = resp.json()
    assert data['display_name'] == 'Census 2024'
    assert data['address'] == 'shared:data.csv'
    assert (shared / 'data.csv').exists()
    assert data['slug_aliases'] == []


def test_rename_slug_moves_the_file_and_keeps_an_alias(client, dirs):
    shared, _ = dirs
    r = _upload(client, 'data.csv', slug='old/deep/data')
    resp = _rename(client, r['id'], slug='New Place/Data_2024')
    assert resp.status_code == 200, resp.content
    data = resp.json()
    assert data['address'] == 'shared:new-place/data-2024.csv'
    assert data['slug_aliases'] == ['old/deep/data']
    new_file = shared / 'new-place' / 'data-2024.csv'
    assert new_file.read_bytes() == b'a,b\n1,2\n'
    assert Resource.objects.get(pk=r['id']).storage_path == str(new_file)
    # The emptied old directories are pruned, the root is kept.
    assert not (shared / 'old').exists() and shared.is_dir()
    # The former address still reads.
    old = client.get(f'{API}/resources/read/', {'address': 'shared:old/deep/data.csv'})
    assert old.status_code == 200 and old.json()['content'] == 'a,b\n1,2\n'


def test_rename_back_drops_the_alias(client, dirs):
    r = _upload(client, 'data.csv', slug='first')
    _rename(client, r['id'], slug='second')
    data = _rename(client, r['id'], slug='first').json()
    assert data['slug'] == 'first' and data['slug_aliases'] == ['second']


def test_rename_to_a_dot_name_hides_the_resource(client, dirs):
    r = _upload(client, 'data.csv', slug='data')
    data = _rename(client, r['id'], slug='.data').json()
    assert data['hidden'] and data['address'] == 'shared:.data.csv'


@pytest.mark.parametrize('body', [{'slug': '../..'}, {'slug': '  '}, {'display_name': ' '}])
def test_rename_rejects_empty_names(client, dirs, body):
    r = _upload(client, 'data.csv', slug='data')
    assert _rename(client, r['id'], **body).status_code == 400


def test_rename_refuses_a_taken_address(client, dirs):
    shared, _ = dirs
    a = _upload(client, 'a.csv', slug='a')
    _upload(client, 'b.csv', slug='b')
    resp = _rename(client, a['id'], slug='b')
    assert resp.status_code == 409
    assert (shared / 'a.csv').exists()
    assert Resource.objects.get(pk=a['id']).slug == 'a'


def test_rename_refuses_an_unregistered_file_in_the_way(client, dirs):
    shared, _ = dirs
    a = _upload(client, 'a.csv', slug='a')
    (shared / 'b.csv').write_text('run output')
    assert _rename(client, a['id'], slug='b').status_code == 409
    assert (shared / 'b.csv').read_text() == 'run output'


def test_rename_warns_about_scenes_using_the_address(client, dirs, user):
    shared, _ = dirs
    r = _upload(client, 'data.csv', slug='data')
    scene = Scene.objects.create(
        title='Uses it', owner=user,
        spec={'components': [{'id': 'r', 'properties': {'file': 'shared:data.csv'}}]})
    resp = _rename(client, r['id'], slug='renamed')
    assert resp.status_code == 409
    assert resp.json()['used_by'] == [{'id': str(scene.id), 'title': 'Uses it'}]
    assert (shared / 'data.csv').exists()
    # A display-name change does not touch the address: no warning.
    assert _rename(client, r['id'], display_name='Data').status_code == 200
    forced = _rename(client, r['id'], slug='renamed', force=True)
    assert forced.status_code == 200 and forced.json()['address'] == 'shared:renamed.csv'


def test_rename_scene_resource_moves_inside_the_package(client, dirs, user):
    _, packages = dirs
    scene = Scene.objects.create(title='S', owner=user, spec={})
    r = _upload(client, 'out.csv', slug='out', scope='scene', scene_id=str(scene.id))
    data = _rename(client, r['id'], slug='results/out').json()
    assert data['address'] == 'scene:results/out.csv'
    assert (packages / str(scene.id) / 'data' / 'results' / 'out.csv').exists()
    assert not (packages / str(scene.id) / 'data' / 'out.csv').exists()


def test_only_the_owner_renames(client, dirs, django_user_model):
    r = _upload(client, 'data.csv', slug='data')
    other = APIClient()
    other.force_authenticate(django_user_model.objects.create_user(username='o', password='x'))
    assert _rename(other, r['id'], display_name='Mine now').status_code == 403
    assert Resource.objects.get(pk=r['id']).display_name == 'data.csv'


def test_patch_cannot_change_the_address(client, dirs):
    shared, _ = dirs
    r = _upload(client, 'data.csv', slug='data')
    resp = client.patch(f'{API}/resources/{r["id"]}/', {'slug': 'elsewhere', 'extension': '.txt'},
                        format='json')
    assert resp.status_code == 200
    assert resp.json()['address'] == 'shared:data.csv'
    assert Path(Resource.objects.get(pk=r['id']).storage_path) == shared / 'data.csv'
