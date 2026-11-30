"""Regression coverage for image history and unified video nodes."""
import base64
import io
import json

from PIL import Image

from studio_canvas import REFERENCE_WORKFLOW, TEXT_WORKFLOW
from test_studio_iteration_v12 import upload
from test_studio_iteration_v159 import reference_plan
from test_studio_story import env, project_for


def test_image_history_keeps_actual_style_and_external_results(env):
    owner, other, studio, monkeypatch = env
    provider = owner.post('/providers', json={
        'name': 'Image provider', 'kind': 'image', 'base_url': 'https://example.com/v1',
        'api_key': 'fixture-only-secret', 'models': ['image-model'],
    }).json()
    png = io.BytesIO()
    Image.new('RGB', (16, 16), 'red').save(png, format='PNG')
    monkeypatch.setattr(studio, 'remote_json', lambda *_: {
        'data': [{'b64_json': base64.b64encode(png.getvalue()).decode()}],
    })
    body = {'provider_id': provider['id'], 'model': 'image-model', 'prompt': '企鹅站在冰面上',
            'style_id': 'lineart', 'size': '1024x768', 'aspect_ratio': '4:3'}
    created = owner.post('/image', json=body)
    assert created.is_success, created.text
    result = created.json()
    entries = owner.get('/image-jobs?completed=true').json()['items']
    assert len(entries) == 1 and entries[0]['id'] == result['job_id']
    row = entries[0]
    assert row['parameters']['style_id'] == 'lineart' and row['parameters']['style_name'] == '简笔画'
    assert row['parameters']['prompt'] == body['prompt'] and row['parameters']['aspect_ratio'] == '4:3'
    assert 'fixture-only-secret' not in json.dumps(row)
    assert row['cost'] == 0
    assert owner.post('/image-jobs/save', json={'images': [result['url']]}).json()['items'][0]['id'] == result['asset_id']
    assert other.get('/image-jobs?completed=true').json()['items'] == []
    assert other.get('/image-jobs/'+row['id']).status_code == 404
    assert owner.delete('/image-jobs/'+row['id']).is_success
    assert owner.get('/image-jobs/'+row['id']).status_code == 404
    assert owner.get(result['url'].removeprefix('/studio-api')).is_success


def test_legacy_video_outputs_follow_shot_after_save(env):
    owner, other, studio, _ = env
    graph = owner.post('/node-canvas', json={'title': '旧项目'}).json()
    path = '/node-canvas/'+graph['id']
    payload = {'title': graph['title'], 'revision': 0, 'nodes': [
        {'id': 'shot', 'kind': 'shot', 'name': '镜头', 'prompt': '推镜'},
        {'id': 'output', 'kind': 'video', 'name': '输出', 'workflow': TEXT_WORKFLOW, 'seconds': 3},
        {'id': 'empty', 'kind': 'video', 'name': '空输出'}],
        'edges': [{'source': 'shot', 'target': 'output'}]}
    assert owner.put(path, json=payload).is_success
    job = owner.post(path+'/generate', json={'shots': ['output'], 'revision': 1, 'request_id': 'legacy-output-test'}).json()['jobs'][0]
    duplicate = owner.post(path+'/generate', json={'shots': ['shot'], 'revision': 1, 'request_id': 'duplicate-output-test'})
    assert duplicate.status_code == 409
    media = '/studio-api/accounts/media/'+'1'*32
    studio.app.state.accounts.finish(job['id'], True, {'results': [{'type': 'video', 'url': media}]})
    unified = owner.get(path).json()
    assert [node['id'] for node in unified['nodes']] == ['shot'] and unified['edges'] == []
    assert unified['nodes'][0]['seconds'] == 3 and unified['nodes'][0]['workflow'] == TEXT_WORKFLOW
    assert unified['jobs'][0]['context']['node_shot_id'] == 'shot'
    assert owner.put(path, json=unified).is_success
    assert owner.get(path).json()['jobs'][0]['context']['node_shot_id'] == 'shot'
    _, project = project_for(owner)
    export = path+'/video/shot/export'
    body = {'source_project_id': project['id']}
    assert other.post(export, json=body).status_code == 404
    assert owner.post(export, json=body).is_success


def test_video_uses_global_settings_manual_slot_and_locked_reference(env):
    owner, other, studio, _ = env
    runtime = studio.app.state.account_runtime
    runtime.catalog.append(reference_plan(REFERENCE_WORKFLOW))
    runtime.fleet.config_path.write_text(json.dumps({'nodes': runtime.fleet.nodes()}))
    first, locked, replacement = upload(owner), upload(owner, 'blue'), upload(owner, 'yellow')
    foreign = upload(other)
    graph = owner.post('/node-canvas', json={'title': '视频画布'}).json()
    path = '/node-canvas/'+graph['id']
    refs = [None, {'id': locked, 'subject': '企鹅'}]
    node = {'id': 'shot', 'kind': 'shot', 'name': '视频', 'prompt': '@企鹅走路', 'independent': False,
            'references': [None, {'id': replacement}], 'locked_refs': [{'id': first}, *refs[1:]]}
    data = {'title': graph['title'], 'revision': 0, 'nodes': [node],
            'video_defaults': {'workflow': REFERENCE_WORKFLOW, 'seconds': 2, 'ratio': '9:16 (Portrait Widescreen)'}}
    assert owner.put(path, json=data | {'nodes': [node | {'references': [{'id': foreign}]}]}).status_code == 404
    assert owner.put(path, json=data).is_success
    response = owner.post(path+'/generate', json={'shots': ['shot'], 'revision': 1, 'request_id': 'unified-video-test'})
    assert response.is_success, response.text
    job = response.json()['jobs'][0]
    assert job['seconds'] == 2 and job['cost'] == 4
    record = runtime.accounts.rows('SELECT payload,input_json FROM jobs WHERE id=?', (job['id'],))[0]
    inputs = json.loads(record['input_json'])
    assert inputs['images'] == [first, locked] and inputs['prompt'] == '<Picture 2>走路'
    assert json.loads(record['payload'])['_lichtv_reference_lock'] == [first, locked]
