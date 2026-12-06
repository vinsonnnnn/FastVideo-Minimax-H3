"""Director contract, real frame extraction, pipeline persistence and roles."""
import io,json
from pathlib import Path
import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient
from test_studio_story import env,project_for,provider,mocked
from test_studio_canvas import plan
from studio_canvas import REFERENCE_WORKFLOW,TEXT_WORKFLOW
from studio_accounts import Generation,COOKIE
from studio_director import SECTIONS,parse_jsonl,STYLES
from studio_operations import create_software_admin
from studio_runs import RunInput


def full_prompt():
    return '\n'.join(k+':\n'+({'subject_definitions':'<Subject 1> is @母亲 from <Picture 1>.','summary':'[reference generation] @母亲 waits.','retention_analysis':'<Subject 1>: fully_preserved - identity remains stable.','detailed_description':'[Shot 1] @母亲 hears a sound, raises her eyes and says, [Chinese] 吃了再走吧。','overall_soundscape':'Quiet room tone.','non_diegetic_music':'N/A'}[k]) for k in SECTIONS)


def prepared(one,studio):
    script,project=project_for(one)
    asset={'key':'mother','kind':'character','name':'母亲','description':'灰色短发，深蓝毛衣'}
    one.put('/production/projects/'+project['id']+'/assets',json={'items':[asset]})
    return script,studio.app.state.canvas.project(one.get('/accounts/me').json()['user']['id'],project['id'])


def test_director_jsonl_contract_style_and_original_dialogue(env):
    one,two,studio,monkeypatch=env;provider(one);script,project=prepared(one,studio)
    one.put('/production/projects/'+project['id']+'/style',json={'style_id':'ink'})
    text=json.dumps({'type':'character','name':'母亲','desc':'灰色短发'},ensure_ascii=False)+'\n'+json.dumps({'no':1,'duration':5,'prompt':full_prompt()},ensure_ascii=False)
    calls=mocked(studio,monkeypatch,text)
    result=one.post('/production/storyboard',json={'project_id':project['id'],'skill_id':'h3-storyboard-director','shot_count':2})
    assert result.status_code==200,result.text
    project=result.json()['project'];prompt=project['nodes'][0]['prompt']
    assert '吃了再走吧。' in prompt and '@母亲' in prompt
    assert project['nodes'][0]['asset_keys']==['mother']
    assert project['visual_style']['prompt'] in prompt and project['director_skill']=='h3-storyboard-director'
    assert 'JSONL' in calls[0][1]['messages'][0]['content']
    assert len(one.get('/production/styles').json()['items'])>=10
    assert two.put('/production/projects/'+project['id']+'/style',json={'style_id':'ink'}).status_code==404
    for bad in [text.replace('"no": 1','"no": 2'),text.replace('subject_definitions:', 'bad:'),text.replace('@母亲','@陌生人')]:
        with pytest.raises(HTTPException):parse_jsonl(bad,project,2)


