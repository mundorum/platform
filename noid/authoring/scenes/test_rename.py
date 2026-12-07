"""Renaming scenes: the title changes in the record, the spec and scene.json."""
import json
from pathlib import Path

import pytest
from rest_framework.test import APIClient

from .models import Scene

API = '/noid/api'


@pytest.fixture
def user(db, django_user_model):
    return django_user_model.objects.create_user(username='sren', password='x', email='sren@example.org')


@pytest.fixture
def client(user):
    c = APIClient()
    c.force_authenticate(user=user)
    return c


@pytest.fixture
def packages(settings, tmp_path):
    settings.SCENE_PACKAGES_DIR = str(tmp_path / 'packages')
    return tmp_path / 'packages'


def test_owner_renames_a_scene(client, user, packages):
    scene = Scene.objects.create(title='Old', owner=user, spec={'title': 'Old', 'components': []})
    resp = client.post(f'{API}/scenes/{scene.id}/rename/', {'title': '  New title '}, format='json')
    assert resp.status_code == 200, resp.content
    assert resp.json()['title'] == 'New title'
    scene.refresh_from_db()
    assert scene.title == 'New title' and scene.spec['title'] == 'New title'
    on_disk = json.loads((Path(scene.package_dir) / 'scene.json').read_text())
    assert on_disk == {'title': 'New title', 'components': []}


def test_rename_needs_a_title(client, user, packages):
    scene = Scene.objects.create(title='Old', owner=user, spec={})
    assert client.post(f'{API}/scenes/{scene.id}/rename/', {'title': ' '}, format='json').status_code == 400
    scene.refresh_from_db()
    assert scene.title == 'Old'


def test_only_the_owner_renames(user, packages, django_user_model):
    scene = Scene.objects.create(title='Old', owner=user, spec={})
    other = APIClient()
    other.force_authenticate(django_user_model.objects.create_user(username='o2', password='x'))
    resp = other.post(f'{API}/scenes/{scene.id}/rename/', {'title': 'Taken'}, format='json')
    assert resp.status_code == 403
    scene.refresh_from_db()
    assert scene.title == 'Old'
