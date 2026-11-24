"""Asset Skill, owner-scoped image creation, and selectable reference frames."""
import copy
import io
import json
from pathlib import Path

import pytest
from PIL import Image

from test_studio_story import env, mocked, project_for, provider
from test_studio_canvas import plan
from studio_canvas import REFERENCE_WORKFLOW, TEXT_WORKFLOW
from studio_accounts import Generation


def upload(client, color='green'):
    data=io.BytesIO();Image.new('RGB',(32,24),color).save(data,format='PNG')
    return client.post('/accounts/upload',files={'file':('picture.png',data.getvalue())}).json()['asset_id']


def asset(key='mother',kind='character',name='母亲'):
    return {'key':key,'kind':kind,'name':name,'description':'灰色短发，蓝色毛衣。','prompt':'安静的完整外观设定'}


def test_asset_skill_uses_original_reference_selected_style_and_keeps_source(env):
    one,two,studio,monkeypatch=env;provider(one);script,project=project_for(one)
    one.put('/production/projects/'+project['id']+'/style',json={'style_id':'ink'})
    before=copy.deepcopy(project['nodes'])
    calls=mocked(studio,monkeypatch,{'assets':[asset(),asset('kitchen','location','厨房'),asset('bowl','prop','白碗')]})
    result=one.post('/production/assets',json={'script_id':script['id'],'project_id':project['id']})
    assert result.status_code==200,result.text
    p=result.json()['project'];assert p['asset_skill']=='script-asset-designer'
    assert [{k:v for k,v in node.items() if k not in ('asset_keys','production_refs')} for node in p['nodes']]==before
    assert set(p['nodes'][0]['asset_keys'])=={'mother','kitchen'}
    assert p['visual_style']['prompt'] in calls[0][1]['messages'][0]['content']
    assert '仅输出assets JSON' in calls[0][1]['messages'][0]['content'] and '资产 @引用规则' in calls[0][1]['messages'][0]['content']
    assert len(p['production_assets'])==3 and one.get('/accounts/jobs').json()['items']==[]
    assert one.get('/library').json()['scripts'][0]['text']==script['text']
    assert two.post('/production/assets',json={'script_id':script['id'],'project_id':project['id']}).status_code==404
    assert any(s['id']=='script-asset-designer' for s in one.get('/story/skills').json()['items'])


def test_extraction_merges_stable_identity_images_aliases_and_keeps_other_assets(env):
    one,two,studio,monkeypatch=env;provider(one);script,p=project_for(one);image=upload(one)
    one.put('/production/projects/'+p['id']+'/assets',json={'items':[dict(asset(),aliases=['阿妈']),asset('bowl','prop','白碗')]})
    one.post('/production/projects/'+p['id']+'/bind-asset',json={'image_id':image,'asset_key':'mother'})
    one.put('/production/projects/'+p['id']+'/shots',json={'shots':[{'prompt':'@母亲 拿起 @白碗','asset_keys':['mother','bowl']}]})
    mocked(studio,monkeypatch,{'assets':[asset('new_model_key','character','阿妈')]})
    r=one.post('/production/assets',json={'script_id':script['id'],'project_id':p['id']});assert r.status_code==200,r.text
    p=r.json()['project'];assert len(p['production_assets'])==2
    mother=p['production_assets'][0];assert mother['key']=='mother' and mother['name']=='母亲' and mother['image_ids']==[image]
    assert '阿妈' in mother['aliases'] and p['nodes'][0]['asset_keys']==['mother','bowl']


@pytest.mark.parametrize('bad',[{'assets':[]},{'assets':[asset(name='母 亲')]},{'assets':[asset(),asset('another')]},{'shots':[{'prompt':'not assets'}]}])
def test_bad_asset_skill_preserves_saved_assets_and_nodes(env,bad):
    one,two,studio,monkeypatch=env;provider(one);script,p=project_for(one)
    one.put('/production/projects/'+p['id']+'/assets',json={'items':[asset()]})
    before=studio.app.state.canvas.project(one.get('/accounts/me').json()['user']['id'],p['id'])
    mocked(studio,monkeypatch,bad)
    assert one.post('/production/assets',json={'script_id':script['id'],'project_id':p['id']}).status_code==502
    after=studio.app.state.canvas.project(one.get('/accounts/me').json()['user']['id'],p['id']);assert after==before


