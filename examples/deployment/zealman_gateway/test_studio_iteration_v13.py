"""Regression coverage for the authoring flow and queued generation contracts."""
import json

from studio_accounts import Generation, video_dimensions
from studio_canvas import TEXT_WORKFLOW
from test_studio_canvas import plan
from test_studio_story import env, mocked, project_for, provider


def test_novel_generation_requires_model_and_persists_real_response(env):
    owner, other, studio, monkeypatch = env
    body = {'title': '归家', 'idea': '母亲在等离家的儿子'}
    assert owner.post('/novels/generate', json=body).status_code == 400
    assert owner.get('/library').json()['novels'] == []
    provider(owner)
    calls = mocked(studio, monkeypatch, '第一章 归家\n窗外下着雪。')
    result = owner.post('/novels/generate', json=body)
    assert result.status_code == 200, result.text
    item = result.json()
    assert item['source_kind'] == 'ai_novel'
    assert owner.get('/novels/'+item['id']).json()['text'] == item['text']
    assert other.get('/novels/'+item['id']).status_code == 404
    assert calls[0][1]['messages'][1]['content'] == body['idea']


def width_height_plan(runtime):
    workflow = next(p for p in runtime.catalog if p['id'] == TEXT_WORKFLOW)
    config = workflow['workflow_template']['_api_config']
    for field, alias, value in [('width', 'param_4', 864), ('height', 'param_5', 480)]:
        key = '1:'+field
        config['enabledParams'][key] = True
        config['apiNames'][key] = alias
        workflow['workflow_template']['1']['inputs'][field] = value
        workflow['input_values'][alias] = value
    return workflow


def test_shot_submission_keeps_scene_context_and_persists_size(env):
    owner, other, studio, _ = env
    _, project = project_for(owner)
    runtime = studio.app.state.account_runtime
    width_height_plan(runtime)
    path = f"/production/projects/{project['id']}/shots/{project['nodes'][0]['id']}/video"
    body = {'workflow_id': TEXT_WORKFLOW, 'megapixels': 0.9, 'idempotency_key': 'single-shot-720'}
    result = owner.post(path, json=body)
    assert result.status_code == 200, result.text
    job = result.json()
    assert job['cost'] == 10
    assert job['context']['scene_id'] == project['nodes'][0]['id']
    assert owner.post(path, json=body).json()['id'] == job['id']
    assert other.post(path, json=body).status_code == 404
    assert other.get('/accounts/jobs/'+job['id']).status_code == 404
    row = runtime.accounts.rows('SELECT * FROM jobs WHERE id=?', (job['id'],))[0]
    values = json.loads(row['payload'])['input_values']
    assert (values['param_4'], values['param_5']) == (1280, 736)
    runtime.accounts.finish(job['id'], True, {'results': []})
    assert owner.get('/accounts/jobs/'+job['id']).json()['status'] == 'done'


def test_native_canvas_sizes_survive_gateway_conversion(env):
    owner, _, studio, _ = env
    runtime = studio.app.state.account_runtime
    width_height_plan(runtime)
    response = owner.post('/gateway/api/workflow/generate', json={
        'workflow_id': TEXT_WORKFLOW, 'idempotency_key': 'canvas-high-quality',
        'input_values': {'prompt': 'a cloudy day', 'seconds': 3, 'param_4': 1088, 'param_5': 1920},
    })
    assert response.status_code == 200, response.text
    row = runtime.accounts.rows('SELECT payload FROM jobs WHERE id=?', (response.json()['prompt_id'],))[0]
    values = json.loads(row['payload'])['input_values']
    assert (values['param_4'], values['param_5']) == (1088, 1920)


def test_reference_workflow_receives_selected_budget(env):
    owner, _, studio, _ = env
    runtime = studio.app.state.account_runtime
    graph = plan('H3-ref-sized', True)
    graph['workflow_template']['1']['inputs']['megapixels'] = 0.4
    graph['workflow_template']['_api_config']['enabledParams']['1:megapixels'] = True
    graph['input_values']['megapixels'] = 0.4
    runtime.catalog.append(graph)
    body = Generation(workflow_id=graph['id'], prompt='a cloudy day', megapixels=0.9, idempotency_key='ref-budget')
    user = owner.get('/accounts/me').json()['user']
    payload, _ = runtime.prepare(body, user)
    assert payload['input_values']['megapixels'] == 0.9
    assert video_dimensions('16:9 (Widescreen)', 0.4) == (864, 480)
