import json

from studio_canvas import REFERENCE_WORKFLOW
from test_studio_canvas import plan
from test_studio_iteration_v12 import upload
from test_studio_story import env, project_for


def reference_plan(identifier):
    item = plan(identifier, video=True, reference=True)
    template = item['workflow_template']
    config = template['_api_config']
    for slot in range(3, 9):
        alias = f'ref_image_{slot}'
        config['enabledParams']['1:'+alias] = True
        config['apiNames']['1:'+alias] = alias
        template['1']['inputs'][alias] = ''
    return item


def put_canvas(client, project):
    return client.put('/gateway/api/h3-canvas/canvas', json={'projects': [project], 'activeId':project['id']})


def test_saved_frame_works_without_source_job_and_reports_status(env):
    owner, other, studio, _ = env
    runtime = studio.app.state.account_runtime
    runtime.catalog.append(reference_plan(REFERENCE_WORKFLOW))
    runtime.fleet.config_path.write_text(json.dumps({'nodes':runtime.fleet.nodes()}))
    _, project = project_for(owner)
    first, target = project['nodes']
    asset = upload(owner)
    url = '/studio-api/canvas/assets/'+asset+'/content'
    previous = {'enabled': True, 'frame': 'at', 'timestamp': 0.25, 'source_node_id': first['id'],
                'source_job_id': 'legacy-job-no-longer-in-queue'}
    target['continuity'] = previous
    target['continuity_frame'] = {'asset_id': asset, 'frame':'at', 'source_job_id':previous['source_job_id'],
                                  'timestamp': .25, 'url': url}
    target['images'] = [None]*8+[{'id':asset, 'path':url}]
    assert put_canvas(owner, project).is_success
    base = '/production/projects/'+project['id']
    state = owner.get(base+'/continuity-status').json()['items'][target['id']]
    assert state['state']=='ready' and state['source_id']==first['id']
    assert other.get(base+'/continuity-status').status_code==404
    body = {'workflow_id': REFERENCE_WORKFLOW,'prompt':'纸船转身','seconds':2,'project_id':project['id'],
            'scene_id':target['id'],'idempotency_key':'saved-frame-no-parent'}
    submitted=owner.post('/accounts/jobs', json=body)
    assert submitted.is_success,submitted.text
    row=runtime.accounts.rows('SELECT payload FROM jobs WHERE id=?',(submitted.json()['id'],))[0]
    values=json.loads(row['payload'])
    assert values['input_values']['ref_image_8']==url
    assert '_lichtv_dependency' not in values


def test_missing_source_requires_explicit_standalone_or_reference(env):
    owner, _, studio, _ = env
    runtime = studio.app.state.account_runtime
    runtime.catalog.append(reference_plan(REFERENCE_WORKFLOW))
    runtime.fleet.config_path.write_text(json.dumps({'nodes':runtime.fleet.nodes()}))
    _,project=project_for(owner)
    first,target=project['nodes']
    base='/production/projects/'+project['id']+'/shots/'+target['id']
    assert owner.put(base+'/continuity',json={'enabled':True,'frame':'last'}).is_success
    body={'workflow_id':REFERENCE_WORKFLOW,'prompt':'沿河漫步','seconds':2,'project_id':project['id'],
          'scene_id':target['id'],'idempotency_key':'missing-source-first'}
    missing=owner.post('/accounts/jobs',json=body)
    assert missing.status_code==409
    assert missing.json()['detail']['source_id']==first['id']
    assert missing.json()['detail']['code']=='continuity_source_missing'
    asset=upload(owner)
    url='/studio-api/canvas/assets/'+asset+'/content'
    fallback=owner.post('/accounts/jobs',json=body | {'images':[url]})
    assert fallback.status_code==409 and fallback.json()['detail']['code']=='continuity_source_missing'
    standalone=owner.post('/accounts/jobs',json=body | {'images':[url],'skip_continuity':True})
    assert standalone.is_success,standalone.text
    selected=owner.post(base+'/select-reference',json={'enabled':True,'frame':'upload','reference_asset_id':asset})
    assert selected.is_success,selected.text
    data=selected.json()['project']['nodes'][1]
    assert data['continuity']['reference_asset_id']==asset and data['continuity_frame']['asset_id']==asset


def test_u24_registry_and_reference_lock_use_owner_image_and_original_text(env):
    owner, other, studio, _ = env
    runtime = studio.app.state.account_runtime
    workflow='API-U24-文武双修'
    item=reference_plan(workflow)
    item['workflow_template']['_api_config']['apiNames']['1:seconds']='value'
    runtime.catalog.append(item)
    runtime.fleet.config_path.write_text(json.dumps({'nodes':runtime.fleet.nodes()}))
    response=owner.get('/accounts/video-workflows')
    assert response.is_success,response.text
    public=next(entry for entry in response.json()['items'] if entry['id']==workflow)
    assert public['label']=='U24 · 文武双修 T8' and public['new']
    assert public['durationKey']=='value' and public['images']==9
    assert 'workflow_template' not in public
    _,project=project_for(owner)
    original=upload(owner)
    replacement=upload(owner,'blue')
    foreign=upload(other)
    def ref(asset):
        return {'id':asset,'path':'/api/comfy/view?filename=asset_'+asset+'.png&type=input'}
    node=project['nodes'][0]
    node['reference_lock']=True
    node['images']=[ref(original)]+[None]*8
    assert put_canvas(owner,project).is_success
    node['images'][0]=ref(replacement)
    assert put_canvas(owner,project).is_success
    prompt='保持静止三秒，轻轻摇镜'
    body={'workflow_id':workflow,'prompt':prompt,'seconds':2,'project_id':project['id'],
          'scene_id':node['id'],'images':[foreign],'idempotency_key':'lock-original-ref'}
    task=owner.post('/accounts/jobs',json=body)
    assert task.is_success,task.text
    row=runtime.accounts.rows('SELECT payload FROM jobs WHERE id=?',(task.json()['id'],))[0]
    payload=json.loads(row['payload'])
    assert payload['_lichtv_reference_lock']==[original]
    assert payload['input_values']['ref_image_0'].endswith(original+'/content')
    assert payload['input_values']['prompt'].endswith(prompt)


def test_ready_slot_stays_idle_between_gpu_probes(env):
    owner, _, studio, _ = env
    import time

    runtime = studio.app.state.account_runtime
    now=time.time()
    health={'healthy':True,'state':'healthy','remote_load':0,'checked_at':now-6,'next_probe':now-1,
            'available_workflows':[p['id'] for p in runtime.catalog]}
    with runtime.accounts.transaction() as db:
        db.execute('INSERT INTO gpu_node_health VALUES(?,?,?)',('primary',json.dumps(health),now-6))
    assert owner.get('/scheduler/status').json()['free_slots']==1
    assert all(row['status']=='空闲' for row in owner.get('/accounts/workflows').json()['items'])
