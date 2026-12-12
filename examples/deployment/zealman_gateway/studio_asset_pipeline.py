"""Static visual assets: script extraction, independent projects and image jobs."""
import hashlib
import json
from math import sqrt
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
    config=plan['workflow_template']['_api_config']
    return any(on and (key.rsplit(':',1)[1] in ('prompt','text','positive') or config.get('apiNames',{}).get(key)=='prompt')
               for key,on in config.get('enabledParams',{}).items())


PHOTO_WORKFLOWS=('API-A08','API-D20','API-T15')
DELIVERY_WORKFLOWS=('API-A08','API-B13','API-B20','API-D14','API-D20')
DRAWN_STYLES={'anime','watercolor','lineart','ink','toon3d','stopmotion'}


def image_style_prompt(style, description):
    return f"ART DIRECTION — {style['name']}. {style['prompt']}\nScene: {description}"


def negative_style_prompt(style):
    if style['id'] in DRAWN_STYLES:
        return 'photograph, photographic rendering, live-action photography, realistic camera bokeh, watermark'
    return 'watermark, text overlay'


def delivery_sinks(plan):
    if not plan['id'].startswith(DELIVERY_WORKFLOWS):
        return ()
    return tuple(node for node,value in plan['workflow_template'].items()
                 if value.get('class_type') in ('SaveImage','SaveImageAdvanced')
                 and isinstance(value.get('inputs',{}).get('images'),list))


def apply_delivery_size(target, sinks, width, height):
    for sink in sinks:
        node=target[sink]
        identifier=max((int(key) for key in target if key.isdecimal()),default=0)+1
        target[str(identifier)]={'class_type':'ImageScale','inputs':{'image':node['inputs']['images'],
                                       'width':width,'height':height,'upscale_method':'lanczos','crop':'center'}}
        node['inputs']['images']=[str(identifier),0]


def image_size_fields(plan):
    template = plan['workflow_template']
    enabled = template['_api_config']['enabledParams']
    for node_id, node in template.items():
        if node_id == '_api_config':
            continue
        for width, height in (('width','height'), ('自定义宽','自定义高')):
            fields = (f'{node_id}:{width}', f'{node_id}:{height}')
            if all(enabled.get(field) for field in fields):
                return fields
    if plan['id'].startswith('API-C16-'):
        latent=template.get('21',{})
        inputs=latent.get('inputs',{})
        if (latent.get('class_type')=='EmptyLatentImage' and inputs.get('width')==['60',0] and inputs.get('height')==['61',0]
                and all(template.get(key,{}).get('class_type')=='INTConstant' for key in ('60','61'))):
            return ('60:value','61:value')
    if plan['id'].startswith('API-A01-'):
        config = template.get('118', {})
        nodes = (template.get('515', {}), template.get('516', {}))
        inputs = config.get('inputs', {})
        if (config.get('class_type') == 'CR SDXL Aspect Ratio' and inputs.get('aspect_ratio') == 'custom'
                and inputs.get('width') == ['515',0] and inputs.get('height') == ['516',0]
                and all(n.get('class_type') == 'INTConstant' and type(n['inputs'].get('value')) is int for n in nodes)):
            return ('515:value','516:value')
    return ()


def image_options(plan):
    from studio_ratios import IMAGE_RATIOS, ORIGINAL_RATIOS, VIDEO_RATIOS, video_dimensions
    enabled = plan['workflow_template']['_api_config']['enabledParams']
    fields = {key.rsplit(':',1)[1] for key,on in enabled.items() if on}
    selector = any(plan['workflow_template'][key.rsplit(':',1)[0]].get('class_type') == 'ResolutionSelector'
                   for key,on in enabled.items() if on and key.endswith(':aspect_ratio'))
    dimensions = image_size_fields(plan)
    delivery=bool(delivery_sinks(plan))
    ratios=list(IMAGE_RATIOS if dimensions else VIDEO_RATIOS if selector or delivery else ORIGINAL_RATIOS if 'aspect_ratio' in fields else ())
    qualities=[.4,1,2] if dimensions or 'megapixels' in fields or delivery else []
    canonical = dict.fromkeys(next(key for key in VIDEO_RATIOS if key.split()[0]==item.split()[0]) for item in ratios)
    matrix = []
    for ratio in canonical:
        for quality in qualities:
            entry={'aspect_ratio':ratio,'megapixels':quality}
            if dimensions:
                scale=VIDEO_RATIOS[ratio]
                area=1024*1024*quality
                entry['width'],entry['height']=(max(32,round(sqrt(area * factor)/32)*32) for factor in (scale,1/scale))
            elif delivery:
                entry['width'],entry['height']=video_dimensions(ratio,quality)
            matrix.append(entry)
    return {'aspect_ratios':ratios,'qualities':qualities,
            'size_mode':'sampling' if dimensions or selector else 'delivery' if delivery else 'preset',
            'default_width':864 if plan['id'].startswith(('API-A01','API-C16')) else None,
            'default_height':480 if plan['id'].startswith(('API-A01','API-C16')) else None,
            'size_matrix':matrix,
            'style_support':accepts_prompt(plan) and not plan['id'].startswith(PHOTO_WORKFLOWS)}



