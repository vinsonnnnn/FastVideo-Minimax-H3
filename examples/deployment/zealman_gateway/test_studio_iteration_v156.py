import base64
import io
import json
import time

from PIL import Image, ImageDraw

from studio_canvas import REFERENCE_WORKFLOW
from test_studio_canvas import plan
from test_studio_iteration_v12 import upload
from test_studio_story import env, project_for


def test_scene_inherits_assets_and_missing_image_blocks_entire_selection(env):
    client, _, studio, _ = env
    runtime = studio.app.state.account_runtime
    runtime.catalog.append(plan(REFERENCE_WORKFLOW, True, True))
    runtime.fleet.config_path.write_text('{"nodes":[]}')
    scene, actor = upload(client), upload(client,'blue')
    graph = client.post('/node-canvas', json={'title': '两场戏'}).json()
    route = '/node-canvas/' + graph['id']
    nodes = [
        {'id': 'actor', 'kind': 'character', 'name': '阿杏', 'image_id': actor},
        {'id': 'prop', 'kind': 'prop', 'name': '缺图钥匙'},
        {'id': 'room', 'kind': 'location', 'name': '老屋', 'image_id': scene},
        {'id': 'first', 'kind': 'shot', 'name': '镜头一', 'prompt': '@阿杏进门'},
        {'id': 'second', 'kind': 'shot', 'name': '镜头二', 'prompt': '钥匙掉在桌上'},
    ]
    edges = [{'source': 'actor', 'target': 'room'}, {'source': 'room', 'target': 'first'},
             {'source': 'prop', 'target': 'second'}]
    snapshot = {'title': graph['title'], 'revision': 0, 'nodes': nodes, 'edges': edges}
    assert client.put(route, json=snapshot).is_success
    result = client.post(route + '/generate', json={'shots': ['first', 'second'], 'revision': 1,
                                                   'request_id': 'scene-with-missing'}).json()
    assert not result['jobs'] and '缺图钥匙' in result['errors'][0]['detail']
    assert not runtime.accounts.rows('SELECT id FROM jobs')
    result = client.post(route + '/generate', json={'shots': ['first'], 'revision': 1,
                                                   'request_id': 'scene-has-actor'}).json()
    assert result['jobs'][0]['workflow'] == REFERENCE_WORKFLOW
    row = runtime.accounts.rows('SELECT input_json FROM jobs')[0]
    payload = json.loads(row['input_json'])
    assert payload['prompt'] == '<Picture 2>进门'
    assert payload['images']


def test_readiness_is_actionable_and_scope_checked(env):
    client, other, _, _ = env
    _, project = project_for(client)
    route = '/production/projects/' + project['id']
    assets = [{'key': kind, 'kind': kind, 'name': name, 'description': '外观'}
              for kind, name in zip(('character','location','prop'), ('司机','车站','纽扣'), strict=True)]
    assert client.put(route + '/assets', json={'items': assets}).is_success
    check = route + '/storyboard-readiness'
    assert other.get(check).status_code == 404
    assert [item['key'] for item in client.get(check).json()['missing']] == ['character','location','prop']
    for asset in assets:
        image = upload(client)
        assert client.post(route + '/bind-asset', json={'image_id': image, 'asset_key': asset['key']}).is_success
    assert client.get(check).json() == {'ready': True, 'missing': [], 'has_script': True}


