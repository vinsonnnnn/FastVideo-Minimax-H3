from studio_canvas import TEXT_WORKFLOW
from test_studio_canvas import plan
from test_studio_story import env, project_for, provider


def test_style_and_delivery_dimensions_reach_gpu_graph(env):
    owner, other, studio, _ = env
    runtime = studio.app.state.account_runtime
    image = plan('API-B20-style-reference')
    graph = image['workflow_template']
    graph['2'] = {'class_type': 'SaveImage', 'inputs': {'images': ['1', 0]}}
    graph['1']['inputs']['negative_prompt'] = 'existing negative'
    graph['_api_config']['enabledParams']['1:negative_prompt'] = True
    image['input_values']['negative_prompt'] = 'existing negative'
    runtime.catalog.extend([image, plan('API-T15-fixed-photo')])

    body = {'workflow_id': image['id'], 'prompt': '纸船', 'style_id': 'watercolor',
            'aspect_ratio': '4:3', 'megapixels': .4, 'idempotency_key': 'style-image-fixture'}
    response = owner.post('/accounts/jobs', json=body)
    assert response.is_success, response.text
    rows = runtime.accounts.rows('SELECT * FROM jobs WHERE id=?', (response.json()['id'],))
    payload = runtime.fleet.bind_payload(runtime.fleet.nodes()[0], rows[0])
    assert 'ART DIRECTION' in payload['input_values']['prompt']
    assert '纸船' in payload['input_values']['prompt']
    assert payload['input_values']['negative_prompt'].startswith('existing negative, photograph')
    target = payload['workflow_template']
    resize = target[target['2']['inputs']['images'][0]]
    assert resize['class_type'] == 'ImageScale'
    assert (resize['inputs']['width'], resize['inputs']['height']) == (640, 480)
    assert graph['2']['inputs']['images'] == ['1', 0]
    options = next(item for item in owner.get('/production/image-workflows').json()['items'] if item['id']==image['id'])
    assert options['size_mode'] == 'delivery'
    assert any(row['width']==640 and row['height']==480 for row in options['size_matrix'])
    assert owner.post('/accounts/jobs', json=body | {'workflow_id': 'API-T15-fixed-photo'}).status_code == 422
    assert other.get('/accounts/jobs').json()['items'] == []


def test_reverse_video_link_and_export_are_idempotent(env):
    owner, other, studio, _ = env
    graph = owner.post('/node-canvas', json={'title': '回填一个成片'}).json()
    path = '/node-canvas/'+graph['id']
    nodes = [{'id': 'shot', 'kind': 'shot', 'name': '镜头', 'prompt': '纸船漂过窗边水洼'},
             {'id': 'video', 'kind': 'video', 'name': '成片', 'workflow': TEXT_WORKFLOW, 'seconds': 2},
             {'id': 'person', 'kind': 'character', 'name': '角色'}]
    snapshot = {'title': graph['title'], 'revision': 0, 'nodes': nodes}
    assert owner.put(path, json=snapshot | {'edges': [{'source': 'person', 'target': 'shot'}]}).status_code == 422
    result = owner.put(path, json=snapshot | {'edges': [{'source': 'video', 'target': 'shot'}]})
    assert result.json()['revision'] == 1
    result = owner.post(path+'/generate', json={'shots': ['video'], 'request_id': 'fixture-video-1', 'revision': 1}).json()
    job = result['jobs'][0]
    assert job['cost'] == 4 and job['context']['node_shot_id'] == 'video'

    media_url = '/studio-api/accounts/media/' + '0'*32
    studio.app.state.accounts.finish(job['id'], True, {'results': [{'type': 'video', 'url': media_url}]})
    _, project = project_for(owner)
    export_path = path+'/video/video/export'
    body = {'source_project_id': project['id']}
    assert other.post(export_path, json=body).status_code == 404
    sent = owner.post(export_path, json=body)
    assert sent.is_success, sent.text
    assert owner.post(export_path, json=body).json() == sent.json()
    projects = owner.get('/gateway/api/h3-canvas').json()['files']['canvas']['projects']
    source = next(p for p in projects if p['id']==project['id'])
    imported = [n for n in source['nodes'] if n.get('imported_video_url')==media_url]
    assert len(imported) == 1
    assert imported[0]['id'] == sent.json()['scene_id']


def test_custom_skills_are_separate_by_owner_and_medium(env):
    owner, other, studio, monkeypatch = env
    provider(owner)
    body = {'name': '暗调', 'instructions': '强化侧光方向'}
    for route in ('image', 'video'):
        assert owner.put('/prompt-skills/'+route, json=body).is_success
    assert other.get('/prompt-skills').json()['items'] == {}
    assert other.post('/prompt-skills/image/jobs', json={'prompt': '空房间', 'custom': True}).status_code == 422
    used = []
    submit = studio.queue_canvas_prompt

    def capture(body, stage='video'):
        used.append((body, stage))
        return submit(body, stage)

    monkeypatch.setattr(studio, 'queue_canvas_prompt', capture)
    for media in ('image', 'video'):
        request = owner.post('/prompt-skills/'+media+'/jobs', json={'prompt': '空房间', 'style_id': 'lineart', 'custom': True})
        assert request.is_success, request.text
    assert [stage for _, stage in used] == ['assets', 'video']
    assert all('强化侧光方向' in prompt.instructions for prompt, _ in used)
    assert '简笔画' in used[0][0].parts[0].text
    assert used[1][0].parts[0].text == '空房间'
    assert owner.delete('/prompt-skills/image').is_success
    assert set(owner.get('/prompt-skills').json()['items']) == {'video'}
