"""Static visual assets: script extraction, independent projects and image jobs."""
import hashlib
import json
from pathlib import Path
import re
import secrets
import time

from fastapi import HTTPException, Request
from pydantic import BaseModel, Field, ValidationError

SKILL_ID = 'script-asset-designer'
ROOT = Path(__file__).parent / 'story_skills' / SKILL_ID


def skill_prompt(style):
    main = (ROOT / 'SKILL.md').read_text(encoding='utf-8')
    main = re.sub(r'^---\s*\n.*?\n---\s*\n', '', main, count=1, flags=re.S)
    source = (ROOT / 'references/asset-source.txt').read_text(encoding='utf-8-sig')
    # The supplied file is the video director reference. Keep it intact on disk,
    # but execute only its asset-related excerpts in this static-image stage.
    anchors = source[source.index('# 第五阶段'):source.index('# 第六阶段')]
    names = source[source.index('【资产 @引用规则'):source.index('【输出格式')]
    shape = source[source.index('1）资产行'):source.index('2）卡片行')]
    return ('你是短剧美术统筹。本次仅处理静态资产。\n' + main +
            '\n用户提供参考中适用的资产约束（其示例JSONL结构由上面的assets JSON合同适配）：\n' +
            anchors + '\n' + names + '\n' + shape +
            '\n唯一视觉风格：' + style['prompt'] + '\n仅输出assets JSON，不输出视频卡片或六段视频格式。')


def image_prompt(item, style):
    suffix = {'character': '单一人物身份与服饰设定，清晰完整外观，避免复制成不同人物。',
              'location': '空场景设定，不出现人物，空间方位与出入口清晰。',
              'prop': '独立物件设定，不出现人物、手或互动动作，形态材质结构清楚。'}[item['kind']]
    return item['name'] + '。' + (item.get('prompt') or item['description']) + '。' + suffix + '\nVisual style: ' + style['prompt'] + '\n无字幕，无水印。'


def image_bindings(plan):
    config = plan['workflow_template']['_api_config']
    slots = {}
    for key, on in config.get('enabledParams', {}).items():
        field = key.rsplit(':', 1)[1]
        if not on or 'image' not in field:
            continue
        alias = config.get('apiNames', {}).get(key, field)
        match = re.fullmatch(r'ref_image_(\d+)', alias)
        slots[key] = int(match[1]) if match else len(slots)
    return slots


def image_capacity(plan):
    slots = set(image_bindings(plan).values())
    if plan.get('image_slots'):
        slots.add(0)
    return min(9, max(slots, default=-1) + 1)


def accepts_prompt(plan):
    return any(on and key.rsplit(':', 1)[1] in ('prompt', 'text', 'positive')
               for key, on in plan['workflow_template']['_api_config'].get('enabledParams', {}).items())


class ImageProject(BaseModel):
    title: str = Field(default='新的视觉设定', min_length=1, max_length=120)
    style_id: str = 'cinematic'


class PrimaryImage(BaseModel):
    image_id: str