def test_t4_four_view_layout_links_master_and_angles(env):
    client, _, studio, monkeypatch = env
    runtime = studio.app.state.account_runtime
    workflow = plan('API-T4-Krea2-int8')
    runtime.catalog.extend([plan('API-C19-older'), workflow])
    _, project = project_for(client)
    project_id = project['id']
    path = '/production/projects/' + project_id
    assert client.put(path + '/assets', json={'items': [
        {'key': 'actor', 'kind': 'character', 'name': '演员', 'description': '绿色衣服'},
    ]}).is_success
    submitted = []
    monkeypatch.setattr(runtime,'prepare',lambda model, account: (submitted.append(model) or {}, 0))
    response = client.post('/production/asset-jobs',json={'project_id': project_id,'asset_keys': ['actor'],
                           'workflow_id':'','idempotency_key':'turnaround-default'})
    assert response.is_success, response.text
    assert submitted[0].workflow_id == workflow['id'] and submitted[0].asset_view == 'turnaround'
    owner = runtime.accounts.rows('SELECT user_id FROM jobs')[0]['user_id']
    canvas = runtime.canvas
    buf=io.BytesIO()
    image=Image.new('RGB',(800,416))
    for x,color in enumerate(('red','green','blue','purple')):
        ImageDraw.Draw(image).rectangle((x*200,0,(x+1)*200-1,415),fill=color)
    image.save(buf,format='PNG')
    master=canvas.asset(owner,canvas.upload(owner,'T4.png',buf.getvalue())['asset_id'])
    context={'project_id':project_id,'asset_key':'actor','asset_view':'turnaround'}
    canvas.link(owner,master,context)
    canvas.link_turnaround_views(owner,master,context)
    views=canvas.project(owner,project_id)['production_assets'][0]['view_images']
    assert views['turnaround'] == master['id']
    with Image.open(io.BytesIO(canvas.bytes(canvas.asset(owner,views['side'])))) as view:
        assert view.size == (200,416) and view.getpixel((100,100)) == (0,0,255)


def test_external_asset_job_authenticates_and_attaches_result(env):
    client, other, studio, monkeypatch = env
    _, project = project_for(client)
    path='/production/projects/'+project['id']
    assert client.put(path+'/assets',json={'items':[
        {'key':'field','kind':'location','name':'麦田','description':'远处有山'}]}).is_success
    provider=client.post('/providers',json={'name':'Images','kind':'image','base_url':'https://example.com/v1',
                                          'models':['fixture']}).json()
    buf=io.BytesIO()
    Image.new('RGB',(32,32),'green').save(buf,format='PNG')
    calls=[]
    def complete(selected, suffix, payload):
        calls.append((suffix,payload))
        return {'data':[{'b64_json':base64.b64encode(buf.getvalue()).decode()}]}
    monkeypatch.setattr(studio,'remote_json',complete)
    route='/production/external-asset-jobs'
    job=client.post(route,json={'project_id': project['id'],'asset_key':'field','provider_id':provider['id'],
                               'model':'fixture','size':'1024x768'}).json()
    assert other.get(route+'/'+job['id']).status_code == 404
    for _ in range(40):
        job=client.get(route+'/'+job['id']).json()
        if job['status']=='done':break
        time.sleep(.02)
    assert job['status']=='done',job
    assert '麦田' in calls[0][1]['prompt'] and calls[0][1]['size']=='1024x768'
    assert client.get(path+'/storyboard-readiness').json()['missing'][-1]['kind'] == 'prop'
    owner = studio.app.state.accounts.rows('SELECT user_id FROM canvas_asset_links')[0]['user_id']
    assert studio.app.state.canvas.project(owner,project['id'])['production_assets'][0]['image_ids']


def test_comfy_resolution_selector_exposes_eight_and_trusted_a01_mapping_survives_dispatch(env):
    client, _, studio, _ = env
    runtime=studio.app.state.account_runtime
    b18=plan('API-B18-variant')
    b18['workflow_template']['1']['class_type']='ResolutionSelector'
    a01=plan('API-A01-variant')
    graph=a01['workflow_template']
    graph.update({'118':{'class_type':'CR SDXL Aspect Ratio','inputs':{'aspect_ratio':'custom','width':['515',0],'height':['516',0]}},
                  '515':{'class_type':'INTConstant','inputs':{'value':864}},
                  '516':{'class_type':'INTConstant','inputs':{'value':480}}})
    runtime.catalog.extend([b18,a01])
    options={w['id']:w for w in client.get('/production/image-workflows').json()['items']}
    assert len(options[b18['id']]['aspect_ratios']) == 8
    generated=client.post('/accounts/jobs',json={'workflow_id':a01['id'],'prompt':'参考','megapixels':.4,
                          'aspect_ratio':'4:3','idempotency_key':'trusted-a01-override'})
    assert generated.is_success,generated.text
    job=runtime.accounts.rows('SELECT * FROM jobs')[0]
    outgoing=runtime.fleet.bind_payload({'id':'primary','catalog':None},job)
    assert outgoing['workflow_template']['515']['inputs']['value'] > outgoing['workflow_template']['516']['inputs']['value']


