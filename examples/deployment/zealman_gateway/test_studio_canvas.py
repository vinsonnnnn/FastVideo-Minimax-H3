"""Canvas ownership, lazy uploads, batch billing and script asset regression tests."""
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
from studio_canvas import TEXT_WORKFLOW, REFERENCE_WORKFLOW


def image_bytes():
    data=io.BytesIO();Image.new('RGB',(32,32),'green').save(data,format='PNG');return data.getvalue()


def plan(identifier,video=False,reference=False):
    inputs={'prompt':'','ref_image_0':'','ref_image_1':'','ref_image_2':'','seconds':5,'aspect_ratio':'16:9 (Widescreen)'}
    return {'id':identifier,'category':'H3视频' if video else '图像','duration_key':'1:seconds' if video else None,'reference_required':reference,
            'input_values':inputs,'workflow_template':{'1':{'class_type':'Test','inputs':dict(inputs)},'_api_config':{
                'enabledParams':{'1:'+key:True for key in inputs},'apiNames':{'1:'+key:key for key in inputs},'formValues':{}}}}


@pytest.fixture
def env(tmp_path,monkeypatch):
    monkeypatch.setattr(accounts_module,'password_hash',lambda password:'test:'+password)
    monkeypatch.setattr(accounts_module,'password_valid',lambda password,stored:stored=='test:'+password)
    spec=importlib.util.spec_from_file_location('isolated_canvas_studio',Path(__file__).with_name('studio_api.py'))
    studio=importlib.util.module_from_spec(spec);spec.loader.exec_module(studio);studio.ROOT=tmp_path
    catalog=tmp_path/'catalog.json';catalog.write_text(json.dumps([plan(TEXT_WORKFLOW,True),plan(REFERENCE_WORKFLOW,True,True),plan('API-B18-Qwenimage2.1')]))
    accounts_module.install(studio.app,tmp_path,'http://gpu-not-required.invalid',catalog,start_worker=False)
    clients=[TestClient(studio.app),TestClient(studio.app)]
    for index,client in enumerate(clients):
        result=client.post('/accounts/register',json={'username':'canvas-member-'+str(index),'password':'long-password-123'}).json()
        client.headers['X-LichTV-CSRF']=result['csrf']
    return (*clients,studio.app)


def imported(client):
    script=client.post('/scripts',json={'title':'Two scenes','text':'第一场 · 林间\n旅人走进树林。\n\n第二场 · 溪流\n旅人在溪水边停下。'}).json()
    result=client.post('/canvas/import-script',json={'script_id':script['id']})
    assert result.status_code==200
    return script,result.json()['project']


def test_native_canvas_health_complete_defaults_and_owner_isolation(env):
    one,two,app=env
    with TestClient(app) as anonymous:
        assert anonymous.get('/gateway/api/health').json()['success'] is True
        assert anonymous.get('/gateway/api/h3-canvas').status_code==401
    defaults=one.get('/gateway/api/h3-canvas').json()['files']
    assert set(defaults)=={'canvas','config','history','queue','queueHeld','active','media','cast','params','theme'}
    _,project=imported(one)
    assert two.get('/gateway/api/h3-canvas').json()['files']['canvas']['projects']==[]
    assert two.post('/canvas/bind',json={'asset_id':'0'*32,'project_id':project['id'],'scene_id':project['nodes'][0]['id']}).status_code==404
    assert one.put('/gateway/api/h3-canvas/../../secrets',json={}).status_code in (403,404)
    assert one.put('/gateway/api/h3-canvas/canvas',json={'projects':[{}]}).status_code==422
    assert one.put('/gateway/api/h3-canvas/config',json={'apiUrl':'https://evil.example','autodlToken':'secret','mirrorHosts':[]}).status_code==200
    config=one.get('/gateway/api/h3-canvas').json()['files']['config']
    assert config['apiUrl']=='http://testserver' and config['autodlToken']==''


def test_script_import_is_idempotent_and_keeps_manual_edits(env):
    one,two,app=env;script,project=imported(one)
    assert len(project['nodes'])==2
    assert all(n['api']['workflowId']==TEXT_WORKFLOW for n in project['nodes'])
    project['nodes'][0]['prompt']='My manual camera direction'
    one.put('/gateway/api/h3-canvas/canvas',json={'projects':[project]})
    again=one.post('/canvas/import-script',json={'script_id':script['id']}).json()
    assert again['project']['id']==project['id'] and again['added']==0
    assert len(again['project']['nodes'])==2
    assert again['project']['nodes'][0]['prompt']=='My manual camera direction'
    assert two.post('/canvas/import-script',json={'script_id':script['id']}).status_code==404


def test_upload_is_local_without_gpu_and_foreign_assets_are_hidden(env,monkeypatch):
    one,two,app=env
    monkeypatch.setattr('urllib.request.urlopen',lambda *args,**kwargs:pytest.fail('Upload must not need GPU'))
    result=one.post('/gateway/api/comfy/upload/file',files={'file':('reference.jpg',image_bytes(),'image/png')})
    assert result.status_code==200
    asset=result.json();assert asset['name'].startswith('asset_') and asset['name'].endswith('.png')
    path=asset['url'].removeprefix('/studio-api')
    assert one.get(path).content==image_bytes()
    assert two.get(path).status_code==404
    assert one.get('/gateway/api/comfy/view',params={'filename':asset['name']}).status_code==200
    assert two.get('/gateway/api/comfy/view',params={'filename':asset['name']}).status_code==404
    listing=one.get('/gateway/api/concurrent/input-assets?type=image').json()
    assert listing['success'] and listing['assets'][0]['localPath']==asset['name']
    assert two.get('/canvas/assets').json()['items']==[]
    assert one.post('/accounts/upload',files={'file':('broken.png',b'not an image','image/png')}).status_code==422


