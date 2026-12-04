import os
import time
from datetime import timedelta

import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.utils import timezone
from rest_framework.test import APIClient

from folders.models import Folder, FolderEntry
from scenes.models import Scene, SceneRun

from .models import Resource
from .provenance import HISTORY_LIMIT, _spec_sha256, register_run_outputs
from .serializers import ResourceSerializer


@pytest.fixture
def user(db, django_user_model):
    return django_user_model.objects.create_user(
        username='maker', password='x', email='maker@example.org', first_name='Maker')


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


@pytest.fixture
def scene(user, dirs):
    _, packages = dirs
    s = Scene.objects.create(title='Producer', owner=user, spec={'title': 'Producer'})
    pkg = packages / str(s.pk)
    (pkg / 'data').mkdir(parents=True)
    s.package_dir = str(pkg)
    s.save()
    return s


def _run(scene, started_at=None):
    return SceneRun.objects.create(
        scene=scene, status=SceneRun.Status.DONE,
        started_at=started_at or timezone.now(), finished_at=timezone.now(),
    )


def _age(path, seconds=3600):
    past = time.time() - seconds
    os.utime(path, (past, past))


# ── uploads and app writes ───────────────────────────────────────────────────

def test_upload_records_origin_and_original_filename(client, dirs):
    resp = client.post('/noid/api/resources/', {
        'file': SimpleUploadedFile('Field Notes.txt', b'hello', content_type='text/plain'),
        'scope': 'shared',
    }, format='multipart')
    assert resp.status_code == 201, resp.content
    data = resp.json()
    assert data['origin'] == 'upload'
    assert data['provenance']['original_filename'] == 'Field Notes.txt'
    assert data['provenance']['user'] == 'Maker'
    assert data['created_by_name'] == 'Maker'


def test_upload_can_file_into_a_folder(client, user, dirs):
    folder = Folder.objects.create(owner=user, name='Inbox')
    resp = client.post('/noid/api/resources/', {
        'file': SimpleUploadedFile('a.txt', b'x', content_type='text/plain'),
        'scope': 'shared', 'folder': str(folder.pk),
    }, format='multipart')
    assert resp.status_code == 201, resp.content
    assert FolderEntry.objects.get(resource_id=resp.json()['id']).folder == folder


def test_write_csv_records_scene_app_provenance(client, scene):
    resp = client.post('/noid/api/resources/write_csv/', {
        'scope': 'scene', 'scene_id': str(scene.pk), 'name': 'answers',
        'columns': ['q', 'a'], 'rows': [['1', 'yes']],
        'app_address': 'scene:apps/quiz.html',
    }, format='json')
    assert resp.status_code == 200, resp.content
    r = Resource.objects.get(slug='answers')
    assert r.origin == Resource.ORIGIN_SCENE_APP
    assert r.source_scene == scene
    assert r.provenance['app_address'] == 'scene:apps/quiz.html'
    assert r.provenance['scene_title'] == 'Producer'


def test_write_csv_shared_scope_still_records_the_scene(client, scene):
    resp = client.post('/noid/api/resources/write_csv/', {
        'scope': 'shared', 'scene_id': str(scene.pk), 'name': 'tally',
        'columns': ['n'], 'rows': [['1']],
    }, format='json')
    assert resp.status_code == 200, resp.content
    r = Resource.objects.get(slug='tally')
    assert r.scene is None and r.scope == 'shared'
    assert r.source_scene == scene


# ── run outputs ──────────────────────────────────────────────────────────────

def test_run_output_is_attributed_to_scene_and_run(user, scene):
    run = _run(scene, started_at=timezone.now() - timedelta(seconds=1))
    open(scene.package_dir + '/data/result.txt', 'w').write('42')
    assert register_run_outputs(scene, user, run=run) == 1

    r = Resource.objects.get(slug='result')
    assert r.origin == Resource.ORIGIN_SCENE_RUN
    assert r.source_scene == scene and r.source_run == run
    assert r.provenance['run_id'] == str(run.pk)
    assert r.provenance['run_kind'] == 'managed'
    assert r.provenance['spec_sha256']


