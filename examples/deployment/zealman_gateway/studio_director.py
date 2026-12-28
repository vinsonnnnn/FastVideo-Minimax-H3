"""H3 JSONL contract, project style, and frame-dependent video submission."""
import hashlib
import io
import json
from pathlib import Path
import random
import re
import subprocess
import tempfile
import urllib.request

from fastapi import HTTPException, Request
from pydantic import BaseModel, Field

from studio_canvas import REFERENCE_WORKFLOW, TEXT_WORKFLOW

DIRECTOR_ID='h3-storyboard-director'
SECTIONS=('subject_definitions','summary','retention_analysis','detailed_description','overall_soundscape','non_diegetic_music')
STYLE_ROWS=[
 ('cinematic','写实电影','Live-action realism, natural skin, motivated soft light, restrained color, smooth camera movement.'),
 ('xuanhuan','新中式玄幻CG','Chinese fantasy realistic CG, sculpted light, detailed fabrics, tactile surfaces, controlled atmospheric depth.'),
 ('period','古装写实','Period-film realism, muted earth colors, woven fabrics, window light, measured camera movement.'),
 ('anime','二维动画','Hand-drawn animation, clean contours, cel shading, expressive poses, consistent painted backgrounds.'),
 ('toon3d','三维动画','Stylized 3D animation, rounded forms, tactile materials, soft bounce light, readable character motion.'),
 ('ink','水墨国风','Ink-wash animation, rice-paper texture, restrained monochrome, flowing brush edges, layered depth.'),
 ('watercolor','水彩绘本','Traditional transparent watercolor illustration on textured paper, pigment blooms, diluted washes, hand-painted edges and illustrated shapes.'),
 ('lineart','简笔画','Minimal hand-drawn black ink outlines on plain white paper, simple shapes, clean contours, no gradients or shading.'),
 ('stopmotion','定格纸偶','Handcrafted stop-motion, cut-paper surfaces, miniature sets, tactile shadows, deliberate pose changes.'),
 ('noir','黑白悬疑','Monochrome noir, directional hard light, deep shadows, geometric framing, restrained motion.'),
 ('retro','复古胶片','Retro film texture, warm highlights, subtle grain, softened contrast, steady observational framing.'),
 ('scifi','科幻霓虹','Science-fiction realism, cool architecture, selective neon accents, coherent reflections, deliberate camera paths.'),
 ('documentary','生活纪实','Observational realism, available light, honest textures, natural color, subtle handheld movement.'),
 ('commercial','商业广告','Product-focused realism, clean surfaces, precise highlights, balanced color, controlled camera movement.')]
STYLES=[{'id':key,'name':name,'prompt':prompt} for key,name,prompt in STYLE_ROWS]


def style_for(project):
    return project.get('visual_style') or dict(STYLES[0])


def director_prompt(style):
    source=(Path(__file__).parent/'story_skills'/DIRECTOR_ID/'references/director-source.txt').read_text(encoding='utf-8-sig').replace('\\r\\n','\n')
    source=re.sub(r'^画风：.*', '画风：'+style['prompt']+'。不要背景音乐，不得修改删减剧情',source,count=1)
    return source+(
        '\n应用约束：根据剧本写成可拍摄的镜头，不要直接复制剧本段落。'
        '镜头中的已知人物、场景和道具使用资产清单的 @alias，在主体定义和画面描述中引用。'
        '资产只有文字描述或未附实际媒体时，不要编造 Picture 编号或声称看过附件。'
        '资产行必须在卡片前，卡片只输出六段提示词的 JSONL。'
    )


def aliases(project):
    result={}
    for index,item in enumerate(project.get('production_assets',[])):
        alias=re.sub(r'[\s(),，/\\@]','',item['name']) or 'Asset'+str(index+1)
        while alias in result:alias+='_'+str(index+1)
        result[alias]=item
    return result


def split_sections(prompt):
    matches=list(re.finditer(r'(?m)^('+ '|'.join(SECTIONS)+r')\s*:',prompt))
    if [m[1] for m in matches]!=list(SECTIONS):raise HTTPException(422,'每张提示词必须包含顺序固定的六段H3格式')
    values={m[1]:prompt[m.end():matches[i+1].start() if i+1<len(matches) else len(prompt)].strip() for i,m in enumerate(matches)}
    if any(not text for text in values.values()):raise HTTPException(422,'H3六段内容不能为空')
    if '[Shot 1]' not in values['detailed_description']:raise HTTPException(422,'详细描述需包含[Shot 1]')
    return values


def join_sections(values):return '\n\n'.join(key+':\n'+values[key] for key in SECTIONS)


def asset_mentions(text, mapping, *, mark_names=False):
    """Return normalized handles and the canonical names they reference."""
    names = {name: name for name in mapping}
    if mark_names:
        candidates = {}
        for name, item in mapping.items():
            for display in [item['name'], *item.get('aliases', [])]:
                candidates.setdefault(display.strip(), set()).add(name)
        for display, targets in candidates.items():
            if display and len(targets) == 1:
                names.setdefault(display, next(iter(targets)))
    patterns = []
    explicit={item['key']:name for name,item in mapping.items()}
    displays={}
    for name,item in mapping.items():
        displays.setdefault(item['name'],[]).append(name)
    explicit.update({display:targets[0] for display,targets in displays.items() if len(targets)==1 and display not in explicit})
    for token in sorted(explicit,key=len,reverse=True):
        if token not in names:
            patterns.append(r'@\{'+re.escape(token)+r'\}')
    for name in sorted(names, key=len, reverse=True):
        suffix = r'(?![a-zA-Z0-9_])' if name[-1:].isascii() and name[-1:].isalnum() else ''
        prefix = r'(?<![a-zA-Z0-9_@])' if name[:1].isascii() else r'(?<!@)'
        bare = prefix if mark_names and len(name) > 1 else r'(?=@)'
        patterns.append(r'@\{'+re.escape(name)+r'\}|(?:@|'+bare+')'+re.escape(name)+suffix)
    if not patterns:
        return text, []
    # Preserve quoted dialogue while tagging visual references in prose.
    quoted = r'“[^”\n]*”|「[^」\n]*」|"[^"\n]*"'
    contract = re.compile('(?P<dialogue>'+quoted+')|(?P<asset>'+'|'.join(patterns)+')')
    found = []
    def replace(match):
        if match['dialogue']:
            return match[0]
        handle=match['asset'].removeprefix('@')
        canonical=explicit.get(handle[1:-1],names.get(handle[1:-1])) if handle.startswith('{') else names[handle]
        if canonical not in found:
            found.append(canonical)
        return '@'+canonical
    return contract.sub(replace,text), found