def test_continuity_waits_extracts_real_frame_and_updates_ninth_slot(env,monkeypatch):
    one,two,studio,_=env;script,project=prepared(one,studio)
    runtime=studio.app.state.account_runtime;accounts=studio.app.state.accounts
    reference=plan(REFERENCE_WORKFLOW,True,True)
    for config in [reference['workflow_template']['_api_config']]:
        config['enabledParams']['1:ref_image_8']=True;config['apiNames']['1:ref_image_8']='ref_image_8'
    reference['input_values']['ref_image_8']='';reference['workflow_template']['1']['inputs']['ref_image_8']=''
    runtime.catalog.append(reference)
    user=one.get('/accounts/me').json()['user']
    source,target=project['nodes']
    assert one.put(f"/production/projects/{project['id']}/shots/{source['id']}/continuity",json={'enabled':True,'source_node_id':target['id']}).status_code==422
    assert one.put(f"/production/projects/{project['id']}/shots/{target['id']}/continuity",json={'enabled':True,'frame':'last'}).status_code==200
    parent=accounts.create_job(user,{'workflow_id':TEXT_WORKFLOW,'prompt':'one','idempotency_key':'first-video-one','project_id':project['id'],'scene_id':source['id']},{},5)
    with accounts.transaction() as db:db.execute("INSERT INTO media VALUES(?,?,?,'input',NULL)",('f'*32,user['id'],'owned-reference.png'))
    model=Generation(workflow_id=REFERENCE_WORKFLOW,prompt='second scene',images=['','owned-reference.png']+['']*7,project_id=project['id'],scene_id=target['id'],idempotency_key='second-video-one')
    payload,seconds=runtime.prepare(model,user);assert payload['_lichtv_dependency']['source_job_id']==parent['id']
    assert payload['input_values']['ref_image_0']=='' and payload['input_values']['ref_image_1']=='owned-reference.png'
    child=accounts.create_job(user,model.model_dump(),payload,seconds)
    row=accounts.rows('SELECT * FROM jobs WHERE id=?',(child['id'],))[0]
    assert runtime.director.ready(row) is False
    parentrow=accounts.rows('SELECT * FROM jobs WHERE id=?',(parent['id'],))[0]
    accounts.finish(parent['id'],True,runtime.publish(parentrow,{'results':[{'type':'video','url':'/output/sample.mp4'}]}))
    sample=Path(__file__).resolve().parents[3]/'assets/benchmarks/lichtv-2026-11-15/samples/home-u00.mp4'
    class Upload(io.BytesIO):
        def __enter__(self):return self
    def response(request,*args,**kwargs):
        return Upload(b'{"name":"owned-frame.png"}') if hasattr(request,'data') and request.data else sample.open('rb')
    monkeypatch.setattr('urllib.request.urlopen',response)
    assert runtime.director.ready(row) is True
    ready=json.loads(accounts.rows('SELECT payload FROM jobs WHERE id=?',(child['id'],))[0]['payload'])
    assert '_lichtv_dependency' not in ready and ready['input_values']['ref_image_8']=='owned-frame.png'
    assert '<Picture 9>' in ready['input_values']['prompt']
    saved=runtime.canvas.project(user['id'],project['id'])['nodes'][1]
    assert saved['images'][8]['id']==saved['continuity_frame']['asset_id']
    frame=runtime.director.frame(user['id'],parent['id'],'last',0)
    assert Path(frame['local_file']).read_bytes().startswith(b'\x89PNG')
    assert runtime.director.frame(user['id'],parent['id'],'last',0)['id']==frame['id']
    random=runtime.director.frame(user['id'],parent['id'],'random',23)
    assert random['source_key'].endswith(':random:23')
    assert two.post('/production/jobs/'+parent['id']+'/frame',json={'frame':'last'}).status_code==409


def test_failed_continuity_parent_refunds_only_child_once(env):
    one,two,studio,_=env;script,project=project_for(one);accounts=studio.app.state.accounts;user=one.get('/accounts/me').json()['user'];runtime=studio.app.state.account_runtime
    parent=accounts.create_job(user,{'workflow_id':TEXT_WORKFLOW,'prompt':'one','idempotency_key':'parent-failed'},{},5)
    child=accounts.create_job(user,{'workflow_id':REFERENCE_WORKFLOW,'prompt':'two','idempotency_key':'child-failed'},{'_lichtv_dependency':{'source_job_id':parent['id']}},5)
    accounts.finish(parent['id'],False)
    row=accounts.rows('SELECT * FROM jobs WHERE id=?',(child['id'],))[0]
    assert runtime.director.ready(row) is False and runtime.director.ready(row) is False
    assert one.get('/accounts/me').json()['user']['credits']==1_000


def test_paused_run_cannot_resume_over_another_active_run(env):
    one,two,studio,_=env;script,project=prepared(one,studio);provider(one)
    first=one.post('/production/runs',json={'project_id':project['id'],'idempotency_key':'resume-first-run'}).json()
    assert one.post('/production/runs/'+first['id']+'/pause',json={}).status_code==200
    second=one.post('/production/runs',json={'project_id':project['id'],'idempotency_key':'resume-second-run'}).json()
    assert one.post('/production/runs/'+first['id']+'/resume',json={}).status_code==409
    assert one.post('/production/runs/'+second['id']+'/pause',json={}).status_code==200
    assert one.post('/production/runs/'+first['id']+'/resume',json={}).status_code==200


