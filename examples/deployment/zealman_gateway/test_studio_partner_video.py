"""Customer contract tests and the real Studio queue adapter with offline media fixtures."""
import concurrent.futures
import hashlib
import importlib.util
import io
import json
import time
from argparse import Namespace
from pathlib import Path
from urllib.parse import urlsplit

import pytest
from fastapi import FastAPI, HTTPException
from fastapi.testclient import TestClient
from PIL import Image

from manage_partner_video import provision
from studio_accounts import install
from studio_partner_runner import (
    Runner, StudioExecutor, Upstream, callback_step, recover_worker_leases, send_webhook, signing_key, webhook_signature,
)

HERE=Path(__file__).parent
SAMPLE=HERE.parents[2]/'assets/benchmarks/lichtv-2026-11-15/samples/home-u00.mp4'


def fake_plan(identifier, reference, count=0):
    inputs={'prompt':'','seconds':5,'aspect_ratio':'16:9 (Widescreen)','megapixels':.9,'noise_seed':0}
    inputs.update({f'ref_image_{i}':'' for i in range(count)})
    conf={'enabledParams':{'1:'+key:True for key in inputs},'apiNames':{'1:'+key:key for key in inputs},'formValues':{}}
    return {'id':identifier,'category':'H3','duration_key':'1:seconds','reference_required':reference,
            'input_values':inputs,'workflow_template':{'1':{'class_type':'Test','inputs':dict(inputs)},'_api_config':conf}}


@pytest.fixture
def env(tmp_path,monkeypatch):
    monkeypatch.setattr('manage_partner_video.password_hash',lambda _: 'fixture-password-disabled')
    config=json.loads((HERE/'partner-video.example.json').read_text())
    config.update(signing_secret='ef'*32,result_ttl_seconds=60)
    (tmp_path/'partner-video.json').write_text(json.dumps(config))
    plans=[]
    for profile in config['workflows'].values():
        if profile.get('text_workflow'):
            plans.append(fake_plan(profile['text_workflow'],False))
        plans.append(fake_plan(profile['reference_workflow'],True,profile['reference']['max']))
    catalog=tmp_path/'catalog.json'
    catalog.write_text(json.dumps(plans))
    (tmp_path/'gpu-nodes.json').write_text('{"nodes":[]}')
    spec=importlib.util.spec_from_file_location('isolated_partner_studio',HERE/'studio_api.py')
    studio=importlib.util.module_from_spec(spec)
    spec.loader.exec_module(studio)
    studio.ROOT=tmp_path
    install(studio.app,tmp_path,'http://example.invalid',catalog,start_worker=False)
    service=studio.app.state.partner_video

    def tenant(name,quota=20,workflows=None):
        tenants=provision(service.accounts,Namespace(command='create-tenant',name=name,quota=quota),service.settings)
        identifier=tenants['tenant_id']
        key=provision(service.accounts,Namespace(command='issue-key',tenant=identifier,workflows=workflows or []),service.settings)
        client=TestClient(studio.app,headers={'Authorization':'Bearer '+key['api_key']})
        return client,identifier,key

    one,one_id,key=tenant('customer')
    two,_,_=tenant('another')
    return one,two,one_id,key,service,tenant


def upload(client):
    image=io.BytesIO()
    Image.new('RGB',(32,36),'seagreen').save(image,format='PNG')
    response=client.post('/v1/assets',files={'file':('reference.png',image.getvalue(),'image/png')},
                         data={'purpose':'character'})
    assert response.status_code==201,response.text
    assert response.json()['width']==32 and response.json()['height']==36
    assert response.json()['sha256']==hashlib.sha256(image.getvalue()).hexdigest()
    return response.json()['asset_id']


def submit(client, code='00', **overrides):
    idem=overrides.pop('idem','episode-001-shot-001-v1')
    defaults={'workflow_type':code,'duration':5,'aspect_ratio':'9:16','prompt':'电影场景，人物缓慢转身'}
    return client.post('/v1/video-jobs',json=defaults|overrides,headers={'Idempotency-Key':idem})


def task_id(response):
    assert response.status_code==202,response.text
    return response.json()['task_id']


