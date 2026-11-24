from test_studio_story import env, project_for
from test_studio_iteration_v12 import upload
from studio_accounts import COOKIE
from studio_operations import create_software_admin
from fastapi.testclient import TestClient


def test_stale_canvas_cannot_overwrite_and_revision_recovers_as_copy(env):
    owner, other, studio, _ = env
    _, project = project_for(owner)
    files = owner.get('/gateway/api/h3-canvas').json()
    body = files['files']['canvas']
    original_title = body['projects'][0]['title']
    headers = {'X-LichTV-Canvas-Revision': files['canvas_revision']}
    body['projects'][0]['title'] = 'new cloud title'
    saved = owner.put('/gateway/api/h3-canvas/canvas', json=body, headers=headers)
    assert saved.status_code == 200
    body['projects'][0]['title'] = 'stale tab'
    assert owner.put('/gateway/api/h3-canvas/canvas', json=body, headers=headers).status_code == 409
    version = owner.get('/canvas/versions').json()['items'][0]
    restore = {'version_id': version['id'], 'project_id': project['id']}
    assert other.post('/canvas/restore-copy', json=restore).status_code == 404
    restored = owner.post('/canvas/restore-copy', json=restore)
    assert restored.status_code == 200, restored.text
    assert restored.json()['project']['title'].startswith(original_title)
    assert restored.json()['project']['id'] != project['id']
    projects = owner.get('/gateway/api/h3-canvas').json()['files']['canvas']['projects']
    assert next(p for p in projects if p['id'] == project['id'])['title'] == 'new cloud title'


def test_native_continuity_returns_revision_for_followup_autosave(env):
    owner, _, _, _ = env
    _, project = project_for(owner)
    endpoint = f"/production/projects/{project['id']}/shots/{project['nodes'][1]['id']}/continuity"
    loaded = owner.get('/gateway/api/h3-canvas').json()
    body = {'enabled': True, 'frame': 'last'}
    assert owner.put(endpoint, json=body, headers={'X-LichTV-Canvas-Revision':'0'}).status_code == 409
    changed = owner.put(endpoint, json=body, headers={'X-LichTV-Canvas-Revision':loaded['canvas_revision']})
    assert changed.status_code == 200
    saved = changed.json()
    assert saved['revision'] != loaded['canvas_revision']
    files = loaded['files']['canvas']
    files['projects'][0] = saved['project']
    files['projects'][0]['title'] = 'renamed after changing continuity'
    headers = {'X-LichTV-Canvas-Revision':saved['revision']}
    assert owner.put('/gateway/api/h3-canvas/canvas',json=files,headers=headers).status_code == 200


def test_reference_slot_can_be_replaced_moved_and_removed_without_losing_asset(env):
    owner, other, _, _ = env
    _, project = project_for(owner)
    foreign = upload(other)
    first, second = upload(owner), upload(owner,'blue')
    path = f"/production/projects/{project['id']}/shots/{project['nodes'][0]['id']}/reference"
    assert owner.put(path, json={'slot':0,'image_id':foreign}).status_code == 404
    assert owner.put(path, json={'slot':0,'image_id':first}).status_code == 200
    assert owner.put(path, json={'slot':0,'image_id':second}).status_code == 200
    moved = owner.put(path, json={'slot':0,'target':3}).json()['project']['nodes'][0]['images']
    assert moved[0] is None and moved[3]['id'] == second
    assert owner.put(path, json={'slot':3}).json()['project']['nodes'][0]['images'][3] is None
    assert owner.get('/canvas/assets/'+second+'/content').status_code == 200


def test_api_application_is_owned_and_requires_software_admin_review(env):
    owner, other, studio, _ = env
    _, project = project_for(owner)
    body = {'purpose':'团队工具接入','project_id':project['id']}
    assert other.post('/developer/applications',json=body).status_code == 404
    result = owner.post('/developer/applications',json=body)
    assert result.status_code == 200
    assert owner.post('/developer/applications',json=body).status_code == 409
    identifier = result.json()['id']
    assert other.get('/developer/applications').json()['items'] == []
    assert owner.put('/developer/review/'+identifier,json={'approved':True}).status_code == 403
    accounts = studio.app.state.accounts
    operator = create_software_admin(accounts,'api-reviewer','long-test-password')
    token, csrf = accounts.new_session(operator['id'])
    client = TestClient(studio.app)
    client.cookies.set(COOKIE,token)
    assert client.put('/developer/review/'+identifier,json={'approved':True,'quota':100},headers={'X-LichTV-CSRF':csrf}).status_code == 200
    application = owner.get('/developer/applications').json()['items'][0]
    assert (application['status'],application['quota']) == ('approved',100)


def test_shot_card_settings_and_continuity_save_atomically(env):
    owner, _, _, _ = env
    _, project = project_for(owner)
    endpoint = f"/production/projects/{project['id']}/shots"
    first, second = project['nodes']
    first_edit = {'id':first['id'], 'title':'已保存标题', 'prompt':'继续吃饭', 'seconds':6,
                  'ratio':'9:16 (Portrait Widescreen)', 'quality':0.9, 'workflow':first['api']['workflowId']}
    second_edit = {'id':second['id'], 'prompt':'进入厨房', 'continuity':{'enabled':True,'frame':'last'}}
    response = owner.put(endpoint, json={'shots':[first_edit, second_edit]})
    assert response.status_code == 200, response.text
    saved_first, saved_second = response.json()['project']['nodes']
    assert saved_first['api']['duration'] == 6
    assert saved_first['api']['aspectRatio'] == '9:16 (Portrait Widescreen)'
    assert saved_first['api']['megapixels'] == 0.9
    assert saved_second['continuity']['source_node_id'] == first['id']

    invalid = owner.put(endpoint, json={'shots':[second_edit, {**first_edit, 'title':'不可写入'}]})
    assert invalid.status_code == 422
    canvas = owner.get('/gateway/api/h3-canvas').json()['files']['canvas']['projects'][0]
    assert [node['id'] for node in canvas['nodes']] == [first['id'], second['id']]
    assert canvas['nodes'][0]['title'] == '已保存标题'