class AssetPipeline:
    def __init__(self, app, accounts, runtime):
        self.app, self.accounts, self.runtime = app, accounts, runtime
        self.canvas, self.story = runtime.canvas, app.state.story

    def extract(self, account, body):
        from studio_story import AssetSave, link_script_drafts
        from studio_director import style_for
        script = self.canvas.script(account['id'], body.script_id)
        project = self.canvas.project(account['id'], body.project_id) if body.project_id else None
        if project and project.get('script_id') != script['id']:
            raise HTTPException(422, '剧本与项目不匹配')
        if project is None:
            project = next((p for p in self.canvas.files(account['id'], '')['canvas']['projects'] if p.get('script_id') == script['id']), None)
        text = script['text']
        if body.source == 'storyboard':
            if not project:
                raise HTTPException(422, '请先选择分镜项目')
            text = '\n\n'.join(n.get('prompt', '') for n in project['nodes'] if n.get('type') == 'api')
        if not text.strip() or len(text) > 30000:
            raise HTTPException(400, '单次资产分析需1–30000字，请按集拆分剧本或分镜')
        style = style_for(project or {})
        result = self.story.ask(body, skill_prompt(style), json.dumps({'script': text, 'style': style,
                      'existing_assets': (project or {}).get('production_assets', [])}, ensure_ascii=False), stage='assets')
        try:
            items = AssetSave(items=result['assets']).items
            if not items or len({(a.kind, a.name) for a in items}) != len(items) or len({a.key for a in items}) != len(items):
                raise ValueError()
            if any(re.search(r'[\s(),，/\\@]', a.name) for a in items):
                raise ValueError()
        except (KeyError, ValidationError, ValueError):
            raise HTTPException(502, '资产Skill返回格式或命名不正确，原资产与分镜已保留') from None
        project = project or self.canvas.import_script(account['id'], script['id'])['project']
        # Reconcile against the current project after the model returns. Never
        # remove an existing user asset or trust a model-supplied key collision.
        def merge(current):
            previous = current.setdefault('production_assets', [])
            for spec in items:
                value = spec.model_dump()
                old = next((a for a in previous if a['kind'] == value['kind'] and
                            (a['name'] == value['name'] or value['name'] in a.get('aliases', []) or a['name'] in value['aliases'])), None)
                if old:
                    key, images = old['key'], old.get('image_ids', [])
                    refs = old.get('reference_ids', [])
                    value['aliases']=list(dict.fromkeys([*old.get('aliases',[]),*value['aliases'],*([value['name']] if value['name']!=old['name'] else [])]))[:20]
                    value['name']=old['name']
                    old.update(value, key=key, image_ids=images, reference_ids=refs)
                else:
                    if any(a['key'] == value['key'] for a in previous):
                        value['key'] = 'asset_' + secrets.token_hex(12)
                    previous.append({**value, 'image_ids': []})
            if len(previous) > 100:
                raise HTTPException(422, '合并后超过100项资产，请拆分项目')
            current['asset_skill'] = SKILL_ID
            current['asset_extraction'] = {'script_id': script['id'], 'source': body.source,
                    'script_sha256': hashlib.sha256(text.encode()).hexdigest(), 'style': style, 'at': time.time()}
            link_script_drafts(current, self.canvas, account['id'])
        return {'project': self.story.mutate(account['id'], project['id'], merge)}

    def create_project(self, user_id, body):
        style = self.app.state.creative_library.style(user_id, body.style_id)
        with self.accounts.transaction() as db:
            row = db.execute("SELECT payload FROM canvas_files WHERE user_id=? AND name='canvas'", (user_id,)).fetchone()
            store = json.loads(row['payload']) if row else {'projects': []}
            if len(store['projects']) >= 200:
                raise HTTPException(422, '项目已达200个，请整理后重试')
            project = {'id': secrets.token_hex(16), 'title': body.title, 'nodes': [], 'edges': [],
                       'view': {'x': 24, 'y': 24, 'scale': .65}, 'apiMode': 'node', 'production_assets': [],
                       'visual_style': style, 'updatedAt': int(time.time() * 1000), 'source_kind': 'visual_asset_project'}
            store['projects'].insert(0, project); store['activeId'] = project['id']
            db.execute("INSERT INTO canvas_files VALUES(?,'canvas',?,?) ON CONFLICT(user_id,name) DO UPDATE SET payload=excluded.payload,updated_at=excluded.updated_at",
                       (user_id, json.dumps(store, ensure_ascii=False), time.time()))
        return {'project': project}

    def generate(self, account, body):
        from studio_accounts import Generation
        from studio_director import style_for
        project = self.canvas.project(account['id'], body.project_id)
        workflow_id = body.workflow_id
        if body.view:
            preferred = ('API-C19','API-T4') if body.view=='turnaround' else ('API-D18',)
            workflow_id = next((p['id'] for prefix in preferred for p in self.runtime.catalog if p['id'].startswith(prefix) and accepts_prompt(p)), '')
        plan = next((p for p in self.runtime.catalog if p['id'] == workflow_id and not p.get('duration_key') and accepts_prompt(p)), None)
        if not plan:
            raise HTTPException(422, '对应的人物视图工作流尚未接入' if body.view else '请选择已接入的图片工作流')
        requested = list(dict.fromkeys(body.asset_keys)); assets = {a['key']: a for a in project.get('production_assets', [])}
        if set(requested) - assets.keys():
            raise HTTPException(404, '资产不属于该项目')
        prepared = []
        for key in requested:
            item = assets[key]
            ids = item.get('reference_ids', [])
            prompt = image_prompt(item, style_for(project))
            aspect_ratio = body.aspect_ratio
            if body.view:
                if item['kind']!='character':
                    raise HTTPException(422, '人物视图只能用于角色设定')
                if body.view=='turnaround':
                    ids=[]
                    aspect_ratio='3:2 (Photo)'
                    prompt += '\nCreate one three-panel full-body character turnaround: front, exact side profile, and back, left to right. Identical character, wardrobe, scale, camera height, and plain lighting in all panels.'
                else:
                    ids=[item.get('view_images',{}).get('turnaround') or item['image_ids'][0]] if item.get('image_ids') else []
                    if not ids:
                        raise HTTPException(422,'请先生成三视图或为角色绑定一张基准图')
                    view='side profile' if body.view=='side' else 'back'
                    prompt += f'\nMatch the provided character and outfit. Render a single full-body {view} view, same scale and lighting.'

            if len(ids) > image_capacity(plan):
                raise HTTPException(422, '所选工作流不支持这些参考图，请选择支持图片参考的工作流或减少参考图')
            if plan.get('reference_required') and not ids:
                raise HTTPException(422, '此图片工作流需要参考图')
            images = [self.canvas.public_asset(self.canvas.asset(account['id'], value))['url'] for value in ids]
            model = Generation(workflow_id=workflow_id, prompt=prompt, images=images,
                aspect_ratio=aspect_ratio, megapixels=body.megapixels,
                project_id=project['id'], script_id=project.get('script_id'), asset_key=key, asset_view=body.view,
                idempotency_key='asset:' + hashlib.sha256((body.idempotency_key + ':' + key).encode()).hexdigest())
            payload, seconds = self.runtime.prepare(model, account); prepared.append((model, payload, seconds))
        active=self.accounts.rows("SELECT count(*) AS count FROM jobs WHERE user_id=? AND status IN ('queued','preparing','submitting','running','review')",(account['id'],))[0]['count']
        new=sum(not self.accounts.rows('SELECT 1 FROM jobs WHERE user_id=? AND idem=?',(account['id'],model.idempotency_key)) for model,_,_ in prepared)
        if active+new>30:raise HTTPException(429,'本批加入后超过30个待处理任务，请减少勾选或等待完成')
        jobs = [self.accounts.create_job(account, model.model_dump(), payload, seconds) for model, payload, seconds in prepared]
        self.runtime.wake.set()
        return {'items': jobs}


