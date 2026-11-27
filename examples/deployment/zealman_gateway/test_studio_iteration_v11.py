"""Experiment 2/3 regression contracts: owned documents, examples and release data."""
import copy
import json
from pathlib import Path

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from test_studio_story import env, project_for, provider, mocked
from test_studio_canvas import image_bytes
from studio_release import read_manifest, markdown, BASE


def test_novel_next_copies_full_text_once_and_reuses_edited_script(env):
    one,two,studio,_=env
    text='第一章\n'+('母亲把饭碗放在桌边，等儿子回家。\n'*600)
    novel=one.post('/documents/paste',json={'kind':'novel','title':'长原文','text':text}).json()
    first=one.post('/novels/'+novel['id']+'/continue',json={})
    assert first.status_code==200,first.text
    script=first.json()['script'];assert script['text']==novel['text'] and script['source_kind']=='novel_copy_draft'
    one.put('/scripts/'+script['id'],json={'title':'已改编','text':'保留编辑内容','novel_id':novel['id']})
    again=one.post('/novels/'+novel['id']+'/continue',json={}).json()
    assert not again['created'] and again['script']['id']==script['id'] and again['script']['text']=='保留编辑内容'
    assert len(one.get('/library').json()['scripts'])==1
    assert two.post('/novels/'+novel['id']+'/continue',json={}).status_code==404
    assert one.get('/accounts/jobs').json()['items']==[]


def test_long_novel_requires_explicit_range_and_never_silently_truncates(env):
    one,two,studio,_=env
    novel=one.post('/documents/paste',json={'kind':'novel','title':'超长原文','text':'甲'*500001}).json()
    assert one.post('/novels/'+novel['id']+'/continue',json={}).status_code==413
    assert one.get('/library').json()['scripts']==[]
    selected=one.post('/novels/'+novel['id']+'/continue',json={'source_start':10,'source_end':1000}).json()['script']
    assert selected['text']=='甲'*990 and selected['source_range']==[10,1000]


def test_delete_novel_is_owned_and_preserves_detached_script_and_project(env):
    one,two,studio,_=env
    novel=one.post('/documents/paste',json={'kind':'novel','title':'误导入','text':'第一场\n母亲等待。'}).json()
    script=one.post('/novels/'+novel['id']+'/continue',json={}).json()['script']
    project=one.post('/canvas/import-script',json={'script_id':script['id']}).json()['project']
    assert two.delete('/novels/'+novel['id']+'?detach=true').status_code==404
    assert one.delete('/novels/'+novel['id']).status_code==409
    deleted=one.delete('/novels/'+novel['id']+'?detach=true');assert deleted.status_code==200
    library=one.get('/library').json();assert not library['novels']
    assert library['scripts'][0]['id']==script['id'] and library['scripts'][0]['novel_id'] is None
    assert studio.app.state.canvas.project(one.get('/accounts/me').json()['user']['id'],project['id'])['script_id']==script['id']


def test_style_favorites_recent_custom_preview_and_owner_isolation(env):
    one,two,studio,_=env
    before=one.get('/production/styles').json()
    assert len(before['items'])==14
    assert next(s for s in before['items'] if s['id']=='lineart')['category']=='动画'
    assert all(s['preview_url'].endswith('.webp?v=1.4.0') for s in before['items'] if s['id']!='lineart')
    assert one.put('/production/styles/favorites',json={'favorites':['ink','anime']}).status_code==200
    assert two.get('/production/styles').json()['preferences']['style_favorites']==[]
    cover=one.post('/accounts/upload',files={'file':('style.png',image_bytes())}).json()
    custom=one.post('/production/styles/custom',json={'name':'我的纸偶','prompt':'手工纸张边缘、暖色小灯','preview_asset_id':cover['asset_id']}).json()
    assert custom['id'].startswith('style_')
    assert custom['id'] not in two.get('/production/styles').text
    assert two.post('/production/styles/custom',json={'name':'不可复制','prompt':'not-owned','preview_asset_id':cover['asset_id']}).status_code==404
    script,project=project_for(one)
    saved=one.put('/production/projects/'+project['id']+'/style',json={'style_id':custom['id']})
    assert saved.status_code==200 and saved.json()['project']['visual_style']['prompt']=='手工纸张边缘、暖色小灯'
    assert one.get('/production/styles').json()['preferences']['style_recent'][0]==custom['id']
    assert two.put('/production/projects/'+project['id']+'/style',json={'style_id':custom['id']}).status_code in (404,422)
    assert one.delete('/production/styles/custom/'+custom['id']).status_code==409


