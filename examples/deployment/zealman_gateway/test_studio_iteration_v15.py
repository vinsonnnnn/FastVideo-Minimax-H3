import io
import json
import zipfile

from fastapi.testclient import TestClient
from studio_accounts import COOKIE
from studio_canvas import REFERENCE_WORKFLOW, TEXT_WORKFLOW
from studio_operations import create_software_admin
from test_studio_canvas import plan
from test_studio_iteration_v12 import upload
from test_studio_story import env, project_for


def test_node_links_drive_submission_and_preserve_other_accounts(env):
    owner, other, studio, _ = env
    runtime=studio.app.state.account_runtime
    runtime.catalog.append(plan(REFERENCE_WORKFLOW,True,True))
    runtime.fleet.config_path.write_text('{"nodes":[]}')
    image_id=upload(owner)
    material={'id':'first','kind':'character','name':'小艾','version':'v1','image_id':image_id}
    shots=[{'id':f'shot{i}','kind':'shot','name':f'镜头 {i}','prompt':'@小艾转身', 'seconds':2} for i in (1,2)]
    graph=owner.post('/node-canvas',json={'title':'节点测试'}).json()
    path='/node-canvas/'+graph['id']
    snapshot={'title':graph['title'],'revision':0,'nodes':[material,*shots],'edges':[
        {'source':'first','target':'shot1'},{'source':'first','target':'shot2'}]}
    assert other.get(path).status_code==404
    assert owner.put(path,json=snapshot).json()=={'revision':1}
    assert owner.put(path,json=snapshot).status_code==409
    result=owner.post(path+'/generate',json={'shots':['shot1','shot2'],'request_id':'test-node-jobs','revision':1})
    assert result.status_code==200,result.text
    jobs=result.json()['jobs']
    assert len(jobs)==2,result.text
    assert all(j['workflow']==REFERENCE_WORKFLOW for j in jobs)
    published=runtime.accounts.rows('SELECT input_json FROM jobs ORDER BY created_at')
    assert all(json.loads(j['input_json'])['prompt']=='<Picture 1>转身' for j in published)
    assert all(json.loads(j['input_json'])['images'] for j in published)
    assert owner.post('/accounts/jobs/'+jobs[0]['id']+'/cancel').status_code==200
    snapshot.update(revision=1,edges=[])
    assert owner.put(path,json=snapshot).status_code==200
    result=owner.post(path+'/generate',json={'shots':['shot1'],'request_id':'test-node-unlink','revision':2}).json()
    assert not result['jobs'] and '没有关联' in result['errors'][0]['detail']
    shots[0].update(workflow=TEXT_WORKFLOW,prompt='阳光照进空房间')
    snapshot.update(revision=2)
    assert owner.put(path,json=snapshot).is_success
    result=owner.post(path+'/generate',json={'shots':['shot1'],'request_id':'test-node-text','revision':3}).json()
    assert result['jobs'][0]['workflow']==TEXT_WORKFLOW


def test_import_shots_from_existing_batch_board(env):
    owner, other, _, _=env
    _, project=project_for(owner)
    body={'source_project_id':project['id']}
    assert other.post('/node-canvas',json=body).status_code==404
    response=owner.post('/node-canvas',json=body)
    assert response.status_code==200,response.text
    assert len([node for node in response.json()['nodes'] if node['kind']=='shot'])==len(project['nodes'])


def test_image_settings_history_cancellation_and_zip_are_owner_scoped(env):
    owner, other, studio, _=env
    runtime=studio.app.state.account_runtime
    image=plan('TEST-IMAGE')
    for field in ('width','height','reference_strength'):
        image['workflow_template']['1']['inputs'][field]=512
        image['workflow_template']['_api_config']['enabledParams']['1:'+field]=True
        image['workflow_template']['_api_config']['apiNames']['1:'+field]=field
    runtime.catalog.append(image)
    options=next(i for i in owner.get('/production/image-workflows').json()['items'] if i['id']==image['id'])
    assert '21:9' in options['aspect_ratios'] and options['reference_strength']
    body={'workflow_id':image['id'],'prompt':'道具设定','aspect_ratio':'21:9','megapixels':1,
          'reference_strength':.6,'idempotency_key':'test-image-task'}
    task=owner.post('/accounts/jobs',json=body)
    assert task.status_code==200,task.text
    task=task.json()
    path='/accounts/jobs/'+task['id']
    row=runtime.accounts.rows('SELECT payload FROM jobs WHERE id=?',(task['id'],))[0]
    fields=json.loads(row['payload'])['input_values']
    assert fields['width']>fields['height'] and fields['reference_strength']==.6
    result=owner.get('/image-jobs').json()['items'][0]
    assert result['parameters']['prompt']==body['prompt'] and result['queue_position']==1
    assert other.get('/image-jobs').json()['items']==[]
    assert other.post(path+'/cancel').status_code==404
    with runtime.accounts.transaction() as db:
        db.execute("UPDATE jobs SET status='running' WHERE id=?",(task['id'],))
    response=owner.post(path+'/cancel')
    assert response.json()['released'] is False
    assert owner.get(path).json()['status']=='running'
    runtime.accounts.finish(task['id'],True,{'images':[]})
    assert owner.get(path).json()['status']=='cancelled'
    assert owner.delete('/image-jobs/'+task['id']).status_code==200
    assert not owner.get('/image-jobs').json()['items']
    images=[upload(owner),upload(owner,'blue')]
    downloaded=owner.post('/image-jobs/download',json={'images':images,'title':'测试项目','shot':'镜头一'})
    with zipfile.ZipFile(io.BytesIO(downloaded.content)) as archive:
        assert len(archive.namelist())==2
        assert all(name.startswith('测试项目-镜头一-') for name in archive.namelist())
    assert other.post('/image-jobs/download',json={'images':images}).status_code in (403,404)


