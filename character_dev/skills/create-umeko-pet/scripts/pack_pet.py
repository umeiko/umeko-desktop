"""Validate and package Umeko Desktop pet packs (v1 frame animations & v2 Live2D/2.5D rigs).

Usage:
  # 1) Build a 2.0 Live2D/2.5D pack directly from canonical same-canvas transparent layer PNGs:
  python pack_pet.py build-live <layers_dir> <out_dir> --id my-pet --name "我的伴侣" [--persona "..."] [--zip out.zip]

  # 2) Validate & zip an existing v1 or v2 pet folder (containing pet.json):
  python pack_pet.py pack <pet_dir> <out.zip>
"""
from __future__ import annotations

import argparse
import json
import re
import sys
import zipfile
from pathlib import Path

from PIL import Image, ImageChops, ImageFilter

STATES = ('idle', 'thinking', 'working', 'waiting', 'done', 'error')
BUILTIN_IDS = {'yanami', 'komari', 'tiara', 'whale-girl', 'doubao'}
LIVE_KEYS = ('rig', 'atlas', 'hit', 'faces')

# Default rigging metadata per standard layer ID: (group, z, depth, mode, anchorY, mesh)
STANDARD_LAYERS = {
    'hair_back':    ('hair_back',   10, -0.68, 1, 0.12, [16, 16]),
    'leg_l':        ('leg_l',       20, -0.05, 5, 0.08, [8, 12]),
    'leg_r':        ('leg_r',       21, -0.05, 5, 0.08, [8, 12]),
    'arm_l':        ('arm_l',       25,  0.00, 5, 0.10, [8, 10]),
    'arm_r':        ('arm_r',       26,  0.00, 5, 0.10, [8, 10]),
    'sleeve_l':     ('sleeve_l',    28,  0.02, 5, 0.12, [8, 8]),
    'sleeve_r':     ('sleeve_r',    29,  0.02, 5, 0.12, [8, 8]),
    'skirt':        ('skirt',       32,  0.04, 5, 0.10, [14, 10]),
    'torso_blouse': ('torso',       36,  0.08, 5, 0.50, [10, 10]),
    'ribbon_bow':   ('ribbon',      40,  0.14, 5, 0.12, [8, 10]),
    'neck':         ('neck',        42,  0.05, 0, 0.50, [4, 4]),
    'ear_l':        ('ear_l',       45, -0.52, 0, 0.50, [4, 4]),
    'ear_r':        ('ear_r',       46, -0.52, 0, 0.50, [4, 4]),
    'face_base':    ('face',        50,  0.00, 2, 0.50, [16, 16]),
    'blush_rosy':   ('blush_rosy',  52,  0.48, 0, 0.50, [4, 4]),
    'blush_marks':  ('blush_marks', 53,  0.48, 0, 0.50, [4, 4]),
    'sclera_l':     ('eye_l',       55,  0.54, 3, 0.50, [12, 12]),
    'sclera_r':     ('eye_r',       56,  0.54, 3, 0.50, [12, 12]),
    'iris_l':       ('iris_l',      57,  0.58, 0, 0.50, [12, 12]),
    'iris_r':       ('iris_r',      58,  0.58, 0, 0.50, [12, 12]),
    'highlight_l':  ('hi_l',        59,  0.62, 0, 0.50, [8, 8]),
    'highlight_r':  ('hi_r',        60,  0.62, 0, 0.50, [8, 8]),
    'eye_star_l':   ('star_l',      61,  0.62, 0, 0.50, [6, 6]),
    'eye_star_r':   ('star_r',      62,  0.62, 0, 0.50, [6, 6]),
    'eye_tear_l':   ('tear_l',      63,  0.60, 0, 0.50, [6, 6]),
    'eye_tear_r':   ('tear_r',      64,  0.60, 0, 0.50, [6, 6]),
    'lash_lower_l': ('eye_l',       65,  0.56, 3, 0.50, [10, 8]),
    'lash_lower_r': ('eye_r',       66,  0.56, 3, 0.50, [10, 8]),
    'lash_upper_l': ('eye_l',       67,  0.57, 3, 0.50, [12, 10]),
    'lash_upper_r': ('eye_r',       68,  0.57, 3, 0.50, [12, 10]),
    'eye_shut_l':   ('eye_shut_l',  69,  0.57, 0, 0.50, [8, 6]),
    'eye_shut_r':   ('eye_shut_r',  70,  0.57, 0, 0.50, [8, 6]),
    'eye_happy_l':  ('eye_happy_l', 71,  0.57, 0, 0.50, [8, 6]),
    'eye_happy_r':  ('eye_happy_r', 72,  0.57, 0, 0.50, [8, 6]),
    'mouth_closed': ('mouth',       74,  0.56, 4, 0.50, [8, 6]),
    'mouth_open':   ('mouth',       75,  0.56, 0, 0.50, [8, 6]),
    'mouth_wide':   ('mouth',       76,  0.56, 0, 0.50, [8, 6]),
    'mouth_oh':     ('mouth',       77,  0.56, 0, 0.50, [8, 6]),
    'mouth_cat':    ('mouth',       78,  0.56, 0, 0.50, [8, 6]),
    'mouth_tongue': ('mouth',       79,  0.56, 0, 0.50, [8, 6]),
    'mouth_pout':   ('mouth',       80,  0.56, 0, 0.50, [8, 6]),
    'brow_l':       ('brow_l',      82,  0.60, 4, 0.50, [8, 4]),
    'brow_r':       ('brow_r',      83,  0.60, 4, 0.50, [8, 4]),
    'bangs_shadow': ('bangs',       85,  0.65, 1, 0.08, [12, 10]),
    'hair_side_l':  ('hair_side_l', 88,  0.42, 1, 0.08, [12, 16]),
    'hair_side_r':  ('hair_side_r', 89,  0.42, 1, 0.08, [12, 16]),
    'hair_bangs':   ('bangs',       92,  0.76, 1, 0.08, [14, 14]),
    'hair_ahoge':   ('ahoge',       95,  0.22, 1, 0.96, [10, 10]),
    'fx_sparkle':   ('fx',          98,  0.45, 0, 0.50, [4, 4]),
    'fx_music':     ('fx',          98,  0.45, 0, 0.50, [4, 4]),
    'fx_heart':     ('fx',          98,  0.45, 0, 0.50, [4, 4]),
    'fx_sweat':     ('fx',          98,  0.45, 0, 0.50, [4, 4]),
    'fx_question':  ('fx',          98,  0.45, 0, 0.50, [4, 4]),
    'fx_anger':     ('fx',          98,  0.45, 0, 0.50, [4, 4]),
}

