"""Build a private server-owned catalog from validated benchmark plans.

Input contains installed plugin templates (possibly sealed payloads). Output
belongs outside the web root and must never be served as a static file.
"""
import argparse
import json
from pathlib import Path

POSTPROCESS={'API-M20-RelayVSR视频高速超分2x','API-Z10-专业视频补帧'}

CURATED_IMAGE_WORKFLOWS = {
    'API-T15-MJ风格文生图',
    'API-C16-短剧文生图专用-支持场景-角色',
    'API-B18-Qwenimage2.1',
    'API-A01-文生图-Qwen2512高清放大',
    'API-D18-klein9b真人剧制造机-多图编辑',
    'API-B20-Qwen-Image-2.1-Turbo高速编辑版',
    'API-T4-Krea2-int8-角色设定三视图',
}

VIDEO_DURATION = {
    'API-U24-文武双修': '27:value',
    'API-U06V9-9图3音': '3892:seconds',
    'API-U03-minimax_h3_light2v-文生视频加速版API-V2': '141:value',
    'API-U00-闹闹版_s': '259:seconds',
    'API-U30': '259:seconds',
}


def build(plans):
    result = []
    for item in plans:
        is_curated_image = item['category'] == '图像' and item['id'] in CURATED_IMAGE_WORKFLOWS
        if item['id'] not in VIDEO_DURATION and item['id'] not in POSTPROCESS and not is_curated_image:
            continue
        template = item['workflow_template']
        config = template['_api_config']
        inputs = dict(item['input_values'])
        required = item['id'] in VIDEO_DURATION and not item['id'].startswith('API-U03')
        for key, enabled in config['enabledParams'].items():
            if not enabled:
                continue
            node, field = key.rsplit(':', 1)
            alias = config.get('apiNames', {}).get(key, field)
            if alias=='ref_video_0' or field.startswith('ref_') or field in ('image', 'video', 'audio', 'image_path', 'video_path'):
                inputs[alias] = None
                template[node]['inputs'][field] = None
                config['formValues'][key] = None
                required |= not field.startswith('ref_')
            if field in ('prompt', 'text', 'positive') or alias == 'prompt':
                inputs[alias] = ''
                template[node]['inputs'][field] = ''
                config['formValues'][key] = ''
        # Single-image workflows may retain a LoadImage node that is not an API
        # input. Record these server-owned slots so no fixture leaks into jobs.
        image_slots = []
        for node_id, node in template.items():
            if not isinstance(node, dict):
                continue
            if node.get('class_type') == 'LoadImage':
                image_slots.append(f'{node_id}:image')
        required |= bool(image_slots)
        result.append({'id': item['id'], 'submit_workflow_id': item['submit_workflow_id'],
                       'category': item['category'], 'input_values': inputs,
                       'workflow_template': template, 'duration_key': VIDEO_DURATION.get(item['id']),
                       'reference_required': required, 'image_slots': image_slots, 'postprocess': item['id'] in POSTPROCESS})
    return result


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('plans', type=Path)
    parser.add_argument('output', type=Path)
    args = parser.parse_args()
    result = build(json.loads(args.plans.read_text()))
    args.output.write_text(json.dumps(result, ensure_ascii=False))
    args.output.chmod(0o600)
    print(f'Created private catalog: {len(result)} workflows')