def install(app, accounts, runtime, user):
    pipeline = AssetPipeline(app, accounts, runtime); app.state.asset_pipeline = pipeline
    @app.post('/production/image-project')
    def create(body: ImageProject, request: Request):
        return pipeline.create_project(user(request)['id'], body)
    @app.get('/production/image-workflows')
    def workflows(request: Request):
        user(request)
        from studio_accounts import IMAGE_RATIOS, ORIGINAL_RATIOS, REFERENCE_STRENGTH_FIELDS
        items=[]
        for plan in runtime.catalog:
            if plan.get('duration_key') or not accepts_prompt(plan):
                continue
            fields={key.rsplit(':',1)[-1] for key,on in plan['workflow_template']['_api_config']['enabledParams'].items() if on}
            has_dimensions={'width','height'}<=fields or {'自定义宽','自定义高'}<=fields
            items.append({'id':plan['id'],'reference_required':plan.get('reference_required',False),'reference_slots':image_capacity(plan),
                          'aspect_ratios':list(IMAGE_RATIOS if has_dimensions else ORIGINAL_RATIOS if 'aspect_ratio' in fields else {}),
                          'qualities':[.4,1,2] if has_dimensions or 'megapixels' in fields else [],
                          'reference_strength':bool(fields & REFERENCE_STRENGTH_FIELDS)})
        return {'items':items}
    @app.put('/production/projects/{project_id}/assets/{asset_key}/primary')
    def primary(project_id: str, asset_key: str, body: PrimaryImage, request: Request):
        account = user(request); pipeline.canvas.asset(account['id'], body.image_id)
        def edit(project):
            asset = next((a for a in project.get('production_assets', []) if a['key'] == asset_key), None)
            if not asset or body.image_id not in asset.get('image_ids', []):
                raise HTTPException(404, '图片不属于该资产')
            asset['image_ids'] = [i for i in asset['image_ids'] if i != body.image_id] + [body.image_id]
            from studio_story import sync_references
            for node in project['nodes']:
                if asset_key in node.get('asset_keys', []):
                    sync_references(node, project['production_assets'], pipeline.canvas, account['id'])
        return {'project': pipeline.story.mutate(account['id'], project_id, edit)}
    return pipeline