def test_software_admin_excludes_billing_and_has_no_signup_bonus(env):
    one,two,studio,_=env;accounts=studio.app.state.accounts
    before=accounts.rows("SELECT value FROM counters WHERE name='registrations'")[0]['value']
    created=create_software_admin(accounts,'software-operator','private-long-password')
    assert created['role']=='software_admin' and created['credits']==0 and created['signup_seq'] is None
    assert accounts.rows("SELECT value FROM counters WHERE name='registrations'")[0]['value']==before
    client=TestClient(studio.app);token,csrf=accounts.new_session(created['id']);client.cookies.set(COOKIE,token);client.headers['X-LichTV-CSRF']=csrf
    assert client.get('/software/admin').status_code==200
    assert client.get('/accounts/admin').status_code==403
    body={'text_base_url':'https://example.com/v1','text_model':'sample-text','text_api_key':'do-not-leak','generation_paused':True}
    assert client.put('/software/admin',json=body).status_code==200
    assert 'do-not-leak' not in client.get('/software/admin').text
    assert 'do-not-leak' not in one.get('/library').text
    assert one.get('/library').json()['defaults']['text']['provider_id']=='platform-text'
    assert one.post('/accounts/jobs',json={'workflow_id':TEXT_WORKFLOW,'prompt':'test','idempotency_key':'paused-request'}).status_code==503
    assert one.get('/software/admin').status_code==403


def test_one_click_run_persists_and_stops_at_storyboard(env):
    one,two,studio,_=env;script,project=prepared(one,studio);user=one.get('/accounts/me').json()['user']
    # Reuse prepared assets and storyboard; no text/GPU fixture call is needed.
    one.put('/production/projects/'+project['id']+'/shots',json={'shots':[{'prompt':'母亲等待','asset_keys':[]}]})
    studio.app.state.story.mutate(user['id'],project['id'],lambda p:p['production_assets'][0].update(image_ids=['already-prepared']))
    body={'project_id':project['id'],'stop_after':'storyboard','idempotency_key':'persistent-run-one'}
    response=one.post('/production/runs',json=body);assert response.status_code==200,response.text
    run=response.json();runner=studio.app.state.production_runs
    assert one.post('/production/runs',json=body).json()['id']==run['id']
    assert two.post('/production/runs/'+run['id']+'/pause',json={}).status_code==404
    for _ in range(5):runner.tick(run['id'])
    result=one.get('/production/runs').json()['items'][0]
    assert result['status']=='done' and result['stage']=='video'
    assert one.get('/accounts/me').json()['user']['credits']==1_000


def test_one_click_credit_ceiling_blocks_paid_jobs(env):
    one,two,studio,_=env;script,project=prepared(one,studio);user=one.get('/accounts/me').json()['user']
    one.put('/production/projects/'+project['id']+'/shots',json={'shots':[{'prompt':'母亲等待','seconds':5,'asset_keys':[]}]})
    studio.app.state.story.mutate(user['id'],project['id'],lambda p:p['production_assets'][0].update(image_ids=['already-prepared']))
    run=one.post('/production/runs',json={'project_id':project['id'],'max_video_credits':1,'idempotency_key':'credit-cap-one'}).json()
    for _ in range(6):studio.app.state.production_runs.tick(run['id'])
    result=one.get('/production/runs').json()['items'][0]
    assert result['status']=='error' and '超过' in result['state']['error']
    assert one.get('/accounts/jobs').json()['items']==[]


def test_script_style_and_custom_skills_chain_to_storyboard_without_gpu(env):
    one,_,studio,patch=env
    provider(one)
    script=one.post('/scripts',json={'title':'归家','text':'第一场 厨房\n母亲端碗，望向门外。','style_id':'ink'}).json()
    project=one.post('/canvas/import-script',json={'script_id':script['id']}).json()['project']
    assert project['visual_style']['id']=='ink'
    novel=one.post('/documents/paste',json={'kind':'novel','title':'归家原著','text':'母亲在家等候。'}).json()
    calls=mocked(studio,patch,'第一场，母亲在家等候。')
    adapted=one.post('/adapt',json={'novel_id':novel['id'],'custom_skill':'留出两秒停顿'})
    assert adapted.is_success and adapted.json()['custom_skill_used']
    assert '留出两秒停顿' in calls[0][1]['messages'][0]['content']

    assets={'assets':[{'key':'mother','kind':'character','name':'母亲','description':'灰色短发'}]}
    lines=json.dumps({'type':'character','name':'母亲','desc':'灰色短发'},ensure_ascii=False)+'\n'+json.dumps(
        {'no':1,'duration':5,'prompt':full_prompt().replace('@母亲','@{mother}')},ensure_ascii=False)
    results=iter((assets,lines))
    seen=[]
    def respond(_,suffix,payload):
        seen.append(payload['messages'][0]['content'])
        value=next(results)
        return {'choices':[{'message':{'content':json.dumps(value,ensure_ascii=False) if isinstance(value,dict) else value},
                            'finish_reason':'stop'}]}
    studio.app.state.story_services['remote_json']=respond
    patch.setattr(studio,'remote_json',respond)
    run=one.post('/production/runs',json={'project_id':project['id'],'style_id':'ink','stop_after':'storyboard',
               'render_asset_images':False,'idempotency_key':'script-assets-shots','asset_skill':'强化服装信息',
               'storyboard_skill':'使用平视镜头'})
    assert run.is_success,run.text
    runner=studio.app.state.production_runs
    for _ in range(4):runner.tick(run.json()['id'])
    record=one.get('/production/runs').json()['items'][0]
    assert record['status']=='done' and record['stop_after']=='storyboard',record
    saved=studio.app.state.canvas.project(one.get('/accounts/me').json()['user']['id'],project['id'])
    assert saved['asset_custom_skill_used'] and saved['director_custom_skill_used']
    assert saved['nodes'][0]['asset_keys']==['mother']
    assert '强化服装信息' in seen[0] and '使用平视镜头' in seen[1]
    assert one.get('/accounts/jobs').json()['items']==[]