def test_independent_image_space_needs_no_script_or_text_provider_and_is_owned(env):
    one,two,studio,_=env;r=one.post('/production/image-project',json={'title':'纯图片创作','style_id':'ink'});assert r.status_code==200
    p=r.json()['project'];assert not p.get('script_id') and p['nodes']==[] and p['visual_style']['id']=='ink'
    assert one.put('/production/projects/'+p['id']+'/assets',json={'items':[asset()]}).status_code==200
    body={'project_id':p['id'],'asset_keys':['mother'],'workflow_id':'API-B18-Qwenimage2.1','idempotency_key':'standalone-picture'}
    r=one.post('/production/asset-jobs',json=body);assert r.status_code==200,r.text
    assert r.json()['items'][0]['cost']==0 and r.json()['items'][0]['context']['asset_key']=='mother'
    assert one.post('/production/asset-jobs',json=body).json()['items'][0]['id']==r.json()['items'][0]['id']
    assert two.post('/production/asset-jobs',json=body).status_code==404
    assert one.get('/library').json()['scripts']==[]


def test_image_inputs_require_capable_workflow_and_owner_before_queueing(env,monkeypatch):
    one,two,studio,_=env;_,p=project_for(one);image=upload(one);foreign=upload(two,'blue')
    path='/production/projects/'+p['id']+'/assets'
    t2i=studio.app.state.account_runtime.catalog[1]
    for n in range(3):t2i['workflow_template']['_api_config']['enabledParams']['1:ref_image_'+str(n)]=False
    assert one.put(path,json={'items':[dict(asset(),reference_ids=[foreign])]}).status_code==404
    assert one.put(path,json={'items':[dict(asset(),reference_ids=[image])]}).status_code==200
    body={'project_id':p['id'],'asset_keys':['mother'],'workflow_id':'API-B18-Qwenimage2.1','idempotency_key':'reference-asset-job'}
    assert one.post('/production/asset-jobs',json=body).status_code==422
    assert one.get('/accounts/jobs').json()['items']==[]
    runtime=studio.app.state.account_runtime;reference=plan('API-IMAGE-REF',False,True)
    for n in (1,2):reference['workflow_template']['_api_config']['enabledParams']['1:ref_image_'+str(n)]=False
    runtime.catalog.append(reference)
    workflows=one.get('/production/image-workflows').json()['items'];assert next(w for w in workflows if w['id']=='API-IMAGE-REF')['reference_slots']==1
    def opened(request,*args,**kwargs):return io.BytesIO(b'{"name":"owned-input.png"}')
    monkeypatch.setattr('urllib.request.urlopen',opened)
    body['workflow_id']='API-IMAGE-REF';r=one.post('/production/asset-jobs',json=body);assert r.status_code==200,r.text
    payload=json.loads(studio.app.state.accounts.rows('SELECT payload FROM jobs WHERE id=?',(r.json()['items'][0]['id'],))[0]['payload'])
    assert payload['input_values']['ref_image_0']=='owned-input.png'


def test_primary_image_selection_syncs_referencing_shots_and_rejects_foreign(env):
    one,two,studio,_=env;_,p=project_for(one);first=upload(one);last=upload(one,'blue');foreign=upload(two,'red')
    one.put('/production/projects/'+p['id']+'/assets',json={'items':[asset()]})
    for image in [first,last]:assert one.post('/production/projects/'+p['id']+'/bind-asset',json={'image_id':image,'asset_key':'mother'}).status_code==200
    one.put('/production/projects/'+p['id']+'/shots',json={'shots':[{'prompt':'母亲等待','asset_keys':['mother']}]})
    path='/production/projects/'+p['id']+'/assets/mother/primary'
    assert one.put(path,json={'image_id':foreign}).status_code==404
    r=one.put(path,json={'image_id':first});assert r.status_code==200
    p=r.json()['project'];assert p['production_assets'][0]['image_ids']==[last,first] and p['nodes'][0]['production_refs']['mother']==first


def test_selected_style_is_used_in_real_adaptation_and_carried_to_assets(env):
    one,two,studio,monkeypatch=env;provider(one)
    novel=one.post('/documents/paste',json={'kind':'novel','title':'水墨家书','text':'母亲打开一封信。'}).json()
    calls=mocked(studio,monkeypatch,'第一场 厨房\n母亲看着家书。')
    r=one.post('/adapt',json={'novel_id':novel['id'],'provider_id':one.get('/library').json()['defaults']['text']['provider_id'],'model':'test-text','style_id':'ink'})
    assert r.status_code==200,r.text
    script=r.json();assert script['visual_style']['id']=='ink' and script['visual_style']['prompt'] in calls[0][1]['messages'][0]['content']
    p=one.post('/canvas/import-script',json={'script_id':script['id']}).json()['project'];assert p['visual_style']['id']=='ink'


