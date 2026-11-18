"""No GPU/merchant/real LLM calls: document inputs and the six-stage linkage."""
import importlib.util
import io
import json
from pathlib import Path
import sys

import pytest
from fastapi.testclient import TestClient
from PIL import Image

sys.path.insert(0,str(Path(__file__).parent))
import studio_accounts as accounts_module
from studio_story import SKILL_ID
from test_studio_canvas import plan
from studio_canvas import TEXT_WORKFLOW


@pytest.fixture
def env(tmp_path,monkeypatch):
    monkeypatch.setattr(accounts_module,'password_hash',lambda p:'test:'+p)
    monkeypatch.setattr(accounts_module,'password_valid',lambda p,h:h=='test:'+p)
    spec=importlib.util.spec_from_file_location('isolated_story',Path(__file__).with_name('studio_api.py'))
    studio=importlib.util.module_from_spec(spec);spec.loader.exec_module(studio);studio.ROOT=tmp_path
    catalog=tmp_path/'catalog.json';catalog.write_text(json.dumps([plan(TEXT_WORKFLOW,True),plan('API-B18-Qwenimage2.1')]))
    accounts_module.install(studio.app,tmp_path,'http://unused.invalid',catalog,start_worker=False)
    clients=[TestClient(studio.app),TestClient(studio.app)]
    for i,c in enumerate(clients):
        response=c.post('/accounts/register',json={'username':'story-user-'+str(i),'password':'long-password-123'}).json()
        c.headers['X-LichTV-CSRF']=response['csrf']
    return (*clients,studio,monkeypatch)


def provider(client):
    p=client.post('/providers',json={'name':'Test text','kind':'text','base_url':'https://example.com/v1','api_key':'private-test-key','models':['test-text']}).json()
    assert 'api_key' not in p
    assert client.put('/defaults',json={'kind':'text','provider_id':p['id'],'model':'test-text'}).status_code==200
    return p['id']


def mocked(studio,monkeypatch,content,finish='stop'):
    calls=[]
    def request(p,suffix,payload):
        calls.append((suffix,payload))
        return {'choices':[{'message':{'content':json.dumps(content,ensure_ascii=False) if isinstance(content,dict) else content},'finish_reason':finish}]}
    monkeypatch.setattr(studio,'remote_json',request);studio.app.state.story_services['remote_json']=request
    return calls


def project_for(client):
    script=client.post('/documents/paste',json={'kind':'script','title':'回家的饭','text':'第一场 厨房\n母亲端着饭碗，等待儿子回家。\n\n第二场 门口\n儿子放下行李，接过饭碗。'}).json()
    project=client.post('/canvas/import-script',json={'script_id':script['id']}).json()['project']
    return script,project


def test_folder_natural_sort_merge_and_paste_scope(env):
    one,two,studio,_=env
    response=one.post('/documents/import',data={'kind':'novel','mode':'merge','title':'归家'},files=[
        ('files',('归家/第10章.txt','十章正文'.encode())),('files',('归家/第2章.txt','二章正文'.encode()))])
    assert response.status_code==200
    item=response.json()['items'][0]
    assert item['text'].index('二章正文')<item['text'].index('十章正文')
    assert item['source_files']==['归家/第2章.txt','归家/第10章.txt']
    assert two.get('/novels/'+item['id']).status_code==404
    pasted=one.post('/documents/paste',json={'kind':'script','title':'直接导入','text':'母亲（压低声音）：回家吃饭。'}).json()
    assert pasted['text'].startswith('母亲') and two.get('/library').json()['scripts']==[]


def test_script_folder_separate_atomic_failure_and_paths(env):
    one,two,studio,_=env
    response=one.post('/documents/import',data={'kind':'script','mode':'separate'},files=[('files',('剧本/第2集.txt',b'scene two')),('files',('剧本/第1集.md',b'scene one'))])
    assert [s['title'] for s in response.json()['items']]==['第1集','第2集']
    before=one.get('/library').json()['scripts']
    assert one.post('/documents/import',data={'kind':'script','mode':'separate'},files=[('files',('ok.txt',b'content')),('files',('broken.docx',b'not docx'))]).status_code==400
    assert one.get('/library').json()['scripts']==before
    assert one.post('/documents/import',data={'kind':'novel'},files={'files':('../private.txt',b'secret')}).status_code==400
    assert one.post('/documents/paste',json={'kind':'script','title':'blank','text':'   '}).status_code==400