# 2026-12-12 v1.2 Method-1 & production p50 RTX 5090 measurements.
BENCHMARK_SECONDS = {'API-A01':41,'API-B18':33,'API-B20':48,'API-C16':22,'API-D18':67,
                     'API-T4':84,'API-T15':21,'API-U24-文武双修':271,'API-U06V9-9图3音':82,
                     'API-U03-minimax_h3_light':84,'API-U00-闹闹版':176,'API-U30':92,
                     'API-H28':174,'API-M20':20,'API-Z10':25}

WORKFLOW_GROUPS = (
    ('角色设定', ('API-T4','API-C19','API-B13','API-C18')),
    ('场景与道具', ('API-C16','API-B18','API-A01')),
    ('分镜图', ('API-D18','API-T10','API-D14')),
    ('补帧与放大', ('API-M','API-Z10','API-D20')),
    ('风格转绘', ('API-B20','API-T15','API-A08')),
)


def workflow_group(plan):
    if plan.get('postprocess'):
        return '补帧与放大'
    if plan.get('duration_key'):
        return '视频生成'
    return next((label for label,prefixes in WORKFLOW_GROUPS if plan['id'].startswith(prefixes)), '其他图像工作流')


VIDEO_LABELS = {
    'API-U24-文武双修': ('01 · H3-Hybrid(文武双修) · 推荐默认/15s多参考最稳', '原生支持15s长镜头，NVFP4轻显存0 OOM，文戏与动作均衡首选'),
    'API-U06V9-9图3音': ('02 · H3-Singularity(U06V9) · 多图多音极速短镜头', '单次采样+稀疏注意力，热态82s/0.80元分，多主体同框快出'),
    'API-U03-minimax_h3_light2v-文生视频加速版API-V2': ('03 · H3-FL2VA(U03加速) · 纯文案快速试镜唯一选', '无需参考图，NVFP4+8步Turbo，热态84s，适合文案快速试镜'),
    'API-U00-闹闹版_s': ('04 · H3-封装版(U00) · 9图1视频3音全模态兜底', '主力中唯一支持参考视频输入，复杂多模态参考兜底'),
    'API-U30': ('05 · H3-Singularity二采(U30) · 高精二采精修镜头', '3D Latent二采精修，热态92s且显存余量4.5GB，重点镜头提细节'),
}

WORKFLOW_DISPLAY_LABELS = {
    **VIDEO_LABELS,
    'API-H28-LTX2.3-高动态图生视频': ('06 · LTX-2.3(H28) · 单图高动态极速图生视频', '22B蒸馏FP8无清库，热态67s/0.70元分，单图大动态镜头首选'),
    'API-T15-MJ风格文生图': ('07 · Krea2-INT8(T15) · 电影质感20s极速文生图', 'Krea2 Turbo INT8电影LoRA，p50 20.5s，高频概念图/空镜首选'),
    'API-C16-短剧文生图专用-支持场景-角色': ('08 · Z-Image(C16) · 短剧场景与角色1080p直出', 'Z-Image 8步蒸馏+SeedVR2放大，p50 21.8s直出1942×1080'),
    'API-B18-Qwenimage2.1': ('09 · Qwen-Image2.1(B18) · 通用高精度中文提示词生图', 'Qwen-Image 2.1 INT8，p50 33.1s，中文长指令遵循度最佳'),
    'API-A01-文生图-Qwen2512高清放大': ('10 · Qwen2512+SeedVR2(A01) · 4K写实超清底图生成', '4步Lightning+写实LoRA+SeedVR2，p50 40.6s直出3686×2048'),
    'API-D18-klein9b真人剧制造机-多图编辑': ('11 · Flux2-Klein9B(D18) · 多图融合编辑换装同框', 'Klein 9B+LLM辅助+SeedVR2，16路参数支持多角色合成与换装'),
    'API-B20-Qwen-Image-2.1-Turbo高速编辑版': ('12 · Qwen-Image2.1-Turbo(B20) · 单图轻量快速指令修图', '单图快速局部编辑，p50 48.4s，适合轻量改图'),
    'API-T4-Krea2-int8-角色设定三视图': ('13 · Krea2-INT8(T4) · 角色设定标准三视图首选', 'RedCraft Krea2 INT8+LLM提示词改写，p50 84s稳定出正侧背三视图'),
    'API-M20-RelayVSR视频高速超分2x': ('14 · RelayVSR-INT8(M20) · 视频2x高速超分放大', '约20s极速2倍空间超分，显存仅13.1GB，配480p快出提画质'),
    'API-Z10-专业视频补帧': ('15 · GIMM-VFI(Z10) · 视频24→48fps流畅补帧', '约25s轻量插帧，显存仅5.9GB，提升动作流畅度'),
    'API-Z-连通测试': ('16 · 系统探针(Z) · 0.2s接口与队列连通自检', '无大模型轻量探针，校验上传、排队与返回链路'),
}