def normalized_prompt(prompt,project):
    values=split_sections(prompt)
    detail=values['detailed_description'];detail=detail[detail.index('[Shot 1]'):]
    values['detailed_description']='Visual style: '+style_for(project)['prompt']+'\n'+detail
    values['non_diegetic_music']='N/A'
    return join_sections(values)


def parse_jsonl(text,project,limit):
    mapping=aliases(project);rows=[];seen_cards=False;defined=set();shots=[];cards=[]
    for line in text.splitlines():
        if not line.strip():continue
        try:row=json.loads(line)
        except ValueError:raise HTTPException(502,'导演Skill未返回合法JSONL，原分镜已保留') from None
        if not isinstance(row,dict):raise HTTPException(502,'JSONL每行须为对象')
        if 'type' in row:
            if seen_cards or set(row)-{'type','name','desc','aliases'} or row.get('type') not in ('character','scene','prop'):
                raise HTTPException(502,'资产行格式或顺序不正确')
            name=row.get('name')
            if name not in mapping or name in defined or not isinstance(row.get('desc'),str):raise HTTPException(502,'资产名必须唯一并匹配已有资产清单')
            expected={'character':'character','location':'scene','prop':'prop'}[mapping[name]['kind']]
            if row['type']!=expected:raise HTTPException(502,'导演资产类型与清单不一致')
            spec=mapping[name]
            canonical={'type':expected,'name':name,'desc':spec['description']}
            if spec.get('aliases'):
                canonical['aliases']=spec['aliases']
            defined.add(name);rows.append(canonical);continue
        seen_cards=True
        reason = row.pop('duration_reason', '')
        if not isinstance(reason, str):
            reason = ''
        if set(row)!={'no','duration','prompt'} or type(row.get('no')) is not int or row['no']!=len(shots)+1 or type(row.get('duration')) is not int or not 1<=row['duration']<=15 or not isinstance(row.get('prompt'),str):
            raise HTTPException(502,'卡片编号须连续，时长须为1–15整数秒')
        used=[]
        try:
            sections=split_sections(row['prompt'])
            for key,value in sections.items():
                marked, referenced = asset_mentions(value,mapping,mark_names=key in SECTIONS[:4])
                remainder = marked
                for name in sorted(referenced,key=len,reverse=True):
                    remainder = remainder.replace('@'+name,'')
                if '@' in re.sub(r'“[^”\n]*”|「[^」\n]*」|"[^"\n]*"', '', remainder):
                    raise HTTPException(422,'卡片含未知资产引用')
                for name in referenced:
                    if name not in used:
                        used.append(name)
                sections[key]=marked
            _, defined_subjects = asset_mentions(sections['subject_definitions'], mapping)
            additions = ['@'+name+' — '+mapping[name]['description'] for name in used
                         if mapping[name]['kind']=='character' and name not in defined_subjects]
            if additions:
                original = sections['subject_definitions']
                sections['subject_definitions'] = '\n'.join(([original] if original.upper()!='N/A' else [])+additions)
            prompt=normalized_prompt(join_sections(sections),project)
        except HTTPException as error:raise HTTPException(502,error.detail) from None
        if len(used)>9:raise HTTPException(502,'单镜头最多9项资产参考')
        for name in used:
            if name not in defined:
                spec=mapping[name]
                rows.append({'type':'scene' if spec['kind']=='location' else spec['kind'],
                             'name':name,'desc':spec['description'],'aliases':spec.get('aliases',[])})
                defined.add(name)
        cards.append({**row,'prompt':prompt})
        shots.append({'title':'镜头'+str(row['no']),'prompt':prompt,'seconds':row['duration'],
                      'duration_reason':reason.strip()[:350], 'asset_keys':[mapping[name]['key'] for name in used]})
    if not shots or len(shots)>limit:raise HTTPException(502,'卡片数量为空或超过本批上限')
    return rows+cards,shots


class StyleInput(BaseModel):
    style_id:str
    custom_prompt:str=Field(default='',max_length=2000)


class ContinuityInput(BaseModel):
    enabled:bool=False
    source_node_id:str|None=None
    frame:str=Field(default='last',pattern='^(last|random|at|upload)$')
    timestamp:float=Field(default=0,ge=0,le=60,allow_inf_nan=False)
    reference_asset_id:str|None=None
    source_job_id:str|None=None
    seed:int=Field(default=0,ge=0,le=2**31-1)


def supports_continuity(plan):
    from studio_asset_pipeline import image_bindings
    return 8 in image_bindings(plan).values()


def continuity_prompt(prompt):
    note='Use <Picture 9> as the opening composition reference for framing, gaze, wardrobe and lighting continuity.'
    if note in prompt:
        return prompt
    if 'detailed_description:' in prompt:
        return prompt.replace('detailed_description:','detailed_description:\n'+note,1)
    return prompt+'\n'+note