def test_files_older_than_the_run_are_discovered_not_attributed(user, scene, dirs):
    shared, _ = dirs
    old = shared / 'legacy.csv'
    old.write_text('a\n1\n')
    _age(old)
    run = _run(scene)
    register_run_outputs(scene, user, run=run)
    r = Resource.objects.get(slug='legacy')
    assert r.origin == Resource.ORIGIN_DISCOVERED
    assert r.source_scene is None and r.source_run is None


def test_overwritten_output_updates_provenance_and_keeps_history(user, scene):
    path = scene.package_dir + '/data/out.txt'
    open(path, 'w').write('first')
    first = _run(scene, started_at=timezone.now() - timedelta(seconds=1))
    register_run_outputs(scene, user, run=first)

    open(path, 'w').write('second, longer')
    second = _run(scene, started_at=timezone.now() - timedelta(seconds=1))
    assert register_run_outputs(scene, user, run=second) == 1

    r = Resource.objects.get(slug='out')
    assert r.source_run == second
    assert r.size_bytes == len('second, longer')
    assert [h['run_id'] for h in r.provenance['history']] == [str(first.pk)]


def test_unchanged_output_is_not_reattributed(user, scene):
    path = scene.package_dir + '/data/same.txt'
    open(path, 'w').write('same')
    first = _run(scene, started_at=timezone.now() - timedelta(seconds=1))
    register_run_outputs(scene, user, run=first)
    open(path, 'w').write('same')  # rewritten, same bytes
    second = _run(scene, started_at=timezone.now() - timedelta(seconds=1))
    assert register_run_outputs(scene, user, run=second) == 0
    assert Resource.objects.get(slug='same').source_run == first


def test_history_is_bounded(user, scene):
    path = scene.package_dir + '/data/busy.txt'
    for i in range(HISTORY_LIMIT + 3):
        open(path, 'w').write('x' * (i + 1))
        register_run_outputs(scene, user, run=_run(scene, timezone.now() - timedelta(seconds=1)))
    assert len(Resource.objects.get(slug='busy').provenance['history']) == HISTORY_LIMIT


def test_scratch_run_records_the_spec_that_ran(user, scene):
    run = SceneRun.objects.create(scene=None, scratch_title='Producer',
                                  status=SceneRun.Status.DONE,
                                  started_at=timezone.now() - timedelta(seconds=1))
    open(scene.package_dir + '/data/draft.txt', 'w').write('d')
    register_run_outputs(scene, user, run=run, spec={'title': 'unsaved edit'})
    r = Resource.objects.get(slug='draft')
    assert r.provenance['run_kind'] == 'scratch'
    assert r.source_scene == scene
    assert r.provenance['spec_sha256'] == _spec_sha256({'title': 'unsaved edit'})
    assert r.provenance['spec_sha256'] != _spec_sha256(scene.spec)


def test_run_outputs_are_filed_next_to_the_scene(user, scene, dirs):
    shared, _ = dirs
    folder = Folder.objects.create(owner=user, name='Survey')
    FolderEntry.objects.create(folder=folder, owner=user, scene=scene)
    run = _run(scene, started_at=timezone.now() - timedelta(seconds=1))
    (shared / 'summary.txt').write_text('s')
    register_run_outputs(scene, user, run=run)
    r = Resource.objects.get(slug='summary')
    assert FolderEntry.objects.get(resource=r, owner=user).folder == folder


def test_provenance_survives_scene_deletion(user, scene, dirs):
    shared, _ = dirs
    run = _run(scene, started_at=timezone.now() - timedelta(seconds=1))
    (shared / 'kept.txt').write_text('k')
    register_run_outputs(scene, user, run=run)
    scene.delete()
    r = Resource.objects.get(slug='kept')
    assert r.source_scene is None and r.source_run is None
    assert ResourceSerializer(r).data['source_scene_title'] == 'Producer'


def test_filter_resources_by_source_scene(client, user, scene):
    run = _run(scene, started_at=timezone.now() - timedelta(seconds=1))
    open(scene.package_dir + '/data/one.txt', 'w').write('1')
    register_run_outputs(scene, user, run=run)
    rows = client.get('/noid/api/resources/', {'source_scene': str(scene.pk)}).json()
    assert [r['slug'] for r in rows] == ['one']
    assert client.get('/noid/api/resources/', {'origin': 'upload'}).json() == []
