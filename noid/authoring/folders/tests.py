import pytest
from accounts.models import Profile
from rest_framework.test import APIClient

from resources.models import Resource
from scenes.models import Scene

from .models import Folder, FolderEntry

API = '/noid/api'


def _user(django_user_model, name, role='author'):
    user = django_user_model.objects.create_user(
        username=name, password='x', email=f'{name}@example.org', first_name=name.title())
    Profile.objects.create(user=user, role=role)
    return user


def _client(user):
    client = APIClient()
    client.force_authenticate(user=user)
    return client


@pytest.fixture
def anna(db, django_user_model):
    return _user(django_user_model, 'anna')


@pytest.fixture
def bruno(db, django_user_model):
    return _user(django_user_model, 'bruno')


@pytest.fixture
def boss(db, django_user_model):
    return _user(django_user_model, 'boss', role='manager')


def _resource(user, slug, scene=None):
    return Resource.objects.create(
        slug=slug, extension='.txt', scope='scene' if scene else 'shared', scene=scene,
        display_name=f'{slug}.txt', storage_path=f'/nonexistent/{slug}.txt', created_by=user,
    )


def _mkdir(client, name, parent=None, space='mine'):
    resp = client.post(f'{API}/folders/', {'name': name, 'parent': parent, 'space': space},
                       format='json')
    assert resp.status_code == 201, resp.content
    return resp.json()


# ── folder tree ───────────────────────────────────────────────────────────────

def test_create_nested_folders_and_list_with_paths(anna):
    c = _client(anna)
    top = _mkdir(c, 'Projects')
    sub = _mkdir(c, 'Census', parent=top['id'])
    assert sub['path'] == ['Projects', 'Census']
    listed = {f['name']: f for f in c.get(f'{API}/folders/').json()}
    assert listed['Census']['parent'] == top['id']
    assert listed['Census']['space'] == 'mine'


def test_sibling_names_must_differ_also_at_root(anna):
    c = _client(anna)
    _mkdir(c, 'Same')
    resp = c.post(f'{API}/folders/', {'name': 'Same'}, format='json')
    assert resp.status_code == 400


def test_same_name_allowed_in_different_trees(anna, bruno):
    _mkdir(_client(anna), 'Drafts')
    _mkdir(_client(bruno), 'Drafts')


def test_folder_name_rejects_slash_and_blank(anna):
    c = _client(anna)
    assert c.post(f'{API}/folders/', {'name': 'a/b'}, format='json').status_code == 400
    assert c.post(f'{API}/folders/', {'name': '  '}, format='json').status_code == 400


def test_users_cannot_see_or_change_each_others_folders(anna, bruno):
    folder = _mkdir(_client(anna), 'Private')
    c = _client(bruno)
    assert c.get(f'{API}/folders/').json() == []
    assert c.patch(f'{API}/folders/{folder["id"]}/', {'name': 'x'}, format='json').status_code == 404
    assert c.delete(f'{API}/folders/{folder["id"]}/').status_code == 404
    resp = c.post(f'{API}/folders/', {'name': 'Mine', 'parent': folder['id']}, format='json')
    assert resp.status_code == 404


def test_move_folder_rejects_cycles(anna):
    c = _client(anna)
    a = _mkdir(c, 'A')
    b = _mkdir(c, 'B', parent=a['id'])
    resp = c.patch(f'{API}/folders/{a["id"]}/', {'parent': b['id']}, format='json')
    assert resp.status_code == 400
    resp = c.patch(f'{API}/folders/{b["id"]}/', {'parent': None, 'name': 'B2'}, format='json')
    assert resp.status_code == 200
    assert resp.json()['parent'] is None and resp.json()['name'] == 'B2'


def test_delete_folder_keeps_items_and_unfiles_them(anna):
    c = _client(anna)
    scene = Scene.objects.create(title='S', owner=anna)
    top = _mkdir(c, 'Top')
    sub = _mkdir(c, 'Sub', parent=top['id'])
    c.post(f'{API}/folders/place/', {'folder': sub['id'], 'scenes': [str(scene.pk)]}, format='json')
    assert c.delete(f'{API}/folders/{top["id"]}/').status_code == 204
    assert not Folder.objects.exists()
    assert not FolderEntry.objects.exists()
    assert Scene.objects.filter(pk=scene.pk).exists()


# ── filing and listing ───────────────────────────────────────────────────────

def test_place_scene_and_resource_then_list_folder(anna):
    c = _client(anna)
    scene = Scene.objects.create(title='Survey', owner=anna)
    res = _resource(anna, 'notes')
    folder = _mkdir(c, 'Survey project')
    resp = c.post(f'{API}/folders/place/', {
        'folder': folder['id'], 'scenes': [str(scene.pk)], 'resources': [str(res.pk)],
    }, format='json')
    assert resp.status_code == 200 and resp.json()['placed'] == 2

    data = c.get(f'{API}/folders/items/', {'folder': folder['id']}).json()
    assert [s['title'] for s in data['scenes']] == ['Survey']
    assert [r['slug'] for r in data['resources']] == ['notes']
    assert data['scenes'][0]['folder_path'] == ['Survey project']

    unfiled = c.get(f'{API}/folders/items/', {'folder': 'unfiled'}).json()
    assert unfiled['scenes'] == [] and unfiled['resources'] == []


def test_item_moves_between_folders_and_back_to_unfiled(anna):
    c = _client(anna)
    scene = Scene.objects.create(title='S', owner=anna)
    a, b = _mkdir(c, 'A'), _mkdir(c, 'B')
    c.post(f'{API}/folders/place/', {'folder': a['id'], 'scenes': [str(scene.pk)]}, format='json')
    c.post(f'{API}/folders/place/', {'folder': b['id'], 'scenes': [str(scene.pk)]}, format='json')
    assert FolderEntry.objects.get(scene=scene).folder_id.hex == b['id'].replace('-', '')
    c.post(f'{API}/folders/place/', {'folder': None, 'scenes': [str(scene.pk)]}, format='json')
    assert not FolderEntry.objects.filter(scene=scene).exists()