_PREVIEW_SKIP = {
    'fx_sparkle', 'fx_music', 'fx_heart', 'fx_sweat', 'fx_question', 'fx_anger',
    'eye_shut_l', 'eye_shut_r', 'eye_happy_l', 'eye_happy_r',
    'eye_star_l', 'eye_star_r', 'eye_tear_l', 'eye_tear_r',
    'mouth_open', 'mouth_wide', 'mouth_oh', 'mouth_cat', 'mouth_tongue', 'mouth_pout',
    'blush_rosy',
}


def _relative(name: str) -> str:
    if not isinstance(name, str) or not name or '\\' in name or ':' in name or name.startswith('/'):
        raise ValueError('Must use relative path inside pack: ' + str(name))
    parts = name.rstrip('/').split('/')
    if any(p in ('', '.', '..') for p in parts):
        raise ValueError('Unsafe path segment: ' + name)
    return '/'.join(parts)


def _auto_pivot(lid: str, box: tuple[int, int, int, int]) -> list[int]:
    x0, y0, x1, y1 = box
    cx, cy = (x0 + x1) // 2, (y0 + y1) // 2
    if lid in ('hair_ahoge',):
        return [cx, y1 - 8]
    if lid in ('skirt', 'ribbon_bow', 'leg_l', 'leg_r'):
        return [cx, y0 + int((y1 - y0) * 0.12)]
    if lid in ('arm_l', 'sleeve_l'):
        return [x1 - int((x1 - x0) * 0.18), y0 + int((y1 - y0) * 0.18)]
    if lid in ('arm_r', 'sleeve_r'):
        return [x0 + int((x1 - x0) * 0.18), y0 + int((y1 - y0) * 0.18)]
    if lid in ('hair_back', 'hair_side_l', 'hair_side_r', 'hair_bangs', 'bangs_shadow'):
        return [cx, y0 + int((y1 - y0) * 0.16)]
    return [cx, cy]