def test_text_presets_share_models_without_returning_keys(env):
    owner, _, studio, _=env
    accounts=studio.app.state.accounts
    admin=create_software_admin(accounts,'studio-operator','long-test-password')
    token,csrf=accounts.new_session(admin['id'])
    operator=TestClient(studio.app,headers={'X-LichTV-CSRF':csrf})
    operator.cookies.set(COOKIE,token)
    route='/software/text-presets'
    assert owner.get(route).status_code==403
    assert not any(item['configured'] for item in operator.get(route).json()['items'])
    for name,model in [('deepseek','deepseek-flash'),('kimi','kimi-k2.5')]:
        result=operator.put(route+'/platform-'+name,json={'model':model,'api_key':'synthetic-test-secret'})
        assert result.status_code==200,result.text
    library=owner.get('/library').json()
    assert library['platform_text_ready']
    assert library['defaults']['text']['provider_id']=='platform-deepseek'
    assert [provider['id'] for provider in library['providers']]==['platform-deepseek','platform-kimi']
    assert 'synthetic-test-secret' not in json.dumps(library)
    assert 'synthetic-test-secret' not in operator.get(route).text
    assert studio.provider_by_id('platform-kimi')['base_url']=='https://api.moonshot.cn/v1'


def test_gpu_poll_ignores_temporary_previews_and_releases_slot(env):
    owner, _, studio, monkeypatch = env
    runtime = studio.app.state.account_runtime
    node = runtime.fleet.node('primary')
    preview = {'type': 'image', 'url': '/api/comfy/view?filename=preview.png&type=temp'}
    final = {'type': 'image', 'url': '/output/final.png'}

    for index, images in enumerate(([preview, final], [preview])):
        response = owner.post('/accounts/jobs', json={'workflow_id': 'API-B18-Qwenimage2.1',
                              'prompt': 'A copper key', 'idempotency_key': f'preview-regression-{index}'})
        assert response.status_code == 200
        identifier = response.json()['id']
        with runtime.accounts.transaction() as db:
            db.execute("UPDATE jobs SET status='running',node_id='primary',prompt_id='test-prompt' WHERE id=?",
                       (identifier,))
        job = runtime.accounts.rows('SELECT * FROM jobs WHERE id=?', (identifier,))[0]
        monkeypatch.setattr(runtime.fleet, 'request', lambda *args, **kwargs: {'pending': False, 'results': images})
        runtime.fleet.poll(node, job)
        published = owner.get('/accounts/jobs/'+identifier).json()
        if index == 0:
            assert published['status'] == 'done'
            result = published['result']['results']
            assert len(result) == 1 and result[0]['url'].startswith('/studio-api/accounts/media/')
        else:
            assert published['status'] == 'failed'
            assert '只返回临时预览' in published['error']
        assert not runtime.fleet.active('primary')


def test_canvas_text_gateway_routes_to_selected_platform_model(env):
    owner, _, studio, monkeypatch = env
    accounts = studio.app.state.accounts
    admin = create_software_admin(accounts, 'text-operator', 'long-test-password')
    token, csrf = accounts.new_session(admin['id'])
    operator = TestClient(studio.app, headers={'X-LichTV-CSRF': csrf})
    operator.cookies.set(COOKIE, token)
    for provider, model in [('deepseek', 'deepseek-flash'), ('kimi', 'kimi-k3.1-pro')]:
        assert operator.put('/software/text-presets/platform-'+provider,
                            json={'model': model, 'api_key': 'fixture-key-'+provider}).status_code == 200
    default = '/software/text-preset-default'
    assert owner.put(default, json={'provider_id': 'platform-kimi'}).status_code == 403
    assert operator.put(default, json={'provider_id': 'platform-kimi'}).status_code == 200
    assert owner.get('/library').json()['defaults']['text']['model'] == 'kimi-k3.1-pro'

    calls = []
    def request(provider, endpoint, payload):
        calls.append((provider['id'], provider['api_key'], endpoint, payload))
        return {'choices': [{'message': {'content': '{"detailed_description":"A finished shot"}'}}]}

    monkeypatch.setattr(studio, 'remote_json', request)
    endpoint = '/canvas/text/optimize'
    text = {'type': 'text', 'text': 'A five-second shot'}
    image = {'type': 'image_url', 'image_url': {'url': 'data:image/png;base64,eHl6'}}
    data = {'provider_id': 'platform-kimi', 'instructions': 'Keep the original subject.', 'parts': [text, image]}
    result = owner.post(endpoint, json=data)
    assert result.status_code == 200 and result.json()['model'] == 'kimi-k3.1-pro'
    assert 'fixture-key' not in result.text
    assert calls[-1][:3] == ('platform-kimi', 'fixture-key-kimi', '/chat/completions')
    assert calls[-1][3]['messages'][1]['content'] == [text, image]
    assert owner.post(endpoint, json={**data, 'provider_id': 'platform-deepseek', 'parts': [text]}).status_code == 200
    assert calls[-1][0] == 'platform-deepseek'
    assert owner.post(endpoint, json={**data, 'parts': [text, {'type': 'image_url',
                      'image_url': {'url': 'https://example.test/image.png'}}]}).status_code == 422
    assert len(calls) == 2
