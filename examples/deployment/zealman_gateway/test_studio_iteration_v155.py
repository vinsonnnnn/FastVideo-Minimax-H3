import base64
import io
import threading
import time

from fastapi import HTTPException
from PIL import Image
import pytest

from studio_canvas import parts
from studio_ratios import RATIO_OPTIONS, video_dimensions
from studio_text_queue import TextQueue
from test_studio_story import env, project_for, provider


def test_canvas_queue_preserves_account_fifo_and_retries():
    delays = []
    queue = TextQueue(sleep=delays.append)
    started = threading.Event()
    release = threading.Event()
    attempts = []

    def first():
        attempts.append('first')
        started.set()
        assert release.wait(2)
        if len(attempts) == 1:
            raise HTTPException(429, 'busy', headers={'Retry-After': '4'})
        return {'content': 'one'}

    def second():
        attempts.append('second')
        return {'content': 'two'}

    try:
        one = queue.submit('owner', first)
        assert started.wait(2)
        two = queue.submit('owner', second)
        assert queue.status('owner', two.id)['position'] == 1
        separate = queue.submit('foreign', lambda: {'content': 'separate'})
        assert separate.done.wait(2)
        with pytest.raises(HTTPException, match='404'):
            queue.status('foreign', two.id)
        release.set()
        assert one.done.wait(2) and two.done.wait(2)
        assert attempts == ['first', 'first', 'second'] and delays == [4]
        assert queue.status('owner', two.id)['result'] == {'content': 'two'}
        again = queue.submit('owner', second)
        assert again.done.wait(2)
    finally:
        release.set()
        queue.workers.shutdown()


def test_stage_selection_and_canvas_job_share_actual_model(env):
    owner, foreign, studio, monkeypatch = env
    original = provider(owner)
    override = owner.post('/providers', json={
        'name': 'Video text', 'kind': 'text', 'base_url': 'https://example.com/v1',
        'api_key': 'other-key', 'models': ['video-text'],
    }).json()['id']
    path = '/settings/stage-models/video'
    settings = {'kind': 'text', 'provider_id': override, 'model': 'video-text', 'timeout': 60, 'concurrency': 2}
    assert owner.put(path, json=settings).is_success
    calls = []

    def send(selected, _, payload):
        calls.append((selected['id'], selected.get('_timeout'), payload['model']))
        return {'choices': [{'message': {'content': '优化完成'}}],
                'usage': {'prompt_tokens': 12, 'completion_tokens': 9, 'total_tokens': 21}}

    monkeypatch.setattr(studio, 'remote_json', send)
    body = {'instructions': '润色', 'parts': [{'type': 'text', 'text': '望向天空'}]}
    job = owner.post('/canvas/text/jobs', json=body).json()
    assert foreign.get('/canvas/text/jobs/' + job['id']).status_code == 404
    for _ in range(30):
        job = owner.get('/canvas/text/jobs/' + job['id']).json()
        if job['status'] == 'done':
            break
        time.sleep(.01)
    assert job['result']['usage']['total_tokens'] == 21
    assert calls == [(override, 60, 'video-text')]
    assert owner.delete(path).is_success
    assert owner.post('/canvas/text/optimize', json=body).json()['model'] == 'test-text'
    assert calls[-1][0] == original


def test_manual_history_labels_and_diff_are_private(env):
    owner, foreign, _, _ = env
    _, project = project_for(owner)
    identifier = project['id']
    label = {'title': '交付前版本', 'note': '已核对对白', 'pinned': True}
    path = '/canvas/versions'
    result = owner.post(path, json={'project_id': identifier, **label})
    assert result.is_success, result.text
    version = path + '/' + result.json()['id']
    metadata = owner.get(path).json()['items'][0]
    assert metadata['title'] == label['title'] and metadata['note'] == label['note']
    assert foreign.get(version + '/compare', params={'project_id': identifier}).status_code == 404
    result = owner.put('/production/projects/' + identifier + '/shots',
                       json={'shots': [{'id': project['nodes'][0]['id'], 'prompt': '镜头已更改'}]})
    assert result.is_success, result.text
    assert owner.get(version + '/compare', params={'project_id': identifier}).json()['changes']
    for _ in range(12):
        assert owner.post('/canvas/checkpoint').is_success
    history = owner.get(path).json()['items']
    assert history[0]['title'] == label['title'] and len(history) <= 9
    assert owner.delete(version).is_success