def _pack_shelf(crops: list[tuple[str, Image.Image, tuple[int, int, int, int]]], pad: int = 6):
    ordered = sorted(crops, key=lambda it: it[1].height, reverse=True)
    for atlas_size in (2048, 4096):
        atlas = Image.new('RGBA', (atlas_size, atlas_size), (0, 0, 0, 0))
        placements = {}
        x, y, row_h = pad, pad, 0
        ok = True
        for lid, crop, orig_box in ordered:
            cw, ch = crop.size
            if x + cw + pad > atlas_size:
                x = pad
                y += row_h + pad
                row_h = 0
            if y + ch + pad > atlas_size:
                ok = False
                break
            atlas.paste(crop, (x, y))
            placements[lid] = {
                'atlasRect': [x, y, cw, ch],
                'uv': [x / atlas_size, y / atlas_size, cw / atlas_size, ch / atlas_size],
                'rect': [orig_box[0], orig_box[1], orig_box[2] - orig_box[0], orig_box[3] - orig_box[1]],
            }
            x += cw + pad
            row_h = max(row_h, ch)
        if ok:
            return atlas, atlas_size, placements
    raise RuntimeError('Layers do not fit inside a 4096x4096 atlas')


def build_live_pack(layers_dir: Path, out_dir: Path, pet_id: str, name: str, persona: str = '', zip_out: Path | None = None) -> None:
    if not re.fullmatch(r'[a-z][a-z0-9-]{0,47}', pet_id) or pet_id in BUILTIN_IDS:
        raise ValueError('Invalid or reserved built-in pet id: ' + pet_id)

    loaded: dict[str, Image.Image] = {}
    boxes: dict[str, tuple[int, int, int, int]] = {}
    canvas_size: tuple[int, int] | None = None

    for lid in STANDARD_LAYERS:
        p = layers_dir / f'{lid}.png'
        if not p.is_file():
            continue
        im = Image.open(p).convert('RGBA')
        if canvas_size is None:
            canvas_size = im.size
        elif im.size != canvas_size:
            im = im.resize(canvas_size, Image.Resampling.LANCZOS)
        bb = im.getbbox()
        if not bb:
            continue
        w, h = canvas_size
        loaded[lid] = im
        boxes[lid] = (max(0, bb[0] - 2), max(0, bb[1] - 2), min(w, bb[2] + 2), min(h, bb[3] + 2))

    if not loaded or canvas_size is None:
        raise ValueError('No valid standard layer PNGs found in ' + str(layers_dir))

    # Unify eye-socket rects so sclera + upper/lower lashes move identically during blinks!
    for group in (('sclera_l', 'lash_upper_l', 'lash_lower_l'), ('sclera_r', 'lash_upper_r', 'lash_lower_r')):
        present = [k for k in group if k in boxes]
        if len(present) > 1:
            ux0 = min(boxes[k][0] for k in present)
            uy0 = min(boxes[k][1] for k in present)
            ux1 = max(boxes[k][2] for k in present)
            uy1 = max(boxes[k][3] for k in present)
            for k in present:
                boxes[k] = (ux0, uy0, ux1, uy1)

    crops = [(lid, loaded[lid].crop(boxes[lid]), boxes[lid]) for lid in loaded]
    atlas, atlas_size, placements = _pack_shelf(crops)

    live_dir = out_dir / 'live'
    live_dir.mkdir(parents=True, exist_ok=True)
    atlas.save(live_dir / 'atlas.png', optimize=True)

    # Compute rest-pose silhouette for hit.png + Gate 0 previews (light & dark bg!)
    cw, ch = canvas_size
    comp = Image.new('RGBA', (cw, ch), (0, 0, 0, 0))
    for lid in STANDARD_LAYERS:
        if lid not in loaded or lid in _PREVIEW_SKIP:
            continue
        im = loaded[lid]
        if lid in ('iris_l', 'highlight_l') and 'sclera_l' in loaded:
            im = im.copy()
            im.putalpha(ImageChops.multiply(im.getchannel('A'), loaded['sclera_l'].getchannel('A')))
        elif lid in ('iris_r', 'highlight_r') and 'sclera_r' in loaded:
            im = im.copy()
            im.putalpha(ImageChops.multiply(im.getchannel('A'), loaded['sclera_r'].getchannel('A')))
        comp.alpha_composite(im)

    comp_bb = comp.getbbox() or (0, 0, cw, ch)
    content_top = round(comp_bb[1] / max(1, ch), 4)

    # Save dilated 320x320 hit.png
    dil = comp.getchannel('A').resize((320, 320), Image.Resampling.LANCZOS)
    for _ in range(3):
        dil = dil.filter(ImageFilter.MaxFilter(5))
    hit = Image.new('RGBA', (320, 320), (0, 0, 0, 0))
    hit.paste(Image.new('RGBA', (320, 320), (0, 0, 0, 255)), (0, 0), dil.point(lambda v: 255 if v > 8 else 0))
    hit.save(live_dir / 'hit.png', optimize=True)

    # Save Gate 0 light & dark verification previews next to out_dir (not packed into ZIP!)
    for tag, bg in (('preview_light.png', (244, 246, 250, 255)), ('preview_dark.png', (24, 27, 34, 255))):
        canvas = Image.new('RGBA', (cw, ch), bg)
        canvas.alpha_composite(comp)
        canvas.save(out_dir / tag)

    layers_meta = []
    for lid, (group, z, depth, mode, anchor_y, mesh) in STANDARD_LAYERS.items():
        if lid not in placements:
            continue
        layers_meta.append({
            'id': lid,
            'group': group,
            'z': z,
            'pivot': _auto_pivot(lid, boxes[lid]),
            'depth': depth,
            'mode': mode,
            'anchorY': anchor_y,
            'mesh': mesh,
            **placements[lid],
        })

    # Infer anatomical pivots automatically from layers
    pivots = {}
    if 'neck' in boxes:
        nx0, ny0, nx1, ny1 = boxes['neck']
        pivots['head'] = [(nx0 + nx1) // 2, ny0 + int((ny1 - ny0) * 0.35)]
    elif 'face_base' in boxes:
        fx0, fy0, fx1, fy1 = boxes['face_base']
        pivots['head'] = [(fx0 + fx1) // 2, fy1]
    pivots['ground'] = [(comp_bb[0] + comp_bb[2]) // 2, comp_bb[3] - 12]
    pivots['held'] = [(comp_bb[0] + comp_bb[2]) // 2, int(comp_bb[1] + (comp_bb[3] - comp_bb[1]) * 0.56)]
    if 'mouth_closed' in boxes:
        mx0, my0, mx1, my1 = boxes['mouth_closed']
        pivots['mouth'] = [(mx0 + mx1) // 2, (my0 + my1) // 2]

    rig = {
        'format': 'umeko-live25d',
        'version': 1,
        'canvas': [cw, ch],
        'atlas': [atlas_size, atlas_size],
        'contentTop': content_top,
        'useAtlasOpenMouth': 'mouth_open' in placements,
        'pivots': pivots,
        'layers': layers_meta,
    }
    (live_dir / 'rig.json').write_text(json.dumps(rig, ensure_ascii=False, indent=1) + '\n', encoding='utf-8')

    pet = {
        'format': 'umeko-pet',
        'version': 2,
        'id': pet_id,
        'name': name,
        'live': {
            'rig': 'live/rig.json',
            'atlas': 'live/atlas.png',
            'hit': 'live/hit.png',
        },
        'dialogue': {
            'tap': ['嗯？是在叫我吗？'],
            'hover': ['我在这里看着呢。'],
            'drag': ['换个位置继续陪你。'],
        },
    }
    if persona.strip():
        pet['persona'] = persona.strip()[:1000]
    (out_dir / 'pet.json').write_text(json.dumps(pet, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
    print(f'Built 2.0 Live2D pack in {out_dir} ({len(layers_meta)} layers, atlas={atlas_size}px)')
    print(f'Gate 0 visual checks: {out_dir / "preview_light.png"} and {out_dir / "preview_dark.png"}')

    if zip_out is not None:
        pack_existing(out_dir, zip_out)


def pack_existing(pet_dir: Path, zip_out: Path) -> None:
    manifest_path = pet_dir / 'pet.json'
    if not manifest_path.is_file():
        raise FileNotFoundError('Missing pet.json in ' + str(pet_dir))
    data = json.loads(manifest_path.read_text(encoding='utf-8-sig'))
    if data.get('format') != 'umeko-pet' or data.get('version') not in (1, 2):
        raise ValueError('pet.json must have format="umeko-pet" and version 1 or 2')
    if not isinstance(data.get('id'), str) or data['id'] in BUILTIN_IDS:
        raise ValueError('pet.json id is missing or collides with a built-in appearance')

    files = ['pet.json']
    states = data.get('states') or {}
    for rel in states.values():
        files.append(_relative(rel))
    if isinstance(data.get('rareIdle'), dict) and data['rareIdle'].get('image'):
        files.append(_relative(data['rareIdle']['image']))
    if isinstance(data.get('live'), dict):
        for k in LIVE_KEYS:
            if data['live'].get(k):
                files.append(_relative(data['live'][k]))

    unique_files = list(dict.fromkeys(files))
    zip_out.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(zip_out, 'w', zipfile.ZIP_DEFLATED) as zf:
        for rel in unique_files:
            src = pet_dir / rel
            if not src.is_file():
                raise FileNotFoundError(f'Declared file missing: {src}')
            zf.write(src, rel)
    print(f'Packed {len(unique_files)} declared data files -> {zip_out} ({zip_out.stat().st_size // 1024} KB)')


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description='Build and package Umeko Desktop 1.0 / 2.0 pet ZIPs')
    sub = parser.add_subparsers(dest='cmd', required=True)

    p_live = sub.add_parser('build-live', help='Build a 2.0 Live2D/2.5D pack from canonical layered PNGs')
    p_live.add_argument('layers_dir', type=Path)
    p_live.add_argument('out_dir', type=Path)
    p_live.add_argument('--id', required=True)
    p_live.add_argument('--name', required=True)
    p_live.add_argument('--persona', default='')
    p_live.add_argument('--zip', type=Path, default=None)

    p_pack = sub.add_parser('pack', help='Validate and zip an existing v1 or v2 pet folder')
    p_pack.add_argument('pet_dir', type=Path)
    p_pack.add_argument('out_zip', type=Path)

    args = parser.parse_args(argv)
    if args.cmd == 'build-live':
        build_live_pack(args.layers_dir, args.out_dir, args.id, args.name, args.persona, args.zip)
    else:
        pack_existing(args.pet_dir, args.out_zip)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