def native_video_registry(runtime):
    catalog={plan['id']:plan for plan in runtime.catalog}
    details={item['id']:item for item in workflow_details(runtime) if item['credits_per_second']}
    nodes=runtime.fleet.snapshot()['nodes']
    ordered=[key for key in VIDEO_LABELS if key in details] + [key for key in details if key not in VIDEO_LABELS]
    entries=[]
    for key in ordered:
        plan, info=catalog[key],details[key]
        config=plan['workflow_template']['_api_config']
        fields={k.rsplit(':',1)[1]:config.get('apiNames',{}).get(k,k.rsplit(':',1)[1])
                for k,on in config['enabledParams'].items() if on}
        duration=plan['duration_key']
        label,use=VIDEO_LABELS.get(key,(info['title'],info['description']))
        images=info['reference_slots']
        entry={'id':key,'provider':'mirror','label':label,'note':use,'status':info['status'],
               'machines':[n['id'] for n in nodes if n['enabled'] and key in n['workflows']],
               'new':key=='API-U24-文武双修','images':images,'requireImage':plan['reference_required'],
               'audios':0,'videos':0,'durationDefault':5,'durationOptions':list(range(1,16)),
               'durationKey':config.get('apiNames',{}).get(duration,duration.rsplit(':',1)[1]),
               'megapixelsOptions':list(info['video_qualities']),'megapixelsDefault':.4,
               'megapixelsLabel':'基础分辨率','sizeMultiple':32}
        if 'aspect_ratio' in fields:
            entry.update(sizeMode='aspect',aspectKey=fields['aspect_ratio'],megapixelsKey=fields.get('megapixels'))
        else:
            entry.update(sizeMode='wh',widthKey='param_4',heightKey='param_5')
        entries.append(entry)
    return entries


