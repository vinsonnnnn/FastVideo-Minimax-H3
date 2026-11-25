"""Canonical canvas and image aspect ratio catalogue."""
import math

RATIOS = [
    ('16:9 (Widescreen)', 16, 9, '▭', '横屏叙事'),
    ('9:16 (Portrait Widescreen)', 9, 16, '▯', '竖屏短剧'),
    ('1:1 (Square)', 1, 1, '□', '方形素材'),
    ('4:3 (Standard)', 4, 3, '▭', '标准交付'),
    ('3:4 (Portrait Standard)', 3, 4, '▯', '竖版标准'),
    ('2:3 (Portrait Photo)', 2, 3, '▯', '竖版海报'),
    ('3:2 (Photo)', 3, 2, '▭', '摄影横幅'),
    ('21:9 (Ultrawide)', 21, 9, '▬', '宽银幕'),
]
RATIO_OPTIONS = [
    {'key': key, 'w': width, 'h': height, 'label': f'{icon} {width}:{height} · {use}'}
    for key, width, height, icon, use in RATIOS
]
VIDEO_RATIOS = {key: w / h for key, w, h, _, _ in RATIOS}
ORIGINAL_RATIOS = dict(list(VIDEO_RATIOS.items())[:3])
IMAGE_RATIOS = VIDEO_RATIOS | {f'{w}:{h}': w / h for _, w, h, _, _ in RATIOS}


def video_dimensions(aspect_ratio, megapixels):
    ratio = VIDEO_RATIOS[aspect_ratio]
    if megapixels == .4:
        standard = {'4:3 (Standard)': (640, 480), '3:4 (Portrait Standard)': (480, 640)}
        if aspect_ratio in standard:
            return standard[aspect_ratio]
    pixels = 1024 * 1024 * megapixels
    return tuple(round(math.sqrt(area) / 32) * 32 for area in (pixels * ratio, pixels / ratio))