def test_builtin_case_apply_is_free_idempotent_and_keeps_later_edits(env):
    one,two,studio,_=env
    cases=one.get('/lab/cases').json()['items'];assert len(cases)>=8
    case=cases[0];body={'idempotency_key':'apply-own-example','idea':'保留细微表情'}
    first=one.post('/lab/cases/'+case['id']+'/apply',json=body)
    assert first.status_code==200,first.text
    created=first.json();assert created['created'] and created['project']['visual_style']['id']==case['style_id']
    one.put('/scripts/'+created['script']['id'],json={'title':'我的改编','text':'已经修改，不可被重试覆盖'})
    again=one.post('/lab/cases/'+case['id']+'/apply',json=body).json()
    assert not again['created'] and again['script']['text']=='已经修改，不可被重试覆盖'
    assert len(one.get('/library').json()['scripts'])==1 and len(two.get('/library').json()['scripts'])==0
    assert one.get('/accounts/jobs').json()['items']==[]
    assert one.get('/accounts/me').json()['user']['credits']==1_000_000
    assert one.post('/lab/cases/'+case['id']+'/apply',json={**body,'idea':'different'}).status_code==409


def test_personal_case_cover_favorites_and_delete_do_not_touch_copies(env):
    one,two,studio,_=env
    cover=one.post('/accounts/upload',files={'file':('cover.png',image_bytes())}).json()
    case=one.post('/lab/cases',json={'title':'私人案例','summary':'自己的故事','script':'第一场\n我自己的正文。','cover_asset_id':cover['asset_id']}).json()
    assert case['owned'] and case['cover_url'].endswith('/content')
    assert case['id'] not in two.get('/lab/cases').text
    assert two.post('/lab/cases/'+case['id']+'/apply',json={'idempotency_key':'foreign-case-key'}).status_code==404
    assert two.delete('/lab/cases/'+case['id']).status_code==404
    one.put('/lab/favorites',json={'favorites':[case['id']]})
    assert one.get('/lab/cases').json()['favorites']==[case['id']]
    result=one.post('/lab/cases/'+case['id']+'/apply',json={'idempotency_key':'own-case-clone'}).json()
    assert one.delete('/lab/cases/'+case['id']).status_code==200
    assert one.get('/library').json()['scripts'][0]['id']==result['script']['id']
    assert one.get('/lab/cases').json()['favorites']==[]
    assert one.post('/lab/cases/'+case['id']+'/apply',json={'idempotency_key':'own-case-clone'}).json()['script']['id']==result['script']['id']


def test_creative_brief_is_saved_as_a_draft_without_model_or_video_job(env):
    one,two,studio,_=env
    body={'idea':'一位邮递员在旧信箱中发现写给明天的信。','style_id':'noir','idempotency_key':'brief-example-one'}
    result=one.post('/lab/brief',json=body);assert result.status_code==200,result.text
    item=result.json();assert item['script']['text']==body['idea'] and item['script']['source_kind']=='creative_brief'
    assert item['project']['visual_style']['id']=='noir'
    assert one.post('/lab/brief',json=body).json()['script']['id']==item['script']['id']
    assert one.get('/accounts/jobs').json()['items']==[]
    assert one.post('/lab/brief',json={**body,'idea':'','idempotency_key':'brief-empty-one'}).status_code==422


def test_asset_extraction_from_storyboard_preserves_nodes_and_prompts(env):
    one,two,studio,monkeypatch=env;provider(one);script,project=project_for(one)
    before=copy.deepcopy(project['nodes'])
    calls=mocked(studio,monkeypatch,json.dumps({'assets':[{'key':'mother','kind':'character','name':'母亲','description':'灰色短发，蓝毛衣。'}]},ensure_ascii=False))
    result=one.post('/production/assets',json={'script_id':script['id'],'project_id':project['id'],'source':'storyboard'})
    assert result.status_code==200,result.text
    nodes=result.json()['project']['nodes'];assert [n['id'] for n in nodes]==[n['id'] for n in before]
    assert [n['prompt'] for n in nodes]==[n['prompt'] for n in before]
    assert json.loads(calls[0][1]['messages'][1]['content'])['script']=='\n\n'.join(n['prompt'] for n in before)
    assert two.post('/production/assets',json={'script_id':script['id'],'project_id':project['id'],'source':'storyboard'}).status_code==404