def test_skill_is_used_by_actual_adaptation_request(env):
    one,two,studio,monkeypatch=env;p=provider(one)
    novel=one.post('/documents/paste',json={'kind':'novel','title':'回家的饭','text':'母亲等儿子回家吃饭。'}).json()
    calls=mocked(studio,monkeypatch,'第一场 厨房\n母亲（语速慢下来，试探）：今晚回家吗？')
    response=one.post('/adapt',json={'novel_id':novel['id'],'provider_id':p,'model':'test-text','skill_id':SKILL_ID})
    assert response.status_code==200
    assert response.json()['novel_id']==novel['id'] and response.json()['skill_id']==SKILL_ID
    prompt=calls[0][1]['messages'][0]['content']
    assert '先听，再反应，再回应' in prompt and '样稿风格与表演示例' in prompt
    assert one.get('/story/skills').json()['items'][0]['sha256']
    assert two.post('/adapt',json={'novel_id':novel['id'],'provider_id':p,'model':'test-text'}).status_code==404


def test_truncated_or_invalid_skill_does_not_save_script(env):
    one,two,studio,monkeypatch=env;p=provider(one)
    novel=one.post('/documents/paste',json={'kind':'novel','title':'长篇','text':'原文'*20000}).json()
    calls=mocked(studio,monkeypatch,'unfinished',finish='length')
    body={'novel_id':novel['id'],'provider_id':p,'model':'test-text','source_start':0,'source_end':30000}
    assert one.post('/adapt',json=body).status_code==502
    assert one.get('/library').json()['scripts']==[]
    body['skill_id']='../../private';assert one.post('/adapt',json=body).status_code==404
    body['skill_id']=SKILL_ID;body['source_end']=40000
    assert one.post('/adapt',json=body).status_code==400


def test_assets_images_storyboard_video_and_export_order_linkage(env):
    one,two,studio,monkeypatch=env;provider(one);script,initial=project_for(one)
    assets={'assets':[{'key':'mother','kind':'character','name':'母亲','description':'六十岁，灰色短发，深蓝毛衣。'},{'key':'kitchen','kind':'location','name':'厨房','description':'木桌，暖光，白色饭碗。'}]}
    mocked(studio,monkeypatch,assets)
    response=one.post('/production/assets',json={'script_id':script['id']})
    assert response.status_code==200
    project=response.json()['project'];assert project['id']==initial['id']
    image=io.BytesIO();Image.new('RGB',(24,24),'green').save(image,format='PNG')
    image_id=one.post('/accounts/upload',files={'file':('mother.png',image.getvalue())}).json()['asset_id']
    assert one.post('/production/projects/'+project['id']+'/bind-asset',json={'image_id':image_id,'asset_key':'mother'}).status_code==200
    assert two.post('/production/projects/'+project['id']+'/bind-asset',json={'image_id':image_id,'asset_key':'mother'}).status_code==404
    mocked(studio,monkeypatch,{'shots':[{'title':'等待','prompt':'母亲将饭碗放在木桌上，目光转向门口。','seconds':5,'asset_keys':['mother','kitchen']},{'title':'回家','prompt':'母亲听见敲门，嘴角慢慢扬起。','seconds':5,'asset_keys':['mother']}]})
    project=one.post('/production/storyboard',json={'project_id':project['id'],'shot_count':2}).json()['project']
    assert project['storyboard_ready'] and len(project['storyboard_versions'])==1
    assert all(n['images'][0]['id']==image_id for n in project['nodes'])
    assert one.post('/canvas/import-script',json={'script_id':script['id']}).json()['project']['nodes']==project['nodes']
    runtime=studio.app.state.canvas.runtime;accounts=studio.app.state.accounts
    user=one.get('/accounts/me').json()['user']
    # Complete videos in reverse order; export order must still follow storyboard.
    for node in reversed(project['nodes']):
        job=accounts.create_job(user,{'workflow_id':TEXT_WORKFLOW,'idempotency_key':'video-'+node['id'],'prompt':node['prompt'],'project_id':project['id'],'scene_id':node['id'],'seconds':5},{},5)
        private=accounts.rows('SELECT * FROM jobs WHERE id=?',(job['id'],))[0]
        result=runtime.publish(private,{'results':[{'type':'video','url':'/output/'+node['id']+'.mp4'}]})
        accounts.finish(job['id'],True,result)
    videos=one.get('/production/projects/'+project['id']+'/videos').json()
    assert [v['scene_id'] for v in videos['items']]==[n['id'] for n in project['nodes']]
    assert videos['completed_shots']==2
    assert all(v['url'].startswith('/studio-api/accounts/media/') for v in videos['items'])
    assert two.get('/production/projects/'+project['id']+'/videos').status_code==404