def test_TC01_TC02_TC03_real_studio_adapter_and_playable_fixture(env,monkeypatch):
    one,_,tenant,_,service,_=env
    a,b=upload(one),upload(one)
    workflow_rows=one.get('/v1/workflows')
    assert workflow_rows.is_success,workflow_rows.text
    assert len(workflow_rows.json()['data'])==3 and all(row['enabled'] for row in workflow_rows.json()['data'])
    runner=Runner(service)
    for n,(code,data,prompt_fragment) in enumerate([
        ('00',{},'缓慢转身'),
        ('22',{'reference_asset_ids':[a,b],'duration':10,'workflow_params':{
            'multi_shot':2,'dialogue':[{'speaker':'图1','line':'晚安'},{'speaker':'图2','line':'明天见'}]}},'<Picture 2>'),
        ('24',{'reference_asset_ids':[a],'seed':42,'workflow_params':{'camera_motion':'push_in'}},'镜头缓慢向前推进'),
    ]):
        identifier=task_id(submit(one,code,idem=f'contract-happy-branch-{n}',**data))
        assert runner.step()
        job=service.owned_job(tenant,identifier)
        stored=service.accounts.rows('SELECT * FROM jobs WHERE id=?',(job['upstream_id'],))[0]
        actual=json.loads(stored['payload'])
        assert prompt_fragment in actual['input_values']['prompt']
        assert len(json.loads(stored['input_json']).get('images',[]))==len(data.get('reference_asset_ids',[]))
        assert stored['cost']==0
        if 'seed' in data:
            assert actual['input_values']['noise_seed']==data['seed']
        assert one.get('/v1/video-jobs/'+identifier).json()['status']=='running'
        finish_from_fixture(runner,service,job,monkeypatch)
        result=one.get('/v1/video-jobs/'+identifier).json()['result']
        assert result['width']==1280 and result['fps']==24 and result['has_audio']
        url=urlsplit(result['video_url'])
        response=one.get(url.path+'?'+url.query,headers={'Range':'bytes=0-10'})
        assert response.status_code==206 and len(response.content)==11
        assert one.post('/v1/video-jobs/'+identifier+'/cancel').json()['error']['code']=='JOB_NOT_CANCELABLE'
    assert not service.accounts.rows('SELECT * FROM ledger')


def finish_from_fixture(runner,service,job,monkeypatch):
    # The real adapter was used above. Complete its private queue record
    # with a previously generated sample, without spending remote compute.
    upstream=job['upstream_id']
    media_id='b'*30+upstream[:2]
    service.accounts.finish(upstream,True,{'results':[{'type':'video','url':'/studio-api/accounts/media/'+media_id}]})
    monkeypatch.setattr(runner.executor,'open_media',lambda *_: SAMPLE.open('rb'))
    with service.accounts.transaction() as db:
        db.execute('UPDATE partner_jobs SET due=0 WHERE id=?',(job['id'],))
    assert runner.step()


@pytest.mark.parametrize(('code','fields','reason'),[
    ('22',{},'REFERENCE_REQUIRED'),
    ('24',{'reference_asset_ids':['asset_a','asset_b','asset_c']},'REFERENCE_COUNT_INVALID'),
    ('00',{'duration':7},'UNSUPPORTED_ENUM'),
    ('00',{'workflow_params':{'extra':1}},'INVALID_ARGUMENT'),
    ('00',{'prompt':'字'*2001},'INVALID_ARGUMENT'),
])
def test_TC04_TC05_TC06_TC17_validation(env,code,fields,reason):
    one,_,_,_,_,_=env
    response=submit(one,code,**fields)
    assert response.status_code==422
    assert response.json()['error']['code']==reason and response.headers['X-Request-Id']


