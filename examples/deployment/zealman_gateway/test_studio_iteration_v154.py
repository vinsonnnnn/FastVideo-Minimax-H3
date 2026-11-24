import json

from studio_canvas import REFERENCE_WORKFLOW
from studio_director import SECTIONS, parse_jsonl
from test_studio_iteration_v12 import upload
from test_studio_story import env, mocked, project_for, provider


def test_director_restores_known_subject_handles_and_image_links(env):
    owner, _, studio, monkeypatch = env
    provider(owner)
    script = owner.post('/documents/paste', json={'kind': 'script', 'title': '测试',
                        'text': '第一场 渡口\n阿遥对林岚说：“我等你。”'}).json()
    project = owner.post('/canvas/import-script', json={'script_id': script['id']}).json()['project']
    project_id = project['id']
    assets = [{'key': 'ayao', 'kind': 'character', 'name': '阿遥', 'aliases': ['女孩'], 'description': 'Blue coat'},
              {'key': 'lin', 'kind': 'character', 'name': '林岚', 'description': 'Gray coat'}]
    base = '/production/projects/' + project_id
    assert owner.put(base + '/assets', json={'items': assets}).status_code == 200
    test_image = upload(owner)
    assert owner.post(base + '/bind-asset', json={'asset_key': 'ayao', 'image_id': test_image}).status_code == 200
    fields = dict(zip(SECTIONS, ('N/A', 'The girl notices the ferry.', 'Keep original outfits.',
                                 '[Shot 1] 女孩转身，望向林岚。她说 [Chinese] “阿遥，这是你的表。”',
                                 'Footsteps and river ambience.', 'N/A'), strict=True))
    text = json.dumps({'no': 1, 'duration': 5, 'prompt': '\n'.join(k+':\n'+v for k,v in fields.items())}, ensure_ascii=False)
    calls = mocked(studio, monkeypatch, text)
    result = owner.post('/production/storyboard', json={'project_id': project_id, 'skill_id': 'h3-storyboard-director'})
    assert result.status_code == 200, result.text
    storyboard = result.json()['project']
    shot = storyboard['nodes'][0]
    assert shot['asset_keys'] == ['ayao', 'lin']
    assert '@阿遥转身' in shot['prompt'] and '@林岚' in shot['prompt']
    assert '“阿遥，这是你的表。”' in shot['prompt']
    assert shot['images'][0]['id'] == test_image
    assert shot['api']['workflowId'] == REFERENCE_WORKFLOW
    assert [a['name'] for a in storyboard['director_jsonl'][:-1]] == ['阿遥', '林岚']
    assert '六段' in calls[0][1]['messages'][0]['content']


def test_draft_links_assets_on_existing_projects_and_respects_manual_choice(env):
    owner, foreign, _, _ = env
    _, project = project_for(owner)
    path = '/production/projects/' + project['id']
    saved = owner.put(path + '/assets', json={'items': [
        {'key': 'mother', 'kind': 'character', 'name': '母亲', 'description': '灰色短发'}]})
    assert saved.status_code == 200, saved.text
    draft = saved.json()['project']['nodes'][0]
    assert draft['prompt'] == draft['source_prompt']
    assert draft['asset_keys'] == ['mother']
    assert foreign.post(path + '/sync-storyboard-assets', json={}).status_code == 404
    image = upload(owner)
    assert owner.post(path + '/bind-asset', json={'asset_key': 'mother', 'image_id': image}).status_code == 200
    assert owner.post(path + '/sync-storyboard-assets', json={}).json()['project']['nodes'][0]['images'][0]['id'] == image
    response = owner.put(path + '/shots', json={'shots': [
        {'id': draft['id'], 'prompt': draft['prompt'], 'asset_keys': []}]})
    assert response.status_code == 200, response.text
    assert not response.json()['project']['storyboard_ready']
    updated = owner.post(path + '/sync-storyboard-assets', json={}).json()['project']['nodes'][0]
    assert not updated['asset_keys'] and not any(updated['images'])


def test_h3_contract_keeps_explicit_unknown_handles_invalid():
    import pytest
    from fastapi import HTTPException

    fields = dict(zip(SECTIONS, ('人物设定', '她站起来', '一致', '[Shot 1] @未登记人物。', '风声', 'N/A'), strict=True))
    prompt = '\n'.join(k+':\n'+v for k,v in fields.items())
    with pytest.raises(HTTPException, match='未知资产'):
        parse_jsonl(json.dumps({'no': 1, 'duration': 5, 'prompt': prompt}), {'production_assets': []}, 1)