def test_external_image_batch_is_account_owned(env):
    owner, foreign, studio, monkeypatch = env
    setup = owner.post('/providers', json={'name': 'Images', 'kind': 'image', 'base_url': 'https://example.com/v1',
                                           'models': ['fixture']})
    assert setup.is_success, setup.text
    files = []
    for paint in ('red', 'green'):
        stream = io.BytesIO()
        Image.new('RGB', (24, 32), paint).save(stream, format='PNG')
        files.append({'b64_json': base64.b64encode(stream.getvalue()).decode()})
    monkeypatch.setattr(studio, 'remote_json', lambda _, __, payload:
                        {'data': files} if (payload['n'], payload['size']) == (2, '768x1024') else {})
    result = owner.post('/image', json={'provider_id': setup.json()['id'], 'model': 'fixture',
                                       'size': '768x1024', 'count': 2, 'prompt': '两个不同构图'})
    assert result.is_success, result.text
    items = result.json()['items']
    assert len({item['asset_id'] for item in items}) == 2
    for item in items:
        route = item['url'].removeprefix('/studio-api')
        assert owner.get(route).is_success
        assert foreign.get(route).status_code == 404


def test_new_ratio_sizes_and_original_script_content():
    assert len(RATIO_OPTIONS) == 8
    assert video_dimensions('4:3 (Standard)', .4) == (640, 480)
    assert video_dimensions('3:4 (Portrait Standard)', .4) == (480, 640)
    assert parts('备注：无对白\n第一场 厨房\n一只碗。\n第二场 客厅\n一扇窗。') == [
        '备注：无对白\n第一场 厨房\n一只碗。', '第二场 客厅\n一扇窗。',
    ]


def test_director_respects_timing_and_keeps_h3_export_schema(env):
    import json

    from studio_director import SECTIONS
    from test_studio_story import mocked

    owner, _, studio, monkeypatch = env
    provider(owner)
    _, project = project_for(owner)
    base = '/production/projects/' + project['id']
    assert owner.put(base + '/assets', json={'items': [
        {'key': 'mother', 'kind': 'character', 'name': '母亲', 'description': '灰色短发'},
    ]}).is_success
    fields = dict(zip(SECTIONS, ('N/A', 'Mom waits.', 'Consistent wardrobe.', '[Shot 1] 母亲叹气。',
                                 'Soft room tone.', 'N/A'), strict=True))
    prompt = '\n'.join(f'{key}:\n{value}' for key, value in fields.items())
    response = '\n'.join(json.dumps({'no': no, 'duration': 8, 'prompt': prompt,
                                     'duration_reason': '留出一句对白后的停顿。'}, ensure_ascii=False)
                        for no in range(1, 3))
    calls = mocked(studio, monkeypatch, response)
    result = owner.post('/production/storyboard', json={'project_id': project['id'],
                        'skill_id': 'h3-storyboard-director', 'mode': 'time', 'seconds': 5,
                        'shot_count': 2, 'total_seconds': 9})
    assert result.is_success, result.text
    edited = result.json()['project']
    assert '单镜时长上限 5 秒' in calls[0][1]['messages'][0]['content']
    assert edited['storyboard_settings']['mode'] == 'time'
    assert sum(node['api']['duration'] for node in edited['nodes']) == 9
    assert all('对白后的停顿' in node['duration_reason'] for node in edited['nodes'])
    assert set(edited['director_jsonl'][-1]) == {'no', 'duration', 'prompt'}


def test_turnaround_and_side_view_plan_use_character_reference(env):
    from test_studio_canvas import plan
    from test_studio_iteration_v12 import upload

    owner, _, studio, monkeypatch = env
    _, project = project_for(owner)
    runtime = studio.app.state.story.runtime
    runtime.catalog += [plan('API-C19-turnaround'), plan('API-D18-edit', reference=True)]
    project_id = project['id']
    base = '/production/projects/' + project_id
    assert owner.put(base + '/assets', json={'items': [
        {'key': 'mother', 'kind': 'character', 'name': '母亲', 'description': '灰色短发'},
    ]}).is_success
    image = upload(owner)
    assert owner.post(base + '/bind-asset', json={'asset_key': 'mother', 'image_id': image}).is_success
    submitted = []

    def prepare(body, account):
        submitted.append(body)
        return {}, 0

    monkeypatch.setattr(runtime, 'prepare', prepare)
    for view in ('turnaround', 'side', 'back'):
        result = owner.post('/production/asset-jobs', json={
            'project_id': project_id, 'asset_keys': ['mother'], 'workflow_id': 'API-B18-Qwenimage2.1',
            'view': view, 'idempotency_key': 'three-views-' + view,
        })
        assert result.is_success, result.text
    composite, side, back = submitted
    assert composite.workflow_id.startswith('API-C19') and 'front, exact side profile, and back' in composite.prompt
    assert composite.aspect_ratio == '3:2 (Photo)'
    assert side.workflow_id.startswith('API-D18') and side.asset_view == 'side'
    assert side.images == back.images and image in side.images[0]