def workflow_details(runtime):
    from statistics import median
    from studio_accounts import video_qualities
    from studio_ratios import VIDEO_RATIOS
    config = runtime.operations.config() if hasattr(runtime,'operations') else {}
    enabled = config.get('enabled_workflows')
    snapshot = runtime.fleet.snapshot()
    descriptions = config.get('workflow_labels', {})
    details = []
    for plan in runtime.catalog:
        if enabled is not None and plan['id'] not in enabled:
            continue
        has_prompt = accepts_prompt(plan)
        if not (has_prompt or plan.get('postprocess') or plan.get('reference_required') and image_capacity(plan) and not plan.get('duration_key')):
            continue
        video = bool(plan.get('duration_key'))
        recent = runtime.accounts.rows(
            "SELECT updated_at-submitted_at AS seconds FROM jobs WHERE workflow=? AND status='done' AND submitted_at IS NOT NULL AND updated_at>submitted_at ORDER BY updated_at DESC LIMIT 20",
            (plan['id'],))
        nodes = [node for node in snapshot['nodes'] if node['enabled'] and not node['draining']
                 and node['health'].get('healthy') and plan['id'] in node['health'].get('available_workflows', [])]
        status = '空闲' if any(n['free_slots'] for n in nodes) else '繁忙' if nodes else '暂不可派发'
        extra = descriptions.get(plan['id'], {})
        default_label, default_desc = WORKFLOW_DISPLAY_LABELS.get(plan['id'], (plan['id'].removeprefix('API-'), ''))
        benchmark=next((seconds for prefix,seconds in BENCHMARK_SECONDS.items() if plan['id'].startswith(prefix)),None)
        estimate=round(median(row['seconds'] for row in recent)) if len(recent)>=3 else benchmark
        options={} if video else image_options(plan)
        for entry in options.get('size_matrix',[]):
            entry['estimated_seconds']=estimate
        details.append({'id':plan['id'], 'title':extra.get('title') or default_label,
                        'group':extra.get('group') or workflow_group(plan), 'status':status,
                        'execution':'ComfyUI · GPU 节点', 'billing':'2 积分/秒' if video else '占用 GPU，暂无视频积分扣费',
                        'estimated_seconds':estimate,
                        'reference_required':plan.get('reference_required',False), 'reference_slots':image_capacity(plan),
                        'description':extra.get('description') or default_desc, 'category':plan['category'], 'supports_prompt':has_prompt,
                        'postprocess':bool(plan.get('postprocess')),
                        'credits_per_second':2 if video else 0,
                        **({'aspect_ratios':list(VIDEO_RATIOS), 'video_qualities':video_qualities(plan)}
                           if video else options)})
    return details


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
        instructions=skill_prompt(style)
        if body.custom_skill.strip():instructions+="\n自定义 Skill 补充要求（沿用既有资产 JSON 格式）："+body.custom_skill.strip()
        result = self.story.ask(body, instructions, json.dumps({'script': text, 'style': style,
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
            current['asset_custom_skill_used'] = bool(body.custom_skill.strip())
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
        offered = self.runtime.operations.config().get('enabled_workflows')
        plans = {p['id']:p for p in self.runtime.catalog if not p.get('duration_key') and not p.get('postprocess') and (accepts_prompt(p) or p.get('reference_required') and image_capacity(p))
                 and (offered is None or p['id'] in offered)}

        def choose(prefixes, asked=''):
            return next((plan for prefix in prefixes for plan in plans.values()
                         if plan['id'].startswith(prefix) and (not asked or plan['id']==asked)), None)

        requested = list(dict.fromkeys(body.asset_keys)); assets = {a['key']: a for a in project.get('production_assets', [])}
        if set(requested) - assets.keys():
            raise HTTPException(404, '资产不属于该项目')
        prepared = []
        for key in requested:
            item = assets[key]
            ids = item.get('reference_ids', [])
            view_mode = body.view or ('turnaround' if item['kind']=='character' and not body.workflow_id else None)
            if view_mode=='turnaround':
                preferred=('API-T4','API-C19')
                plan=choose(preferred,body.workflow_id) or choose(preferred)
            elif view_mode:
                plan=choose(('API-D18',))
            elif body.workflow_id:
                plan=plans.get(body.workflow_id)
            elif ids:
                plan=choose(('API-D18','API-B20'))
            else:
                plan=choose(('API-C16','API-B18','API-A01'))
            if not plan:
                raise HTTPException(422, '对应的人物视图工作流尚未接入' if view_mode else '请选择已接入的图片工作流')
            workflow_id=plan['id']
            prompt = image_prompt(item, style_for(project))
            aspect_ratio = body.aspect_ratio
            if view_mode:
                if item['kind']!='character':
                    raise HTTPException(422, '人物视图只能用于角色设定')
                if view_mode=='turnaround':
                    aspect_ratio='3:2 (Photo)'
                    if workflow_id.startswith('API-T4'):
                        aspect_ratio='16:9 (Widescreen)'
                        prompt += '\nCharacter reference sheet in four equal horizontal columns, left to right: head close-up, front full body, side full body, back full body. Identical character, wardrobe and lighting. Keep each view inside its column.'
                    else:
                        prompt += '\nCreate one three-panel full-body character turnaround: front, exact side profile, and back, left to right. Identical character, wardrobe, scale, camera height, and plain lighting in all panels.'
                    if not image_capacity(plan):
                        ids=[]
                else:
                    ids=[item.get('view_images',{}).get('turnaround') or item['image_ids'][0]] if item.get('image_ids') else []
                    if not ids:
                        raise HTTPException(422,'请先生成三视图或为角色绑定一张基准图')
                    view={'front':'front','side':'side profile','back':'back','closeup':'face close-up'}[view_mode]
                    prompt += f'\nMatch the provided character and outfit. Render only the {view} view, with consistent lighting and anatomy.'

            if len(ids) > image_capacity(plan):
                raise HTTPException(422, '所选工作流不支持这些参考图，请选择支持图片参考的工作流或减少参考图')
            if plan.get('reference_required') and not ids:
                raise HTTPException(422, '此图片工作流需要参考图')
            images = [self.canvas.public_asset(self.canvas.asset(account['id'], value))['url'] for value in ids]
            options=image_options(plan)
            model = Generation(workflow_id=workflow_id, prompt=prompt, images=images,
                aspect_ratio=aspect_ratio if options['aspect_ratios'] else None,
                megapixels=body.megapixels if options['qualities'] else None,
                project_id=project['id'], script_id=project.get('script_id'), asset_key=key, asset_view=view_mode,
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
        from studio_accounts import REFERENCE_STRENGTH_FIELDS
        plans = {plan['id']:plan for plan in runtime.catalog}
        items = [w for w in workflow_details(runtime) if not w['credits_per_second'] and not w['postprocess']]
        for item in items:
            fields = {key.split(':',1)[1] for key,on in plans[item['id']]['workflow_template']['_api_config']['enabledParams'].items() if on}
            item['reference_strength'] = bool(fields & REFERENCE_STRENGTH_FIELDS)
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