def test_storyboard_presets_crud_and_owner_scope(env):
    one,two,_,_=env
    path='/production/storyboard-presets'
    data={'name':'  对话节奏 ','mode':'time','shot_count':6,'seconds':5,'total_seconds':24,'custom_skill':'保留停顿'}
    first=one.post(path,json=data)
    assert first.status_code==201,first.text
    saved=first.json()
    assert saved['name']=='对话节奏'
    assert one.post(path,json=data).status_code==409
    second=one.post(path,json=data|{'name':'动作节奏'})
    assert second.status_code==201
    assert len(one.get(path).json()['items'])==2
    assert two.get(path).json()=={'items':[]}
    resource=path+'/'+saved['id']
    assert two.put(resource,json=data).status_code==404
    assert two.delete(resource).status_code==404
    assert one.put(resource,json=data|{'name':'近景对话','seconds':6}).json()['seconds']==6
    assert one.delete(resource).is_success
    assert one.get(path).json()['items']==[second.json()]


def test_storyboard_uses_saved_script_duration_and_canonical_asset_data(env):
    one,two,studio,patch=env
    provider(one)
    novel=one.post('/documents/paste',json={'kind':'novel','title':'归家','text':'母亲端着饭碗等待。'}).json()
    mocked(studio,patch,'第一场 厨房\n母亲端着饭碗等待。')
    response=one.post('/adapt',json={'novel_id':novel['id'],'episode_seconds':18,'style_id':'ink'})
    assert response.is_success,response.text
    script=response.json()
    project=one.post('/canvas/import-script',json={'script_id':script['id']}).json()['project']
    mocked(studio,patch,{'assets':[{'key':'mother','name':'母亲','kind':'character','description':'灰色短发，深蓝毛衣'}]})
    analyzed=one.post('/production/assets',json={'project_id':project['id'],'script_id':script['id']})
    assert analyzed.is_success,analyzed.text
    project=analyzed.json()['project']
    native=dict(project)
    native.pop('asset_extraction')
    native.pop('asset_skill')
    assert one.put('/gateway/api/h3-canvas/canvas',json={'projects':[native]}).is_success
    route='/production/projects/'+project['id']+'/storyboard-source'
    source=one.get(route).json()
    assert source['assets']['origin']=='current'
    assert source['assets']['skill']=='script-asset-designer'
    assert source['settings']['total_seconds']==18
    assert two.get(route).status_code==404
    rows=[{'type':'character','name':'母亲','desc':'白衣'},{'no':1,'duration':5,'prompt':full_prompt()},
          {'no':2,'duration':5,'prompt':full_prompt()}]
    calls=mocked(studio,patch,'\n'.join(json.dumps(row,ensure_ascii=False) for row in rows))
    preset=one.post('/production/storyboard-presets',
                    json={'name':'对白','custom_skill':'重视倾听反馈','total_seconds':18}).json()
    response=one.post('/production/storyboard',json={'project_id':project['id'],'skill_id':'h3-storyboard-director',
                                                    'preset_id':preset['id']})
    assert response.is_success,response.text
    data=response.json()['project']
    assert sum(node['api']['duration'] for node in data['nodes'])==18
    assert data['director_jsonl'][0]['desc']=='灰色短发，深蓝毛衣'
    assert data['storyboard_source']['preset']=={'id':preset['id'],'name':'对白'}
    messages=calls[-1][1]['messages']
    material=json.loads(messages[1]['content'])
    assert material['script']==script['text'] and material['script_plan']['target_seconds']==18
    assert material['assets'][0]['description']=='灰色短发，深蓝毛衣'
    assert '重视倾听反馈' in messages[0]['content']