class Director:
    def __init__(self,app,runtime):self.app,self.runtime,self.canvas,self.accounts=app,runtime,runtime.canvas,runtime.accounts

    def describe_source(self,owner,project_id,project=None,script=None):
        from studio_story import SKILL_ID, StoryboardPlan
        from studio_asset_pipeline import SKILL_ID as ASSET_SKILL
        project=project if project is not None else self.canvas.project(owner,project_id)
        script=script if script is not None else self.canvas.script(owner,project.get('script_id'))
        prior=project.get('storyboard_settings') or {}
        defaults=StoryboardPlan(project_id=project_id).model_dump(include={'mode','seconds','shot_count','total_seconds'})
        settings=defaults | {key:prior[key] for key in defaults if key in prior}
        episodes=script.get('episodes')
        episode_seconds=script.get('episode_seconds')
        target=episodes*episode_seconds if type(episodes) is int and type(episode_seconds) is int else None
        if 'total_seconds' not in prior and type(target) is int and 1<=target<=300:
            settings['total_seconds']=target
            settings['shot_count']=max(settings['shot_count'],(target+14)//15)
        assets=project.get('production_assets',[])
        extraction=project.get('asset_extraction') or {}
        digest=hashlib.sha256(script['text'].encode()).hexdigest()
        origin='unrecorded'
        if extraction.get('script_sha256') and extraction.get('source')=='script':
            origin='current' if extraction['script_sha256']==digest else 'script_changed'
        elif extraction.get('source')=='storyboard':
            origin='derived_from_storyboard'
        return {'script':{'id':script['id'],'title':script['title'],'novel_id':script.get('novel_id'),
                          'skill':SKILL_ID if script.get('skill_id')==SKILL_ID else None,
                          'sha256':digest,'source_range':script.get('source_range'),'episodes':episodes,
                          'episode_seconds':episode_seconds,'target_seconds':target},
                'assets':{'count':len(assets),'illustrated':sum(bool(a.get('image_ids')) for a in assets),
                          'skill':project.get('asset_skill') or None,'configured_skill':ASSET_SKILL,'origin':origin},
                'director_skill':DIRECTOR_ID,'style':style_for(project),'settings':settings,
                'last_plan':project.get('storyboard_source')}

    def plan(self,account,body):
        from studio_story import ShotSpec,completion_text
        project=self.canvas.project(account['id'],body.project_id)
        script=self.canvas.script(account['id'],project.get('script_id'))
        adjustments=[]
        script_text=script['text']
        if len(script_text)>30000:
            cut=script_text.rfind('\n', 20000, 30000)
            limit=cut if cut>0 else 30000
            adjustments.append(f'剧本共 {len(script_text)} 字，已自动截取前 {limit} 字拆镜')
            script_text=script_text[:limit]
        if not project.get('production_assets'):raise HTTPException(422,'请先建立资产清单')
        provider,model=self.app.state.story.model(body, stage='storyboard')
        source=self.describe_source(account['id'],project['id'],project,script)
        preset=None
        preset_settings={}
        if body.preset_id:
            rows=self.accounts.rows('SELECT payload FROM storyboard_presets WHERE id=? AND user_id=?',
                                    (body.preset_id,account['id']))
            if not rows:
                raise HTTPException(404,'分镜方案不存在，请重新选择')
            preset_settings=json.loads(rows[0]['payload'])
            preset={'id':body.preset_id,'name':preset_settings['name']}
        settings={key:getattr(body,key) if key in body.model_fields_set else preset_settings.get(key,value)
                  for key,value in source['settings'].items()}
        if not preset and 'total_seconds' not in body.model_fields_set and 'total_seconds' not in (project.get('storyboard_settings') or {}):
            bound=settings['seconds'] if settings['mode']=='time' else 15
            if settings['total_seconds'] and settings['total_seconds']>settings['shot_count']*bound:
                settings['total_seconds']=None
        # Auto-normalize out-of-range or inconsistent parameters instead of rejecting with 422
        raw_count=int(settings.get('shot_count') or 12)
        shot_count=max(1,min(20,raw_count))
        if shot_count!=raw_count:
            adjustments.append(f'镜头数上限已从 {raw_count} 自动修正为 {shot_count}')
        raw_sec=int(settings.get('seconds') or 5)
        seconds=max(1,min(15,raw_sec))
        if seconds!=raw_sec:
            adjustments.append(f'单镜参考/上限时长已从 {raw_sec} 秒自动修正为 {seconds} 秒')
        mode=settings.get('mode') if settings.get('mode') in ('semantic','sentence','time','count') else 'semantic'
        max_seconds=seconds if mode=='time' else 15
        total_seconds=settings.get('total_seconds')
        if total_seconds is not None:
            raw_total=int(total_seconds)
            total_seconds=max(1,min(300,raw_total))
            if total_seconds!=raw_total:
                adjustments.append(f'全段总时长已从 {raw_total} 秒自动修正为 {total_seconds} 秒')
            upper=shot_count*max_seconds
            if total_seconds>upper:
                adjustments.append(f'全段总时长 {total_seconds} 秒超出 {shot_count} 镜×{max_seconds} 秒上限，已自动调整为 {upper} 秒')
                total_seconds=upper
            elif mode=='count' and total_seconds<shot_count:
                adjustments.append(f'全段总时长 {total_seconds} 秒小于目标镜头数 {shot_count}，已自动调整为 {shot_count} 秒')
                total_seconds=shot_count
        settings={'mode':mode,'shot_count':shot_count,'seconds':seconds,'total_seconds':total_seconds}
        body=body.model_copy(update=settings | {'custom_skill':body.custom_skill if 'custom_skill' in body.model_fields_set
                                               else preset_settings.get('custom_skill','')})
        fields=('key','kind','name','description','aliases','prompt')
        base_material={'script':script_text,'script_plan':{key:source['script'][key] for key in
                    ('source_range','episodes','episode_seconds','target_seconds')},
                  'assets':[{'alias':name,**{key:item[key] for key in fields if key in item},
                             'has_reference_image':bool(item.get('image_ids'))} for name,item in aliases(project).items()],
                  'visual_style':source['style']['prompt']}
        orig_shot_count=body.shot_count
        cur_shot_count=body.shot_count
        cur_total=body.total_seconds
        rows=shots=None
        for attempt in range(3):
            cur_settings={'mode':body.mode,'shot_count':cur_shot_count,'seconds':body.seconds,'total_seconds':cur_total}
            material={**base_material,'storyboard_settings':cur_settings,
                      'max_cards':cur_shot_count,'target_seconds_per_card':body.seconds}
            instructions = {
                'semantic':'按语义、场景切换、关键动作和说话轮次拆镜。合并同场景的连续叙述，不按句强制切镜。',
                'sentence':'按句切镜，当连续句构成同一动作或超过镜头上限时合并并保留原意。',
                'time':f'优先遵守单镜时长上限 {body.seconds} 秒，较长台词拆成连续镜头。',
                'count':f'尽量输出 {cur_shot_count} 个镜头，使主要动作和对话节奏清晰。',
            }
            timing = instructions[body.mode]+(f' 镜头平均目标 {body.seconds} 秒，动作为主的短一些，情绪和对话留有反应时间。'
                ' 卡片行另给一个简短的 duration_reason 字符串，说明该镜头时长如何匹配动作、对白或停顿。')
            if cur_total:
                timing += f' 所有镜头加起来必须恰好 {cur_total} 秒。'
            if attempt>0:
                timing += ' 请保持每镜描述精炼紧凑，严格控制在单次输出长度内避免截断。'
            if body.custom_skill.strip():timing+='\n自定义 Skill 补充要求（沿用 H3 六段与 JSONL 规范）：'+body.custom_skill.strip()
            response=self.app.state.story.services['remote_json'](provider,'/chat/completions',{'model':model,'messages':[
                {'role':'system','content':director_prompt(style_for(project))+'\n剧本与资产清单为当前项目的事实来源。使用已登记的人物、场景和道具及其设定，保留身份、服装、空间结构、事件顺序与对白。不重写资产设定，不假称看过参考图。当前分镜参数优先于剧本预估。\n节奏要求：'+timing}, {'role':'user','content':json.dumps(material,ensure_ascii=False)}],'stream':False})
            try:
                rows,shots=parse_jsonl(completion_text(response),project,cur_shot_count)
                break
            except HTTPException as exc:
                if exc.status_code==502 and '截断' in str(exc.detail) and attempt<2 and cur_shot_count>4:
                    cur_shot_count=max(4,cur_shot_count//2)
                    if cur_total and cur_total>cur_shot_count*max_seconds:
                        cur_total=None
                    continue
                if exc.status_code==502 and '截断' in str(exc.detail):
                    raise HTTPException(502,f'模型输出仍被截断（已自动尝试降至 {cur_shot_count} 镜），原分镜已保留；请缩短单次剧本篇幅或更换输出上限更高的文本模型后重试') from None
                raise
        if cur_shot_count!=orig_shot_count:
            adjustments.append(f'模型输出触及长度上限，已自动将镜头数从 {orig_shot_count} 调整为 {cur_shot_count} 并重新拆镜成功')
            if body.total_seconds and cur_total is None:
                adjustments.append('为避免再次超长截断，本次已自动放开全段总时长限制')
        settings={'mode':body.mode,'shot_count':cur_shot_count,'seconds':body.seconds,'total_seconds':cur_total}
        if body.mode=='time' or cur_total:
            durations=[min(shot['seconds'], max_seconds) for shot in shots]
            if cur_total:
                min_possible,max_possible=len(shots),len(shots)*max_seconds
                if cur_total<min_possible or cur_total>max_possible:
                    aligned=max(min_possible,min(cur_total,max_possible))
                    adjustments.append(f'实际生成 {len(shots)} 个镜头，全段总时长已从 {cur_total} 秒自动对齐为 {aligned} 秒')
                    cur_total=aligned
                    settings['total_seconds']=cur_total
                while sum(durations)!=cur_total:
                    direction=1 if sum(durations)<cur_total else -1
                    target=next(i for i in sorted(range(len(shots)),key=lambda i:direction*durations[i])
                                if 1<=durations[i]+direction<=max_seconds)
                    durations[target]+=direction
            for shot, row, duration in zip(shots,rows[-len(shots):],durations,strict=True):
                shot['seconds']=row['duration']=duration
        for shot in shots:
            pacing=shot['duration_reason'] or '按对白、动作和情绪节奏给出的建议时长'
            if body.mode=='time':pacing+=f'（单镜上限 {max_seconds} 秒）'
            if cur_total:pacing+=f'，已对齐全段 {cur_total} 秒'
            shot['duration_reason']=pacing
        def stamp(current):
            current_script=self.canvas.script(account['id'],current.get('script_id'))
            if (current_script['id']!=script['id'] or current_script['text']!=script['text']
                    or current.get('production_assets')!=project.get('production_assets')
                    or style_for(current)!=style_for(project) or current.get('nodes')!=project.get('nodes')):
                raise HTTPException(409,'推理期间剧本、资产、风格或分镜已有更新，请重新生成')
            current.update(director_skill=DIRECTOR_ID,director_custom_skill_used=bool(body.custom_skill.strip()),
                           director_jsonl=rows,storyboard_settings=settings,
                           storyboard_source={key:source[key] for key in ('script','assets','style','director_skill')} |
                           {'preset':preset,'custom_skill_used':bool(body.custom_skill.strip())})
        result=self.app.state.story.save_shots(account['id'],project['id'],[ShotSpec(**shot) for shot in shots],
                                               new_plan=True,before_save=stamp)
        return {'project':result,'adjustments':adjustments}

    def update_continuity(self, user_id, project, index, body):
        nodes = project['nodes']
        node = nodes[index]
        source = body.source_node_id or next((item['id'] for item in reversed(nodes[:index])
                                              if item.get('type')=='api'),None)
        if node.get('reference_lock') and (body.model_dump() | {'source_node_id':source}) != node.get('continuity'):
            raise HTTPException(422,'请先解锁参考图，再修改接续设置')
        refs = node.get('images', [])
        anchor = node.get('continuity_frame') or {}
        if body.enabled and body.frame == 'upload':
            if not body.reference_asset_id:
                raise HTTPException(422, '请上传或选择参考图片')
            self.canvas.asset(user_id, body.reference_asset_id)
        if body.enabled and body.frame != 'upload' and not any(n['id']==source and n.get('type')=='api' for n in nodes[:index]):
            raise HTTPException(422, '接续来源必须在当前镜头之前，请关闭接续或重新选帧')
        if body.enabled and body.source_job_id:
            rows = self.accounts.rows("SELECT context_json FROM jobs WHERE id=? AND user_id=? AND status='done' AND seconds>0",
                                      (body.source_job_id, user_id))
            context = json.loads(rows[0]['context_json']) if rows else {}
            if context.get('project_id') != project['id'] or context.get('scene_id') != source:
                raise HTTPException(422, '参考视频与来源镜头不匹配')
        has_ninth = len(refs)>8 and refs[8]
        if body.enabled and has_ninth and refs[8].get('id') != anchor.get('asset_id'):
            raise HTTPException(422, '图9已存有普通参考图，请移到其他槽位再启用接续')
        saved = {**body.model_dump(), 'source_node_id':source}
        if saved != node.get('continuity'):
            node.pop('continuity_frame', None)
            if has_ninth and refs[8].get('id') == anchor.get('asset_id'):
                refs[8] = None
        node['continuity'] = saved

    def save_continuity(self, user_id, project_id, node_id, body, expected_revision=None):
        def edit(project):
            index = next((i for i,n in enumerate(project['nodes']) if n['id']==node_id), None)
            if index is None:
                raise HTTPException(404, '镜头不存在')
            self.update_continuity(user_id, project, index, body)
        return self.app.state.story.mutate(user_id, project_id, edit, expected_revision)

    def source_job(self, owner, project_id, link, completed=False):
        eligible=" AND status='done'" if completed else ''
        rows=self.accounts.rows(
            "SELECT * FROM jobs WHERE user_id=? AND seconds>0"+eligible+
            " AND json_extract(context_json,'$.project_id')=? AND json_extract(context_json,'$.scene_id')=?"
            " ORDER BY created_at DESC,id DESC", (owner,project_id,link.get('source_node_id')))
        return next((job for job in rows if not link.get('source_job_id') or job['id']==link['source_job_id']),None)

    def saved_frame(self, owner, node):
        link=node.get('continuity') or {}
        frame=node.get('continuity_frame') or {}
        if not link.get('enabled') or not frame.get('asset_id') or frame.get('frame')!=link.get('frame'):
            return None
        if link.get('frame')=='at' and (frame.get('source_job_id')!=link.get('source_job_id')
                                      or abs(frame.get('timestamp',0)-link.get('timestamp',0))>.001):
            return None
        try:
            return self.canvas.asset(owner,frame['asset_id'])
        except HTTPException:
            return None

    def with_frame(self, body, images, asset, plan, locked=False):
        if not supports_continuity(plan):
            raise HTTPException(422,'请选择支持图9接续的工作流，例如 U00 或 U24')
        images=(images+['']*9)[:9]
        images[8]=self.canvas.public_asset(asset)['url']
        prompt=body.prompt
        note='<Picture 9> is the selected opening composition reference.'
        if 'subject_definitions:' in prompt and not locked:
            sections=split_sections(prompt)
            sections['subject_definitions']+='\n'+note
            sections['detailed_description']=note+'\n'+sections['detailed_description']
            prompt=join_sections(sections)
        else:
            prompt+='\n'+note
        return body.model_copy(update={'images':images,'image':None,'prompt':continuity_prompt(prompt)}),None

    def locked_references(self, owner, body):
        if not body.project_id or not body.scene_id:
            return {}
        project=self.canvas.project(owner,body.project_id)
        node=next((node for node in project['nodes'] if node['id']==body.scene_id),{})
        if node.get('reference_lock') is not True:
            return {}
        incoming=body.images or ([body.image] if body.image else [])
        result={}
        for index, ref in enumerate(node.get('images',[])[:9]):
            if not isinstance(ref,dict):
                continue
            uri=ref.get('path') or ref.get('url') or ref.get('id')
            if not uri:
                continue
            # Browser-local uploads become owned assets when the native worker
            # uploads this submission. Persistent server-owned slots use their saved asset.
            if ref.get('source')=='local' or uri.startswith(('blob:','data:','local:')):
                uri=incoming[index] if index<len(incoming) else None
            asset=self.canvas.reference_asset(owner,uri) if uri else None
            if not asset:
                raise HTTPException(422,'锁定参考图未上传完成，请重新上传后锁定')
            result[index]=asset
        if not result:
            raise HTTPException(422,'参考图锁定至少需要一张图片')
        return result

    def reference_consistency(self, job, result, asset_ids):
        """Compare color and coarse composition across three frames as a visual aid."""
        from PIL import Image, ImageStat, ImageChops
        import imageio_ffmpeg
        from studio_node_canvas import result_video

        def thumbnail(image):
            return image.convert('RGB').resize((32,32),Image.Resampling.BILINEAR)

        url=result_video(result)
        assets=self.accounts.rows("SELECT * FROM media WHERE id=? AND user_id=? AND job_id=?",
                                  (url.rsplit('/',1)[-1],job['user_id'],job['id'])) if url else []
        if not assets:
            return None
        try:
            refs=[]
            for identifier in asset_ids:
                asset=self.canvas.asset(job['user_id'],identifier)
                with Image.open(io.BytesIO(self.canvas.bytes(asset))) as image:
                    refs.append(thumbnail(image))
            with tempfile.TemporaryDirectory(prefix='lichtv-visual-check-') as directory:
                video=Path(directory)/'result.mp4'
                with self.runtime.open_media(assets[0]) as response, video.open('wb') as stream:
                    remaining=32*1024*1024
                    while chunk:=response.read(min(1024*1024,remaining+1)):
                        remaining-=len(chunk)
                        if remaining<0:
                            return None
                        stream.write(chunk)
                binary=imageio_ffmpeg.get_ffmpeg_exe()
                frames=[]
                for fraction in (.08,.40,.72):
                    data=subprocess.run([binary,'-hide_banner','-loglevel','error','-ss',str(job['seconds']*fraction),
                                         '-i',str(video),'-frames:v','1','-vf','scale=32:32','-pix_fmt','rgb24',
                                         '-f','rawvideo','-'],capture_output=True,check=True,timeout=8).stdout
                    if len(data)==32*32*3:
                        frames.append(Image.frombytes('RGB',(32,32),data))
            if not frames or not refs:
                return None
            def similarity(left,right):
                colors=sum(abs(a-b) for a,b in zip(left.histogram(),right.histogram()))/(2*32*32*3)
                layout=sum(ImageStat.Stat(ImageChops.difference(left,right)).mean)/(3*255)
                return 1-(.45*colors+.55*layout)
            score=sum(max(similarity(frame,ref) for ref in refs) for frame in frames)/len(frames)
            return {'level':'高' if score>=.70 else '中' if score>=.52 else '低','method':'色彩与构图粗略对照'}
        except (HTTPException, OSError, ValueError, subprocess.SubprocessError):
            return None

    def project_video_status(self, owner, project):
        results={}
        rows=self.accounts.rows("SELECT result,context_json FROM jobs WHERE user_id=? AND status='done' "
            "AND json_extract(context_json,'$.project_id')=? AND json_type(result,'$.reference_consistency') IS NOT NULL "
            "ORDER BY created_at DESC,id DESC", (owner,project['id']))
        for row in rows:
            node=json.loads(row['context_json']).get('scene_id')
            results.setdefault(node,json.loads(row['result'])['reference_consistency'])
        return {node['id']:self.continuity_status(owner,project,node) | {'consistency':results.get(node['id'])}
                for node in project['nodes'] if (node.get('continuity') or {}).get('enabled') or node.get('reference_lock')}

    def continuity_status(self, owner, project, node):
        link=node.get('continuity') or {}
        if not link.get('enabled'):
            return {'state':'disabled'}
        source=next((n for n in project['nodes'] if n['id']==link.get('source_node_id')),None)
        data={'source_id':source['id'] if source else None,
              'source_title':(source.get('title') or '镜头 '+str(source.get('folderName',''))) if source else None}
        job=self.source_job(owner,project['id'],link) if source else None
        saved=self.saved_frame(owner,node)
        current=not job or link.get('frame') not in ('last','random') or job['id']==node.get('continuity_frame',{}).get('source_job_id')
        if saved and current or link.get('frame')=='upload' and link.get('reference_asset_id'):
            return data | {'state':'ready','reference_slot':9,'frame_url':node.get('continuity_frame',{}).get('url')}
        state={'done':'done','failed':'retry','cancelled':'retry'}.get(job['status'],'queued') if job else 'missing'
        return data | {'state':state}

    def submission(self,body,user,plan,locked=None):
        if not body.project_id:return body,None
        project=self.canvas.project(user['id'],body.project_id)
        node=next((n for n in project['nodes'] if n['id']==body.scene_id),None)
        prompt=body.prompt
        if locked:
            from studio_asset_pipeline import image_capacity
            if max(locked)>=image_capacity(plan):
                raise HTTPException(422,'该工作流无法接收全部锁定参考图，请切换工作流或先解锁')
            images=(list(body.images or ([body.image] if body.image else []))+['']*9)[:9]
            tags=[]
            for index,asset in locked.items():
                images[index]=self.canvas.public_asset(asset)['url']
                if index!=8 or not node.get('continuity_frame'):
                    tags.append(f'<Picture {index+1}>')
            while images and not images[-1]:
                images.pop()
            anchor=', '.join(tags) or '<Picture 9>'
            direction=('Preserve the visible identities, faces, costumes, scenery, palette and illustration style in '
                       +anchor+'. Animate the action, timing and camera described below.\n')
            body=body.model_copy(update={'prompt':direction+prompt,'images':images,'image':None})
            prompt=body.prompt
        elif plan.get('duration_key'):
            if re.search(r'(?m)^subject_definitions:',prompt):prompt=normalized_prompt(prompt,project)
            elif project.get('visual_style'):prompt+='\nVisual style: '+style_for(project)['prompt']+'\nNo background music.'
        elif project.get('visual_style'):prompt+='\nVisual style: '+style_for(project)['prompt']
        mapping=aliases(project) if not locked else {}
        prompt,_=asset_mentions(prompt,mapping)
        structured=bool(re.search(r'(?m)^subject_definitions:',prompt))
        refs=node.get('images',[]) if node else []
        # Asset handles remain editable in the UI; only the server translates
        # them into model reference tags for this particular shot.
        for name,item in sorted(mapping.items(),key=lambda pair:-len(pair[0])):
            ordinal=next(i for i,a in enumerate(project.get('production_assets',[]),1) if a['key']==item['key'])
            suffix = r'(?![a-zA-Z0-9_])' if name[-1:].isascii() and name[-1:].isalnum() else ''
            image_id=node.get('production_refs',{}).get(item['key']) if node else None
            slot=next((i for i,ref in enumerate(refs,1) if ref and ref.get('id')==image_id),None)
            reference=f'<Subject {ordinal}>' if structured else f"{item['name']} <Picture {slot}>" if slot else (
                f"{item['name']}（{item['description']}）")
            prompt=re.sub(r'@'+re.escape(name)+suffix,lambda _:reference,prompt)
        if not locked and node and node.get('asset_keys') and re.search(r'(?m)^subject_definitions:',prompt):
            sections=split_sections(prompt);definitions=[];refs=node.get('images',[])
            for key in node['asset_keys']:
                spec=next((a for a in project.get('production_assets',[]) if a['key']==key),None)
                if not spec:continue
                subject=next(i for i,a in enumerate(project['production_assets'],1) if a['key']==key)
                image_id=node.get('production_refs',{}).get(key)
                slot=next((i for i,ref in enumerate(refs,1) if ref and ref.get('id')==image_id),None)
                definitions.append('<Subject '+str(subject)+'> is '+spec['name']+(' whose identity and appearance are taken from <Picture '+str(slot)+'>.' if slot else ', using the approved asset description.')+' '+spec['description'])
            if definitions:sections['subject_definitions']='\n'.join(definitions);prompt=join_sections(sections)
        updated=body.model_copy(update={'prompt':prompt});link=node.get('continuity',{}) if node and plan.get('duration_key') else {}
        if not link.get('enabled'):return updated,None
        images=list(body.images or ([body.image] if body.image else []))
        saved=self.saved_frame(user['id'],node)
        if saved and link['frame'] in ('last','random'):
            latest=self.source_job(user['id'],project['id'],link)
            if latest and latest['id']!=node.get('continuity_frame',{}).get('source_job_id'):
                saved=None
        if saved and not body.skip_continuity:
            return self.with_frame(updated,images,saved,plan,bool(locked))
        refs=node.get('images',[])
        if len(images)==9 and len(refs)>8 and refs[8] and refs[8].get('id')==node.get('continuity_frame',{}).get('asset_id'):
            images=images[:8]
        while images and not images[-1]:
            images.pop()
        standalone=updated.model_copy(update={'images':images,'image':None})
        if body.skip_continuity:
            return standalone,None
        if link['frame']=='upload':
            if len(images)>8:
                raise HTTPException(422,'接续参考占1个图片槽，普通参考图最多8张')
            asset=self.canvas.asset(user['id'],link['reference_asset_id'])
            return self.with_frame(updated,images,asset,plan,bool(locked))
        nodes=project['nodes']
        valid_source=any(n['id']==link.get('source_node_id') for n in nodes[:nodes.index(node)])
        parent=self.source_job(user['id'],project['id'],link) if valid_source else None
        if not parent or parent['status'] in ('failed','cancelled'):
            source=next((n for n in nodes if n['id']==link.get('source_node_id')),None)
            name=source.get('title') or '镜头 '+str(source.get('folderName','')) if source else '前一镜头'
            raise HTTPException(409,{'code':'continuity_source_missing','message':f'还差一步：请提交来源「{name}」，或关闭接续单独生成',
                                     'source_id':source['id'] if source else None})
        if len(images)>8:
            raise HTTPException(422,'接续参考占1个图片槽，普通参考图最多8张')
        if not supports_continuity(plan):
            raise HTTPException(422,'请选择支持图9接续的工作流，例如 U00 或 U24')
        metadata={'source_job_id':parent['id'],'project_id':project['id'],'node_id':node['id'],'frame':link['frame'],'seed':link.get('seed',0),'timestamp':link.get('timestamp',0),'selection':link}
        return updated.model_copy(update={'images':images,'image':None}),metadata

    def frame(self,user_id,source_job_id,mode='last',seed=0,timestamp=0):
        if mode not in ('last','random','at'):raise HTTPException(422,'请选择有效提帧方式')
        from studio_accounts import media_path
        import imageio_ffmpeg
        rows=self.accounts.rows("SELECT * FROM jobs WHERE id=? AND user_id=? AND status='done' AND seconds>0",(source_job_id,user_id))
        if not rows:raise HTTPException(409,'来源视频尚未完成')
        key='frame:'+source_job_id+':'+mode+':'+(str(round(timestamp,3)) if mode=='at' else str(seed))
        cached=self.accounts.rows('SELECT * FROM canvas_assets WHERE user_id=? AND source_key=?',(user_id,key))
        if cached:return cached[0]
        def find(value):
            if isinstance(value,list):
                for item in value:
                    match=find(item)
                    if match:return match
            if isinstance(value,dict):
                if value.get('type')=='video' and str(value.get('url','')).startswith('/studio-api/accounts/media/'):return value['url'].rsplit('/',1)[-1]
                for item in value.values():
                    if isinstance(item,(dict,list)):
                        match=find(item)
                        if match:return match
        media_id=find(json.loads(rows[0]['result'] or '{}'))
        media=self.accounts.rows("SELECT * FROM media WHERE id=? AND user_id=? AND kind='output'",(media_id,user_id))
        if not media:raise HTTPException(404,'来源视频不存在或不属于当前账号')
        folder=self.canvas.folder(user_id)/'frame-cache';folder.mkdir(exist_ok=True,mode=0o700)
        with tempfile.TemporaryDirectory(dir=folder) as temporary:
            source=Path(temporary)/'source.mp4';size=0
            with self.runtime.open_media(media[0]) as response,source.open('wb') as output:
                while block:=response.read(1024*1024):
                    size+=len(block)
                    if size>256*1024*1024:raise HTTPException(413,'单段提帧视频最多256MiB')
                    output.write(block)
            count,duration=imageio_ffmpeg.count_frames_and_secs(str(source))
            if not 0<count<=5000 or not 0<duration<=60:raise HTTPException(422,'提帧只支持60秒以内的有效短片')
            if mode=='at' and timestamp>=duration:raise HTTPException(422,'所选时间超出视频，请重新选择')
            index=(min(count-1,int(round(timestamp*count/duration))) if mode=='at' else count-1 if mode=='last' else random.Random(source_job_id+':'+str(seed)).randrange(count))
            target=Path(temporary)/'frame.png'
            try:subprocess.run([imageio_ffmpeg.get_ffmpeg_exe(),'-v','error','-i',str(source),'-vf',f'select=eq(n\\,{index})','-fps_mode','vfr','-frames:v','1',str(target)],check=True,timeout=120,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE)
            except (subprocess.SubprocessError,OSError):raise HTTPException(502,'视频提帧失败，请重新生成或更换参考帧') from None
            saved=self.canvas.upload(user_id,('尾帧' if mode=='last' else '选定帧' if mode=='at' else '随机帧')+f'_{index}.png',target.read_bytes())
            asset=self.canvas.asset(user_id,saved['asset_id'])
            with self.accounts.transaction() as db:db.execute('UPDATE canvas_assets SET source_key=? WHERE id=?',(key,asset['id']))
            return self.canvas.asset(user_id,asset['id'])

    def prepare_reference(self,user_id,project_id,node_id,expected_revision=None,selection=None):
        project=self.canvas.project(user_id,project_id)
        index=next((i for i,n in enumerate(project['nodes']) if n['id']==node_id),None)
        if index is None:
            raise HTTPException(404,'镜头不存在')
        if selection:
            self.update_continuity(user_id,project,index,selection)
        node=project['nodes'][index]
        if not node.get('continuity',{}).get('enabled'):raise HTTPException(422,'请先开启镜头参考')
        if node.get('reference_lock'):
            raise HTTPException(422,'请先解锁参考图，再提取或更换参考帧')
        link=node['continuity'];parent=None
        if link['frame']=='upload':asset=self.canvas.asset(user_id,link['reference_asset_id'])
        else:
            parent=self.source_job(user_id,project_id,link,completed=True)
            if not parent:raise HTTPException(409,'来源镜头尚未完成，请稍后再选择')
            asset=self.frame(user_id,parent['id'],link['frame'],link.get('seed',0),link.get('timestamp',0))
        def record(p):
            target_index=next((i for i,n in enumerate(p['nodes']) if n['id']==node_id),None)
            if target_index is None:
                raise HTTPException(404,'镜头不存在')
            if selection:
                self.update_continuity(user_id,p,target_index,selection)
            target=p['nodes'][target_index]
            if target.get('reference_lock'):
                raise HTTPException(422,'请先解锁参考图，再提取或更换参考帧')
            if target.get('continuity')!=link:raise HTTPException(409,'参考设置已变化，请重新选帧')
            refs=(target.get('images',[])+[None]*9)[:9]
            if refs[8] and refs[8].get('id')!=target.get('continuity_frame',{}).get('asset_id'):raise HTTPException(422,'第9图片槽已占用，请先腾出')
            url=self.canvas.public_asset(asset)['url'];refs[8]={'id':asset['id'],'path':url,'name':asset['name']};target['images']=refs
            target['continuity_frame']={'asset_id':asset['id'],'url':url,'source_job_id':parent['id'] if parent else None,'frame':link['frame'],'timestamp':link.get('timestamp',0)}
            if target.get('api',{}).get('workflowId','').startswith('API-U03'):target['api']['workflowId']=REFERENCE_WORKFLOW
        return self.app.state.story.mutate(user_id,project_id,record,expected_revision)

    def ready(self,job):
        payload=json.loads(job['payload']);dep=payload.get('_lichtv_dependency')
        if not dep:return True
        source=self.accounts.rows('SELECT * FROM jobs WHERE id=? AND user_id=?',(dep['source_job_id'],job['user_id']))
        if not source or source[0]['status'] in ('failed','cancelled'):
            self.accounts.finish(job['id'],False,error='来源镜头失败或取消，接续任务已退回积分');return False
        if source[0]['status']!='done':return False
        try:
            asset=self.frame(job['user_id'],source[0]['id'],dep['frame'],dep['seed'],dep.get('timestamp',0))
            reference=self.runtime.reference_value(job['user_id'],'asset_'+asset['id']+'.png')
            config=payload['workflow_template']['_api_config'];slot=None
            for key,on in config['enabledParams'].items():
                if on and config.get('apiNames',{}).get(key,key.rsplit(':',1)[1])=='ref_image_8':slot=key;break
            if not slot:raise HTTPException(422,'此工作流未开放第9参考图槽，不能接续')
            node,field=slot.rsplit(':',1);payload['workflow_template'][node]['inputs'][field]=reference
            config.setdefault('formValues',{})[slot]=reference;payload['input_values']['ref_image_8']=reference
            for key,on in config['enabledParams'].items():
                node,field=key.rsplit(':',1)
                alias=config.get('apiNames',{}).get(key,field)
                if on and (alias=='prompt' or field in ('prompt','text','positive')):
                    prompt=continuity_prompt(payload['input_values'][alias])
                    payload['input_values'][alias]=prompt
                    payload['workflow_template'][node]['inputs'][field]=prompt
                    config['formValues'][key]=prompt
                    break
            payload.pop('_lichtv_dependency')
            def record(project):
                target=next((n for n in project['nodes'] if n['id']==dep['node_id']),None)
                if not target or ('selection' in dep and target.get('continuity')!=dep['selection']):
                    return
                url=self.canvas.public_asset(asset)['url']
                images=(target.get('images',[])+[None]*9)[:9]
                images[8]={'id':asset['id'],'path':url,'name':'接续参考帧'}
                target['images']=images
                target['continuity_frame']={'asset_id':asset['id'],'url':url,'source_job_id':source[0]['id'],'frame':dep['frame'],'timestamp':dep.get('timestamp',0)}
            self.app.state.story.mutate(job['user_id'],dep['project_id'],record)
            with self.accounts.transaction() as db:db.execute("UPDATE jobs SET payload=? WHERE id=? AND status='queued'",(json.dumps(payload,ensure_ascii=False),job['id']))
            job['payload']=json.dumps(payload);return True
        except Exception as error:
            self.accounts.finish(job['id'],False,error=(error.detail if isinstance(error,HTTPException) else '接续提帧失败')+'；积分已退回');return False


def install(app,accounts,runtime,user):
    director=Director(app,runtime);app.state.director=runtime.director=director
    @app.post('/production/projects/{project_id}/style/recommend')
    def recommend_style(project_id: str, request: Request):
        from studio_story import ModelChoice
        owner=user(request)['id']
        project=runtime.canvas.project(owner,project_id)
        script=runtime.canvas.script(owner,project.get('script_id'))
        result=app.state.story.ask(ModelChoice(),'按剧本文本从候选列表选择一种视觉风格，返回 style_id 和简短 reason。',
              json.dumps({'script':script['text'][:6000], 'choices':[{'id':s['id'],'name':s['name']} for s in STYLES]},ensure_ascii=False),
              stage='style')
        style=next((item for item in STYLES if item['id']==result.get('style_id')),None)
        if not style:
            raise HTTPException(502,'模型没有返回可用风格')
        return {'style':style,'reason':str(result.get('reason') or '')[:300]}

    def resolve_style(owner,body):
        if body.style_id=='custom' and body.custom_prompt.strip():
            return {'id':'custom','name':'自定义','prompt':body.custom_prompt.strip()}
        return app.state.creative_library.style(owner,body.style_id)

    @app.post('/production/projects/{project_id}/style/preview')
    def preview_style(project_id: str, body: StyleInput, request: Request):
        import secrets
        from studio_accounts import Generation
        from studio_asset_pipeline import workflow_details
        account=user(request)
        runtime.canvas.project(account['id'],project_id)
        style=resolve_style(account['id'],body)
        workflows=[w for w in workflow_details(runtime) if not w['credits_per_second'] and not w['reference_required'] and w['supports_prompt'] and not w['postprocess']]
        workflow=next((w for w in workflows if w['id'].startswith('API-B18')),next(iter(workflows),None))
        if not workflow:
            raise HTTPException(422,'暂时没有可用的文生图工作流')
        accounts.limit('style-preview:'+account['id'],6,60)
        generation=Generation(workflow_id=workflow['id'],
                              prompt='A room with an old wooden table, a ceramic cup and window light. One still image. '+style['prompt'],
                              idempotency_key='style-preview-'+secrets.token_hex(16))
        payload,seconds=runtime.prepare(generation,account)
        job=accounts.create_job(account,generation.model_dump(),payload,seconds)
        runtime.wake.set()
        return job

    @app.put('/production/projects/{project_id}/style')
    def save_style(project_id:str,body:StyleInput,request:Request):
        account=user(request)
        style=resolve_style(account['id'],body)
        def edit(project):project['visual_style']=style
        project=app.state.story.mutate(account['id'],project_id,edit)
        if body.style_id!='custom':app.state.creative_library.recent_style(account['id'],body.style_id)
        return {'project':project}
    @app.put('/production/projects/{project_id}/shots/{node_id}/continuity')
    def continuity(project_id:str,node_id:str,body:ContinuityInput,request:Request):
        revision = request.headers.get('X-LichTV-Canvas-Revision')
        result = director.save_continuity(user(request)['id'],project_id,node_id,body,revision)
        return {'project':result[0], 'revision':result[1]} if revision is not None else {'project':result}
    @app.post('/production/projects/{project_id}/shots/{node_id}/prepare-reference')
    def prepare_reference(project_id:str,node_id:str,request:Request):
        account=user(request);project=runtime.canvas.project(account['id'],project_id)
        node=next((n for n in project['nodes'] if n['id']==node_id),None)
        if not node or not node.get('continuity',{}).get('enabled'):raise HTTPException(422,'请先开启此镜头的接续开关')
        revision = request.headers.get('X-LichTV-Canvas-Revision')
        result = director.prepare_reference(account['id'],project_id,node_id,revision)
        return {'project':result[0], 'revision':result[1]} if revision is not None else {'project':result}
    @app.post('/production/projects/{project_id}/shots/{node_id}/select-reference')
    def select_reference(project_id:str,node_id:str,body:ContinuityInput,request:Request):
        revision=request.headers.get('X-LichTV-Canvas-Revision')
        result=director.prepare_reference(user(request)['id'],project_id,node_id,revision,selection=body)
        return {'project':result[0],'revision':result[1]} if revision is not None else {'project':result}

    @app.get('/production/projects/{project_id}/continuity-status')
    def continuity_status(project_id:str,request:Request):
        account=user(request)
        project=runtime.canvas.project(account['id'],project_id)
        return {'items':director.project_video_status(account['id'],project)}

    @app.get('/production/projects/{project_id}/shots/{node_id}/reference-sources')
    def reference_sources(project_id:str,node_id:str,request:Request):
        account=user(request);project=runtime.canvas.project(account['id'],project_id)
        index=next((i for i,n in enumerate(project['nodes']) if n['id']==node_id),None)
        if index is None:raise HTTPException(404,'镜头不存在')
        allowed={n['id'] for n in project['nodes'][:index]}
        return {'items':[v for v in app.state.story.videos(account['id'],project_id)['items'] if v['scene_id'] in allowed]}
    @app.post('/production/jobs/{job_id}/frame')
    def frame(job_id:str,body:ContinuityInput,request:Request):
        asset=director.frame(user(request)['id'],job_id,body.frame,body.seed,body.timestamp);return {'asset':director.canvas.public_asset(asset)}
    return director