def test_owned_reference_lazy_sync_and_foreign_reference_never_charged(env,monkeypatch):
    one,two,app=env
    asset=one.post('/accounts/upload',files={'file':('ref.png',image_bytes())}).json()
    def offline(*args,**kwargs):raise OSError('offline')
    monkeypatch.setattr('urllib.request.urlopen',offline)
    body={'workflow_id':REFERENCE_WORKFLOW,'prompt':'旅人在树林中行走','seconds':5,'image':asset['name'],'idempotency_key':'offline-request'}
    assert one.post('/accounts/jobs',json=body).status_code==502
    assert two.post('/accounts/jobs',json=body).status_code==403
    assert one.get('/accounts/me').json()['user']['credits']==1_000_000
    class Upload:
        def __enter__(self):return io.BytesIO(b'{"name":"gpu-owned-ref.png"}')
        def __exit__(self,*args):pass
    monkeypatch.setattr('urllib.request.urlopen',lambda *args,**kwargs:Upload())
    response=one.post('/accounts/jobs',json=body)
    assert response.status_code==200 and response.json()['cost']==10
    assert one.get('/accounts/me').json()['user']['credits']==999_990


def test_asset_jobs_auto_bind_each_scene_and_do_not_leak(env):
    one,two,app=env;script,project=imported(one)
    body={'project_id':project['id'],'scene_ids':[n['id'] for n in project['nodes']],'idempotency_key':'asset-batch-123'}
    created=one.post('/canvas/image-jobs',json=body)
    assert created.status_code==200
    assert len(created.json()['items'])==2
    assert all(j['cost']==0 and j['context']['script_id']==script['id'] for j in created.json()['items'])
    assert one.post('/canvas/image-jobs',json=body).json()==created.json()
    assert two.post('/canvas/image-jobs',json=body).status_code==404
    accounts,runtime=app.state.accounts,app.state.canvas.runtime
    for index,job in enumerate(created.json()['items']):
        private=accounts.rows('SELECT * FROM jobs WHERE id=?',(job['id'],))[0]
        published=runtime.publish(private,{'success':True,'pending':False,'results':[{'type':'image','url':'/output/scene'+str(index)+'.png'}]})
        accounts.finish(job['id'],True,published)
        app.state.canvas.published(private,published)
    assets=one.get('/canvas/assets').json()['items'];assert len(assets)==2
    restored=one.get('/gateway/api/h3-canvas').json()['files']['canvas']['projects'][0]
    for node in restored['nodes']:
        assert node['api']['workflowId']==REFERENCE_WORKFLOW
        assert sum(bool(i) for i in node['images'])==1
        asset=next(a for a in assets if a['id']==node['images'][0]['id'])
        assert asset['links'][0]['scene_id']==node['id']
    assert two.get('/canvas/assets').json()['items']==[]
    assert one.get('/canvas/assets').json()['items']==assets


def test_native_batch_accepts_multiple_owned_references_with_same_billing(env,monkeypatch):
    one,two,app=env
    refs=[one.post('/accounts/upload',files={'file':(f'ref{i}.png',image_bytes())}).json()['name'] for i in range(2)]
    user=one.get('/accounts/me').json()['user']
    for i,ref in enumerate(refs):
        asset=app.state.canvas.asset(user['id'],ref)
        with app.state.accounts.transaction() as db:
            name='gpu_ref_'+str(i)+'.png'
            db.execute('UPDATE canvas_assets SET input_name=? WHERE id=?',(name,asset['id']))
            db.execute("INSERT INTO media VALUES(?,?,?,'input',NULL)",(str(i)*32,user['id'],name))
    response=one.post('/gateway/api/workflow/generate',json={'workflow_id':REFERENCE_WORKFLOW,'input_values':{'prompt':'参考图一和二中的旅人','ref_image_0':refs[0],'ref_image_2':refs[1],'seconds':5},'client_id':'native-batch-one'})
    assert response.status_code==200 and response.json()['success'] and response.json()['cost']==10
    row=app.state.accounts.rows('SELECT payload FROM jobs WHERE id=?',(response.json()['prompt_id'],))[0]
    values=json.loads(row['payload'])['input_values']
    assert [values['ref_image_'+str(i)] for i in range(3)]==['gpu_ref_0.png','','gpu_ref_1.png']
    assert one.get('/gateway/api/tasks/stats').json()['stats']['byStatus']['queued']==1
    assert one.post('/gateway/api/comfy/proxy/prompt',json={}).status_code==403


def test_native_client_session_can_submit_distinct_shots_idempotently(env):
    one,two,app=env
    common={'workflow_id':TEXT_WORKFLOW,'client_id':'same-native-host-session'}
    jobs=[]
    for index in range(2):
        body={**common,'input_values':{'prompt':'Shot '+str(index),'seconds':5},'idempotency_key':'native-shot-'+str(index)}
        response=one.post('/gateway/api/workflow/generate',json=body)
        assert response.status_code==200 and response.json()['success']
        assert one.post('/gateway/api/workflow/generate',json=body).json()==response.json()
        jobs.append(response.json()['prompt_id'])
    assert len(set(jobs))==2
    assert one.get('/accounts/me').json()['user']['credits']==999_980