def test_deepseek_models_visible_in_one_group_and_explicit_pro_resolves(env, monkeypatch):
    client, _, studio, _ = env
    runtime=studio.app.state.account_runtime
    monkeypatch.setattr(runtime.operations,'preset_config',lambda: {'platform-deepseek':{'api_key':'stub','model':'deepseek-flash'}})
    provider=next(p for p in client.get('/library').json()['providers'] if p['id']=='platform-deepseek')
    assert provider['models']==['deepseek-flash','deepseek-v4-pro'] and 'api_key' not in provider
    seen=[]
    def respond(provider,suffix,payload):
        seen.append(payload['model'])
        return {'choices':[{'message':{'content':'测试'}}]}
    monkeypatch.setattr(studio,'remote_json',respond)
    res=client.post('/canvas/text/optimize',json={'provider_id':'platform-deepseek','model':'deepseek-v4-pro',
                                                 'instructions':'编辑','parts':[{'type':'text','text':'字'}]})
    assert res.is_success and seen==['deepseek-v4-pro']


def test_video_postprocess_controls_remain_owner_scoped(env, monkeypatch):
    client, other, studio, _ = env
    runtime=studio.app.state.account_runtime
    workflow=plan('API-Z10')
    graph=workflow['workflow_template']
    graph['_api_config']['enabledParams']={'1:file':True}
    graph['_api_config']['apiNames']={'1:file':'ref_video_0'}
    graph['1']['inputs']={'file':''}
    workflow.update(postprocess=True,reference_required=True,input_values={'ref_video_0':''})
    runtime.catalog.append(workflow)
    response=client.get('/accounts/me')
    assert response.is_success,response.text
    owner=response.json()['user']['id']
    media=runtime.accounts.media(owner,'/output/mock.mp4','output')
    body={'workflow_id':workflow['id'],'prompt':'补帧','video_media_id':media['id'],
          'idempotency_key':'owned-original-media'}
    assert other.post('/accounts/jobs',json=body).status_code==404
    job=client.post('/accounts/jobs',json=body)
    assert job.is_success,job.text
    assert job.json()['seconds']==0 and job.json()['context']['video_media_id']==media['id']
    monkeypatch.setattr(runtime.fleet,'upload_video_output',lambda user,identifier,node: 'owned-video.mp4')
    raw=runtime.accounts.rows('SELECT * FROM jobs')[0]
    assert runtime.fleet.bind_payload({'id':'primary','catalog':None},raw)['input_values']['ref_video_0']=='owned-video.mp4'


def test_subpath_serves_new_static_modules_below_application_root(tmp_path):
    import subprocess
    import sys
    from pathlib import Path

    source=tmp_path/'root'
    source.mkdir()
    (source/'index.html').write_text('<head><script src="/studio-entry.js"></script></head>')
    (source/'studio-entry.js').write_text("import {requestId} from '/studio-request-id.js?v=test';")
    (source/'studio-request-id.js').write_text('export function requestId() {}')
    output=tmp_path/'ip'
    subprocess.run([sys.executable,str(Path(__file__).with_name('prepare_panel_subpath.py')),
                    str(source),str(output)],check=True,capture_output=True)
    assert "'/lichtv/studio-request-id.js?v=test'" in (output/'studio-entry.js').read_text()
    assert (output/'studio-request-id.js').is_file()