def test_generated_asset_auto_binds_to_all_using_shots(env):
    one,two,studio,monkeypatch=env;script,project=project_for(one)
    asset={'key':'mother','kind':'character','name':'母亲','description':'灰色短发'}
    assert one.put('/production/projects/'+project['id']+'/assets',json={'items':[asset]}).status_code==200
    shot={'prompt':'母亲轻轻放下饭碗。','seconds':5,'asset_keys':['mother']}
    assert one.put('/production/projects/'+project['id']+'/shots',json={'shots':[shot,shot]}).status_code==200
    body={'project_id':project['id'],'asset_keys':['mother'],'idempotency_key':'asset-request-one'}
    response=one.post('/production/asset-jobs',json=body);assert response.status_code==200
    job=response.json()['items'][0];assert job['cost']==0 and job['context']['asset_key']=='mother'
    assert one.post('/production/asset-jobs',json=body).json()==response.json()
    runtime=studio.app.state.canvas.runtime;accounts=studio.app.state.accounts
    private=accounts.rows('SELECT * FROM jobs WHERE id=?',(job['id'],))[0]
    result=runtime.publish(private,{'results':[{'type':'image','url':'/output/mother.png'}]})
    accounts.finish(job['id'],True,result);studio.app.state.canvas.published(private,result)
    restored=studio.app.state.canvas.project(one.get('/accounts/me').json()['user']['id'],project['id'])
    image_id=restored['production_assets'][0]['image_ids'][0]
    assert all(n['images'][0]['id']==image_id for n in restored['nodes'])
    # A canvas autosave based on a stale browser copy must not erase a newly
    # completed asset image or its storyboard references.
    stale=json.loads(json.dumps(restored))
    stale['production_assets'][0]['image_ids']=[]
    for node in stale['nodes']:node['images']=[None]*9;node.pop('production_refs',None)
    response=one.put('/gateway/api/h3-canvas/canvas',json={'projects':[stale]})
    assert response.status_code==200
    saved=studio.app.state.canvas.project(one.get('/accounts/me').json()['user']['id'],project['id'])
    assert saved['production_assets'][0]['image_ids']==[image_id]
    assert all(n['images'][0]['id']==image_id for n in saved['nodes'])


def test_invalid_model_output_or_foreign_asset_never_overwrites_storyboard(env):
    one,two,studio,monkeypatch=env;provider(one);script,project=project_for(one)
    asset={'key':'mother','kind':'character','name':'母亲','description':'灰色短发'}
    one.put('/production/projects/'+project['id']+'/assets',json={'items':[asset]})
    before=studio.app.state.canvas.project(one.get('/accounts/me').json()['user']['id'],project['id'])['nodes']
    mocked(studio,monkeypatch,{'shots':[{'prompt':'unregistered','asset_keys':['unknown']}]})
    assert one.post('/production/storyboard',json={'project_id':project['id']}).status_code==422
    assert studio.app.state.canvas.project(one.get('/accounts/me').json()['user']['id'],project['id'])['nodes']==before
    assert two.put('/production/projects/'+project['id']+'/assets',json={'items':[asset]}).status_code==404
    assert one.put('/production/projects/'+project['id']+'/shots',json={'shots':[{'prompt':'one','asset_keys':['unknown']}]}).status_code==422


def test_missing_text_model_has_actionable_error(env):
    one,two,studio,monkeypatch=env;script,project=project_for(one)
    response=one.post('/production/assets',json={'script_id':script['id']})
    assert response.status_code==400 and '文本模型' in response.json()['detail']


def test_unchecking_asset_removes_automatic_ref_but_keeps_manual_upload(env):
    one,two,studio,_=env;script,project=project_for(one)
    spec={'key':'mother','kind':'character','name':'母亲','description':'灰色短发'}
    one.put('/production/projects/'+project['id']+'/assets',json={'items':[spec]})
    raw=io.BytesIO();Image.new('RGB',(24,24),'green').save(raw,format='PNG')
    uploaded=one.post('/accounts/upload',files={'file':('mother.png',raw.getvalue())}).json()
    one.post('/production/projects/'+project['id']+'/bind-asset',json={'image_id':uploaded['asset_id'],'asset_key':'mother'})
    saved=one.put('/production/projects/'+project['id']+'/shots',json={'shots':[{'prompt':'母亲放下饭碗','asset_keys':['mother']}]}).json()['project']
    node=saved['nodes'][0];assert node['images'][0]['id']==uploaded['asset_id']
    saved=one.put('/production/projects/'+project['id']+'/shots',json={'shots':[{'id':node['id'],'prompt':'木桌上的饭碗','asset_keys':[]}]}).json()['project']
    assert not any(saved['nodes'][0]['images'])
    assert saved['nodes'][0]['api']['workflowId']==TEXT_WORKFLOW