def test_empty_draft_shot_can_receive_image_before_prompt_and_save_keeps_it(env):
    one,two,studio,_=env;script,project=project_for(one)
    result=one.put('/production/projects/'+project['id']+'/shots',json={'shots':[{'id':'draft-shot','prompt':'','title':'先上传图片'}]})
    assert result.status_code==200 and not result.json()['project']['storyboard_ready']
    uploaded=one.post('/accounts/upload',files={'file':('shot.png',image_bytes())}).json()
    assert one.post('/canvas/bind',json={'asset_id':uploaded['asset_id'],'project_id':project['id'],'scene_id':'draft-shot'}).status_code==200
    final=one.put('/production/projects/'+project['id']+'/shots',json={'shots':[{'id':'draft-shot','prompt':'母亲转过身，微微点头。'}]})
    assert final.status_code==200 and final.json()['project']['storyboard_ready']
    assert final.json()['project']['nodes'][0]['images'][0]['id']==uploaded['asset_id']


def test_release_endpoints_are_public_but_never_include_private_configuration(env):
    one,two,studio,_=env
    with TestClient(studio.app) as anonymous:
        response=anonymous.get('/version');assert response.status_code==200
        assert response.json()['product']=='LichTV' and response.json()['version']==json.loads((BASE/'product-version.json').read_text())['version']
        history=anonymous.get('/releases');assert history.status_code==200
        assert [r['version'] for r in history.json()['releases']]==[r['version'] for r in json.loads((BASE/'release-notes.json').read_text())['releases']]
        for value in ['api_key','private/payments','accounts.sqlite3']:
            assert value not in response.text+history.text
        assert anonymous.get('/lab/cases').status_code==401


def test_release_metadata_rejects_drift_and_generates_changelog(tmp_path):
    for name in ['product-version.json','release-notes.json']:
        (tmp_path/name).write_bytes((BASE/name).read_bytes())
    product,history=read_manifest(tmp_path)
    rendered=markdown(history);assert '1.0.0' in rendered and '1.1.0' in rendered
    product['version']='1.9.9';(tmp_path/'product-version.json').write_text(json.dumps(product))
    with pytest.raises(ValueError,match='do not match'):read_manifest(tmp_path)
    product['version']='1.1.0';(tmp_path/'product-version.json').write_text(json.dumps(product))
    history['releases'][0]['version']='1.1';(tmp_path/'release-notes.json').write_text(json.dumps(history))
    with pytest.raises(ValueError,match='major.minor.patch'):read_manifest(tmp_path)


@pytest.mark.parametrize('mismatch,dirty',[(True,False),(False,True)])
def test_formal_release_rejects_mixed_or_uncommitted_bundles_before_mutation(tmp_path,monkeypatch,mismatch,dirty):
    import io,sys,tarfile
    import deploy_account_gateway as deployment
    for index,kind in enumerate(['root','ip','api']):
        data={'version':'hash-one','product_version':'1.0.0' if mismatch and index==1 else '1.1.0','source_revision':'a'*40,'source_dirty':dirty,'release_status':'released'}
        raw=json.dumps(data).encode();info=tarfile.TarInfo('build-info.json' if kind=='api' else 'release.json');info.size=len(raw)
        with tarfile.open(tmp_path/('lichtv-members-'+kind+'.tgz'),'w:gz') as archive:archive.addfile(info,io.BytesIO(raw))
    monkeypatch.setattr(sys,'argv',['deploy_account_gateway.py','--bundle-dir',str(tmp_path)])
    with pytest.raises(RuntimeError,match='一致|提交'):deployment.main()


def test_lab_ai_composer_requires_model_and_persists_one_owned_run(env):
    one,two,studio,monkeypatch=env
    body={'idea':'母亲等待儿子回家吃饭。','style_id':'ink','idempotency_key':'compose-durable-one'}
    assert one.post('/lab/compose',json=body).status_code==400
    assert one.get('/library').json()['novels']==[]
    provider(one)
    calls=mocked(studio,monkeypatch,'第一场 厨房\n母亲把饭碗推近，轻声说：吃了再走吧。')
    result=one.post('/lab/compose',json=body);assert result.status_code==200,result.text
    run=result.json()
    assert one.post('/lab/compose',json=body).json()['id']==run['id']
    assert len(one.get('/library').json()['novels'])==1
    studio.app.state.production_runs.tick(run['id'])
    latest=one.get('/production/runs').json()['items'][0]
    assert latest['status']=='done' and len(calls)==1
    user=one.get('/accounts/me').json()['user']
    project=studio.app.state.canvas.project(user['id'],latest['project_id'])
    assert project['visual_style']['id']=='ink'
    assert one.get('/accounts/jobs').json()['items']==[] and user['credits']==1000000
    assert two.get('/production/runs').json()['items']==[]
    default=one.get('/library').json()['defaults']['text']['provider_id']
    one.delete('/providers/'+default)
    assert one.post('/lab/compose',json=body).json()['id']==run['id']
    assert one.post('/lab/compose',json={**body,'idea':'changed request'}).status_code==409