def test_author_cannot_file_someone_elses_private_scene(anna, bruno):
    private = Scene.objects.create(title='Bruno private', owner=bruno)
    public = Scene.objects.create(title='Bruno public', owner=bruno, is_public=True)
    c = _client(anna)
    folder = _mkdir(c, 'Inspiration')
    resp = c.post(f'{API}/folders/place/', {'folder': folder['id'], 'scenes': [str(private.pk)]},
                  format='json')
    assert resp.status_code == 403
    resp = c.post(f'{API}/folders/place/', {'folder': folder['id'], 'scenes': [str(public.pk)]},
                  format='json')
    assert resp.status_code == 200
    data = c.get(f'{API}/folders/items/', {'folder': folder['id']}).json()
    assert [s['title'] for s in data['scenes']] == ['Bruno public']


def test_my_items_hold_only_what_i_own_or_filed(anna, bruno):
    Scene.objects.create(title='Mine', owner=anna)
    Scene.objects.create(title='Theirs', owner=bruno)
    data = _client(anna).get(f'{API}/folders/items/').json()
    assert [s['title'] for s in data['scenes']] == ['Mine']


def test_new_scene_can_be_created_in_a_folder(anna):
    c = _client(anna)
    folder = _mkdir(c, 'Drafts')
    resp = c.post(f'{API}/scenes/', {'title': 'Fresh', 'spec': {}, 'folder': folder['id']},
                  format='json')
    assert resp.status_code == 201, resp.content
    entry = FolderEntry.objects.get(scene_id=resp.json()['id'])
    assert str(entry.folder_id) == folder['id'] and entry.owner == anna


# ── managed tree and management tool ─────────────────────────────────────────

def test_authors_cannot_use_managed_space(anna):
    c = _client(anna)
    assert c.get(f'{API}/folders/', {'space': 'managed'}).status_code == 403
    assert c.get(f'{API}/folders/items/', {'space': 'managed'}).status_code == 403
    assert c.post(f'{API}/folders/', {'name': 'X', 'space': 'managed'},
                  format='json').status_code == 403
    assert c.get(f'{API}/manage/authors/').status_code == 403


def test_manager_sees_everyones_items_and_files_them_independently(anna, bruno, boss):
    s_anna = Scene.objects.create(title='Anna scene', owner=anna)
    Scene.objects.create(title='Bruno scene', owner=bruno)
    r_bruno = _resource(bruno, 'bruno-data')

    # Anna files her own scene in her tree.
    ca = _client(anna)
    mine = _mkdir(ca, 'Anna folder')
    ca.post(f'{API}/folders/place/', {'folder': mine['id'], 'scenes': [str(s_anna.pk)]}, format='json')

    cm = _client(boss)
    everything = cm.get(f'{API}/folders/items/', {'space': 'managed'}).json()
    assert {s['title'] for s in everything['scenes']} == {'Anna scene', 'Bruno scene'}
    assert everything['scenes'][0]['owner_name']

    course = _mkdir(cm, 'Course 2026', space='managed')
    resp = cm.post(f'{API}/folders/place/', {
        'space': 'managed', 'folder': course['id'],
        'scenes': [str(s_anna.pk)], 'resources': [str(r_bruno.pk)],
    }, format='json')
    assert resp.status_code == 200

    # The managers' filing does not move Anna's own filing.
    assert FolderEntry.objects.get(scene=s_anna, owner=anna).folder.name == 'Anna folder'
    assert FolderEntry.objects.get(scene=s_anna, owner__isnull=True).folder.name == 'Course 2026'

    by_author = cm.get(f'{API}/folders/items/', {'space': 'managed', 'author': bruno.pk}).json()
    assert [s['title'] for s in by_author['scenes']] == ['Bruno scene']
    assert [r['slug'] for r in by_author['resources']] == ['bruno-data']

    unfiled = cm.get(f'{API}/folders/items/', {'space': 'managed', 'folder': 'unfiled'}).json()
    assert [s['title'] for s in unfiled['scenes']] == ['Bruno scene']


def test_managed_folders_are_shared_by_managers(boss, django_user_model):
    other = _user(django_user_model, 'boss2', role='manager')
    folder = _mkdir(_client(boss), 'Shared', space='managed')
    listed = _client(other).get(f'{API}/folders/', {'space': 'managed'}).json()
    assert [f['id'] for f in listed] == [folder['id']]
    # …and stay out of each manager's own tree.
    assert _client(other).get(f'{API}/folders/').json() == []


def test_manager_cannot_file_into_managed_folder_as_mine(boss):
    folder = _mkdir(_client(boss), 'Managed', space='managed')
    scene = Scene.objects.create(title='S', owner=boss)
    resp = _client(boss).post(f'{API}/folders/place/', {
        'space': 'mine', 'folder': folder['id'], 'scenes': [str(scene.pk)],
    }, format='json')
    assert resp.status_code == 400


def test_manage_authors_lists_users_with_work(anna, bruno, boss):
    Scene.objects.create(title='A', owner=anna)
    _resource(anna, 'a-data')
    rows = {r['email']: r for r in _client(boss).get(f'{API}/manage/authors/').json()}
    assert set(rows) == {'anna@example.org'}
    assert rows['anna@example.org']['scene_count'] == 1
    assert rows['anna@example.org']['resource_count'] == 1