def test_TC07_TC18_tenants_asset_format_expiry_and_revocation(env):
    one,two,tenant,key,service,mktenant=env
    foreign=upload(two)
    assert one.get('/v1/assets/'+foreign).status_code==404
    assert submit(one,'24',reference_asset_ids=[foreign]).status_code==404
    assert one.post('/v1/assets',files={'file':('p.png',b'<svg/>','image/png')}).status_code==422
    identifier=upload(one)
    with service.accounts.transaction() as db:
        db.execute('UPDATE partner_assets SET expires_at=0 WHERE id=?',(identifier,))
    assert submit(one,'24',reference_asset_ids=[identifier]).json()['error']['code']=='ASSET_EXPIRED'
    limited,_,_=mktenant('scoped',workflows=['00'])
    assert submit(limited,'24',reference_asset_ids=[identifier]).status_code==403
    assert [row['code'] for row in limited.get('/v1/workflows').json()['data']]==['00']
    task=task_id(submit(two))
    assert one.get('/v1/video-jobs/'+task).status_code==404
    assert one.post('/v1/video-jobs/'+task+'/cancel').status_code==404
    assert key['api_key'] not in repr(service.accounts.rows('SELECT * FROM partner_keys'))
    provision(service.accounts,Namespace(command='revoke-key',tenant=tenant,key_id=key['id']),service.settings)
    assert one.get('/v1/workflows').status_code==401


def test_TC08_TC09_TC10_concurrent_idempotency_quota_and_cancel(env):
    one,_,tenant,_,service,_=env
    with service.accounts.transaction() as db:
        db.execute('UPDATE partner_tenants SET quota_monthly=1 WHERE id=?',(tenant,))
    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as pool:
        replies=list(pool.map(lambda _:submit(one),range(6)))
    ids={task_id(response) for response in replies}
    assert len(ids)==1 and sum(r.headers.get('Idempotent-Replay')=='true' for r in replies)==5
    identifier=ids.pop()
    assert submit(one,prompt='不同画面').json()['error']['code']=='IDEMPOTENCY_CONFLICT'
    assert submit(one,idem='another-contract-request').json()['error']['code']=='QUOTA_EXCEEDED'
    cancelled=one.post('/v1/video-jobs/'+identifier+'/cancel')
    assert cancelled.status_code==200 and cancelled.headers['X-Quota-Remaining']=='1'
    assert one.get('/v1/video-jobs/'+identifier).json()['status']=='cancelled'
    assert task_id(submit(one,idem='another-contract-request'))
    rows=service.accounts.rows('SELECT kind FROM partner_ledger WHERE task_id=? ORDER BY created_at',(identifier,))
    assert [row['kind'] for row in rows]==['reserve','release']


def test_TC11_running_cancellation_and_pagination(env):
    one,_,tenant,_,service,_=env
    first=task_id(submit(one,metadata={'episode':'01'}))
    runner=Runner(service)
    assert runner.step()
    assert one.post('/v1/video-jobs/'+first+'/cancel').status_code==202
    assert runner.step()
    assert one.get('/v1/video-jobs/'+first).json()['status']=='cancelled'
    second=task_id(submit(one,metadata={'episode':'01'},idem='second-different-request'))
    listing='/v1/video-jobs?metadata_key=episode&metadata_value=01&limit=1'
    page=one.get(listing).json()
    assert page['has_more'] and page['data'][0]['task_id']==second
    page=one.get(listing+'&cursor='+page['next_cursor']).json()
    assert not page['has_more'] and page['data'][0]['task_id']==first


def test_TC13_rate_quota_and_openapi(env):
    one,_,_,_,service,_=env
    schema=one.get('/v1/openapi.json')
    assert schema.is_success,schema.text
    assert schema.json()['components']['securitySchemes']['PartnerKey']['scheme']=='bearer'
    assert '/video-jobs' in schema.json()['paths']
    service.settings.write_qps=1
    task_id(submit(one))
    task_id(submit(one))
    response=submit(one)
    assert response.status_code==429 and response.headers['Retry-After']=='1'
    assert response.json()['error']['code']=='RATE_LIMITED'


def test_TC14_callback_retries_signed_with_stable_ids(env):
    one,_,tenant,_,service,_=env
    target='https://receiver.example.org/hooks'
    disallowed=submit(one,callback_url='https://127.0.0.1/hook')
    assert disallowed.status_code==422
    provision(service.accounts,Namespace(command='add-callback',tenant=tenant,url=target),service.settings)
    identifier=task_id(submit(one,callback_url=target,metadata={'episode':'01'}))
    assert one.post('/v1/video-jobs/'+identifier+'/cancel').is_success
    hits=[]
    def deliver(url,body,headers):
        hits.append((body,headers))
        stamp,signature=headers['X-LichTV-Signature'].split(',')
        assert url==target
        assert signature[3:]==webhook_signature(signing_key(service.settings,tenant),int(stamp[2:]),body)
        return len(hits)>1
    now=time.time()
    assert callback_step(service,deliver,lambda:now)
    assert not callback_step(service,deliver,lambda:now+9)
    assert callback_step(service,deliver,lambda:now+10)
    assert json.loads(hits[0][0])['event_id']==json.loads(hits[1][0])['event_id']
    assert hits[0][1]['X-LichTV-Delivery']==hits[1][1]['X-LichTV-Delivery']