def reference_setup(env):
    one,two,studio,_=env;_,project=project_for(one);runtime=studio.app.state.account_runtime;accounts=studio.app.state.accounts;user=one.get('/accounts/me').json()['user']
    ref=plan(REFERENCE_WORKFLOW,True,True);config=ref['workflow_template']['_api_config'];config['enabledParams']['1:ref_image_8']=True;config['apiNames']['1:ref_image_8']='ref_image_8';ref['input_values']['ref_image_8']='';ref['workflow_template']['1']['inputs']['ref_image_8']='';runtime.catalog.append(ref)
    job=accounts.create_job(user,{'workflow_id':TEXT_WORKFLOW,'prompt':'source','project_id':project['id'],'scene_id':project['nodes'][0]['id'],'idempotency_key':'source-for-scrub'},{},5)
    row=accounts.rows('SELECT * FROM jobs WHERE id=?',(job['id'],))[0]
    accounts.finish(job['id'],True,runtime.publish(row,{'results':[{'type':'video','url':'/output/sample.mp4'}]}))
    return project,user,job,runtime,accounts


def test_uploaded_reference_works_without_source_video_and_owner_is_enforced(env,monkeypatch):
    one,two,studio,_=env;project,user,job,runtime,accounts=reference_setup(env);image=upload(one);foreign=upload(two,'red');node=project['nodes'][0]
    base=f"/production/projects/{project['id']}/shots/{node['id']}"
    assert one.put(base+'/continuity',json={'enabled':True,'frame':'upload','reference_asset_id':foreign}).status_code==404
    assert one.put(base+'/continuity',json={'enabled':True,'frame':'upload','reference_asset_id':image}).status_code==200
    r=one.post(base+'/prepare-reference',json={});assert r.status_code==200,r.text
    assert r.json()['project']['nodes'][0]['images'][8]['id']==image
    assert two.get(base+'/reference-sources').status_code==404
    monkeypatch.setattr('urllib.request.urlopen',lambda *a,**k:io.BytesIO(b'{"name":"custom-frame.png"}'))
    body=Generation(workflow_id=REFERENCE_WORKFLOW,prompt='first shot',project_id=project['id'],scene_id=node['id'],idempotency_key='fixed-upload-ref')
    payload,seconds=runtime.prepare(body,user);assert '_lichtv_dependency' not in payload and payload['input_values']['ref_image_8']=='custom-frame.png'


def test_time_selection_uses_real_video_precise_frame_cache_and_blocks_future(env,monkeypatch):
    one,two,studio,_=env;project,user,job,runtime,accounts=reference_setup(env);target=project['nodes'][1];source=project['nodes'][0];base=f"/production/projects/{project['id']}/shots/{target['id']}"
    sample=Path(__file__).resolve().parents[3]/'assets/benchmarks/lichtv-2026-11-15/samples/home-u00.mp4'
    monkeypatch.setattr(runtime,'open_media',lambda *a,**k:sample.open('rb'))
    sources=one.get(base+'/reference-sources').json()['items'];assert len(sources)==1 and sources[0]['job_id']==job['id']
    body={'enabled':True,'frame':'at','source_node_id':source['id'],'source_job_id':job['id'],'timestamp':1.234}
    assert one.put(base+'/continuity',json=body).status_code==200
    r=one.post(base+'/prepare-reference',json={});assert r.status_code==200,r.text
    frame=r.json()['project']['nodes'][1]['continuity_frame'];assert frame['timestamp']==1.234 and frame['source_job_id']==job['id']
    first=runtime.director.frame(user['id'],job['id'],'at',0,1.234);assert first['id']==frame['asset_id']
    another=runtime.director.frame(user['id'],job['id'],'at',0,.2);assert first['id']!=another['id'] and Path(first['local_file']).read_bytes()!=Path(another['local_file']).read_bytes()
    assert two.post('/production/jobs/'+job['id']+'/frame',json={'frame':'at','timestamp':1}).status_code==409
    assert one.put(base+'/continuity',json={**body,'timestamp':'nan'}).status_code==422
    assert one.put(base+'/continuity',json={**body,'timestamp':-1}).status_code==422
    assert one.put(base+'/continuity',json={**body,'source_node_id':target['id']}).status_code==422
    assert one.post('/production/jobs/'+job['id']+'/frame',json={'frame':'at','timestamp':59}).status_code==422