def test_TC15_media_expiry_and_refresh(env,monkeypatch):
    one,_,tenant,_,service,_=env
    identifier=task_id(submit(one))
    runner=Runner(service)
    runner.step()
    finish_from_fixture(runner,service,service.owned_job(tenant,identifier),monkeypatch)
    status='/v1/video-jobs/'+identifier
    original=urlsplit(one.get(status).json()['result']['video_url'])
    now=time.time()
    monkeypatch.setattr('studio_partner_video.time.time',lambda:now+70)
    assert one.get(original.path+'?'+original.query).status_code==404
    renewed=urlsplit(one.get(status).json()['result']['video_url'])
    assert renewed.query!=original.query
    assert TestClient(one.app).get(renewed.path+'?'+renewed.query).status_code==200


def test_TC16_transient_failures_release_once(env):
    one,_,tenant,_,service,_=env
    class Unavailable(StudioExecutor):
        def submit(self, job, owner):
            raise HTTPException(503)
    identifier=task_id(submit(one))
    now=[time.time()]
    runner=Runner(service,Unavailable(service),lambda:now[0])
    assert runner.step()
    for delay in (30,120):
        now[0]+=delay
        assert runner.step()
    result=one.get('/v1/video-jobs/'+identifier).json()
    assert result['status']=='failed' and result['attempts']==3 and result['usage']['credits']==0
    assert result['error']['code']=='UPSTREAM_UNAVAILABLE'
    assert service.accounts.rows('SELECT kind FROM partner_ledger WHERE task_id=? ORDER BY created_at',(identifier,))==[
        {'kind':'reserve'},{'kind':'release'}]


def test_abandoned_worker_lease_recovers_same_upstream_job(env):
    one,_,tenant,_,service,_=env
    identifier=task_id(submit(one))
    runner=Runner(service)
    abandoned=runner.claim()
    owner=service.accounts.rows('SELECT u.* FROM users u JOIN partner_tenants t ON t.owner_id=u.id WHERE t.id=?',
                                (tenant,))[0]
    upstream=runner.executor.submit(abandoned,owner)
    assert runner.claim() is None
    recover_worker_leases(service,time.time())
    assert Runner(service).step()
    assert service.owned_job(tenant,identifier)['upstream_id']==upstream
    assert len(service.accounts.rows('SELECT id FROM jobs WHERE idem=?',('partner:'+identifier,)))==1


def test_chunked_multipart_body_over_limit_is_rejected(env,monkeypatch):
    one,_,_,_,_,_=env
    monkeypatch.setattr('studio_partner_video.MAX_UPLOAD_BODY',1024)
    body=b'--part\r\nContent-Disposition: form-data; name="file"; filename="x.png"\r\n\r\n'
    response=one.post('/v1/assets',content=iter([body,b'x'*1024,b'\r\n--part--\r\n']),
                      headers={'Content-Type':'multipart/form-data; boundary=part'})
    assert response.status_code==413,response.text
    assert response.json()['error']['code']=='PAYLOAD_TOO_LARGE'


def test_webhook_dns_private_address_is_rejected(monkeypatch):
    monkeypatch.setattr('studio_partner_runner.socket.getaddrinfo',
                        lambda *a,**kw: [(None,None,None,None,('127.0.0.1',443))])
    with pytest.raises(ValueError,match='destination is not public'):
        send_webhook('https://client.example.com/hooks',b'{}',{})


def test_partner_worker_registered_on_application_startup(env,monkeypatch):
    from studio_partner_video import install as install_partner_video

    _,_,_,_,service,_=env
    started=[]
    monkeypatch.setattr('studio_partner_runner.start',started.append)
    app=FastAPI()
    install_partner_video(app,service.accounts,service.runtime,start_worker=True)
    with TestClient(app):
        assert started==[app.state.partner_video]