def test_image_workflow_list_excludes_tools_without_prompt_and_maps_multi_inputs(env):
    one,two,studio,monkeypatch=env;runtime=studio.app.state.account_runtime;accounts=studio.app.state.accounts;user=one.get('/accounts/me').json()['user']
    tool=plan('IMAGE-TOOL');tool['workflow_template']['_api_config']['enabledParams']['1:prompt']=False;runtime.catalog.append(tool)
    assert 'IMAGE-TOOL' not in {w['id'] for w in one.get('/production/image-workflows').json()['items']}
    multi=plan('IMAGE-MULTI',False,True);cfg=multi['workflow_template']['_api_config']
    for n in (1,2):cfg['enabledParams']['1:ref_image_'+str(n)]=False
    multi['workflow_template']['2']={'class_type':'OptionalImage','inputs':{'image':'','enabled':True}}
    cfg['enabledParams'].update({'2:image':True,'2:enabled':True});cfg['apiNames'].update({'2:image':'second_image','2:enabled':'second_enabled'})
    multi['workflow_template']['6:3']={'class_type':'Seed','inputs':{'seed':123}}
    cfg['enabledParams']['6:3:seed']=True
    cfg['apiNames']['6:3:seed']='nested_seed'
    multi['input_values']['nested_seed']=123
    runtime.catalog.append(multi)
    with accounts.transaction() as db:
        for n,path in enumerate(['first.png','second.png']):db.execute("INSERT INTO media VALUES(?,?,?,'input',NULL)",(str(n)*32,user['id'],path))
    body=Generation(workflow_id='IMAGE-MULTI',prompt='two image references',images=['first.png','second.png'],idempotency_key='two-asset-refs')
    payload,_=runtime.prepare(body,user)
    assert payload['input_values']['ref_image_0']=='first.png' and payload['input_values']['second_image']=='second.png'
    assert payload['workflow_template']['2']['inputs']['enabled'] is True
    assert isinstance(payload['workflow_template']['6:3']['inputs']['seed'],int)
    monkeypatch.setattr(runtime.fleet,'upload_reference',lambda owner,value,node:value)
    bound = runtime.fleet.bind_payload(runtime.fleet.nodes()[0], {
        'payload':json.dumps(payload), 'user_id':user['id'], 'workflow':'IMAGE-MULTI', 'seconds':0})
    assert bound['workflow_template']['6:3']['inputs']['seed'] == payload['input_values']['nested_seed']
    assert bound['input_values']['second_image']=='second.png'
    overflow = one.post('/accounts/jobs', json={**body.model_dump(), 'images':['first.png','second.png','extra.png']})
    assert overflow.status_code == 422
    assert '最多支持 2 张参考图' in overflow.json()['detail']
    payload,_=runtime.prepare(body.model_copy(update={'images':['first.png']}),user)
    assert payload['input_values']['second_image']=='' and payload['workflow_template']['2']['inputs']['enabled'] is False


def test_selected_reference_stays_in_reserved_slot_when_assets_resync(env):
    one,two,studio,_=env;project,user,job,runtime,accounts=reference_setup(env);image=upload(one);identity=upload(one,'blue');node=project['nodes'][1]
    one.put('/production/projects/'+project['id']+'/assets',json={'items':[asset()]})
    one.post('/production/projects/'+project['id']+'/bind-asset',json={'asset_key':'mother','image_id':identity})
    base=f"/production/projects/{project['id']}/shots/{node['id']}"
    one.put(base+'/continuity',json={'enabled':True,'frame':'upload','reference_asset_id':image});one.post(base+'/prepare-reference',json={})
    r=one.put('/production/projects/'+project['id']+'/shots',json={'shots':[{'id':n['id'],'prompt':'母亲走进厨房','asset_keys':['mother']} for n in project['nodes']]})
    assert r.status_code==200,r.text
    images=r.json()['project']['nodes'][1]['images'];assert images[8]['id']==image and sum(bool(i and i['id']==image) for i in images)==1
