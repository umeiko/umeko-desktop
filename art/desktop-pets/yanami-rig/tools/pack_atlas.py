"""Pack all Gate 0 canonical Yanami layers into a single 2048x2048 texture atlas
and emit rig.json, hit.png, and faces.png into umeko-plugins/desktop-pet/assets/yanami/live/.
"""
from __future__ import annotations

import json
from pathlib import Path
from PIL import Image, ImageDraw, ImageFilter

ROOT = Path(r"D:\Codex\worktrees\yanami-spine\umeko-desktop")
RIG_SRC = ROOT / "art" / "desktop-pets" / "yanami-rig"
LAYERS_DIR = RIG_SRC / "layers"
OUT_DIR = ROOT / "umeko-plugins" / "desktop-pet" / "assets" / "yanami" / "live"

CANVAS = 1254
ATLAS_SIZE = 2048
PAD = 6

# Layer definitions: (id, group, z, pivot_xy, depth_parallax, deform_mode, anchor_y, mesh_res)
# deform_mode:
#   0 = rigid / simple transform
#   1 = hair pendulum/wave (anchor_y=0 top root; anchor_y=1 bottom root for ahoge)
#   2 = face 2.5D spherical contour
#   3 = eyelid / sclera continuous blink + smile arch
#   4 = brow continuous curve
#   5 = cloth/limb soft sway (skirt, ribbon, blouse, arms, legs)
LAYER_SPECS = [
    ("hair_back",    "hair_back",   10, (600, 440), -0.68, 1, 0.12, (16, 16)),
    ("leg_l",        "leg_l",       20, (538, 1020), -0.05, 5, 0.08, (8, 12)),
    ("leg_r",        "leg_r",       21, (662, 1020), -0.05, 5, 0.08, (8, 12)),
    ("arm_l",        "arm_l",       25, (486, 855),  0.00, 5, 0.10, (8, 10)),
    ("arm_r",        "arm_r",       26, (710, 855),  0.00, 5, 0.10, (8, 10)),
    ("sleeve_l",     "sleeve_l",    28, (515, 782),  0.02, 5, 0.12, (8, 8)),
    ("sleeve_r",     "sleeve_r",    29, (682, 782),  0.02, 5, 0.12, (8, 8)),
    ("skirt",        "skirt",       32, (600, 895),  0.04, 5, 0.10, (14, 10)),
    ("torso_blouse", "torso",       36, (598, 835),  0.08, 5, 0.50, (10, 10)),
    ("ribbon_bow",   "ribbon",      40, (592, 775),  0.14, 5, 0.12, (8, 10)),
    ("neck",         "neck",        42, (596, 745),  0.05, 0, 0.50, (4, 4)),
    ("ear_l",        "ear_l",       45, (405, 635), -0.52, 0, 0.50, (4, 4)),
    ("ear_r",        "ear_r",       46, (825, 635), -0.52, 0, 0.50, (4, 4)),
    ("face_base",    "face",        50, (594, 580),  0.00, 2, 0.50, (16, 16)),
    ("blush_rosy",   "blush_rosy",  52, (588, 672),  0.48, 0, 0.50, (4, 4)),
    ("blush_marks",  "blush_marks", 53, (588, 672),  0.48, 0, 0.50, (4, 4)),
    ("sclera_l",     "eye_l",       55, (470, 616),  0.54, 3, 0.50, (12, 12)),
    ("sclera_r",     "eye_r",       56, (694, 606),  0.54, 3, 0.50, (12, 12)),
    ("iris_l",       "iris_l",      57, (484, 616),  0.58, 0, 0.50, (12, 12)),
    ("iris_r",       "iris_r",      58, (690, 606),  0.58, 0, 0.50, (12, 12)),
    ("highlight_l",  "hi_l",        59, (484, 616),  0.62, 0, 0.50, (8, 8)),
    ("highlight_r",  "hi_r",        60, (690, 606),  0.62, 0, 0.50, (8, 8)),
    ("eye_star_l",   "star_l",      61, (484, 616),  0.62, 0, 0.50, (6, 6)),
    ("eye_star_r",   "star_r",      62, (690, 606),  0.62, 0, 0.50, (6, 6)),
    ("eye_tear_l",   "tear_l",      63, (484, 646),  0.60, 0, 0.50, (6, 6)),
    ("eye_tear_r",   "tear_r",      64, (690, 636),  0.60, 0, 0.50, (6, 6)),
    ("lash_lower_l", "eye_l",       65, (470, 616),  0.56, 3, 0.50, (10, 8)),
    ("lash_lower_r", "eye_r",       66, (694, 606),  0.56, 3, 0.50, (10, 8)),
    ("lash_upper_l", "eye_l",       67, (470, 616),  0.57, 3, 0.50, (12, 10)),
    ("lash_upper_r", "eye_r",       68, (694, 606),  0.57, 3, 0.50, (12, 10)),
    ("eye_shut_l",   "eye_shut_l",  69, (468, 628),  0.57, 0, 0.50, (8, 6)),
    ("eye_shut_r",   "eye_shut_r",  70, (698, 618),  0.57, 0, 0.50, (8, 6)),
    ("eye_happy_l",  "eye_happy_l", 71, (468, 612),  0.57, 0, 0.50, (8, 6)),
    ("eye_happy_r",  "eye_happy_r", 72, (698, 602),  0.57, 0, 0.50, (8, 6)),
    ("mouth_closed", "mouth",       74, (588, 695),  0.56, 4, 0.50, (8, 6)),
    ("mouth_open",   "mouth",       75, (588, 696),  0.56, 0, 0.50, (8, 6)),
    ("mouth_wide",   "mouth",       76, (588, 697),  0.56, 0, 0.50, (8, 6)),
    ("mouth_oh",     "mouth",       77, (588, 697),  0.56, 0, 0.50, (8, 6)),
    ("mouth_cat",    "mouth",       78, (588, 694),  0.56, 0, 0.50, (8, 6)),
    ("mouth_tongue", "mouth",       79, (588, 697),  0.56, 0, 0.50, (8, 6)),
    ("mouth_pout",   "mouth",       80, (588, 695),  0.56, 0, 0.50, (8, 6)),
    ("brow_l",       "brow_l",      82, (440, 486),  0.60, 4, 0.50, (8, 4)),
    ("brow_r",       "brow_r",      83, (644, 464),  0.60, 4, 0.50, (8, 4)),
    ("bangs_shadow", "bangs",       85, (590, 390),  0.65, 1, 0.08, (12, 10)),
    ("hair_side_l",  "hair_side_l", 88, (430, 320),  0.42, 1, 0.08, (12, 16)),
    ("hair_side_r",  "hair_side_r", 89, (760, 320),  0.42, 1, 0.08, (12, 16)),
    ("hair_bangs",   "bangs",       92, (585, 290),  0.76, 1, 0.08, (14, 14)),
    ("hair_ahoge",   "ahoge",       95, (532, 198),  0.22, 1, 0.96, (10, 10)),
    ("fx_sparkle",   "fx",          98, (845, 455),  0.45, 0, 0.50, (4, 4)),
    ("fx_music",     "fx",          98, (850, 445),  0.45, 0, 0.50, (4, 4)),
    ("fx_heart",     "fx",          98, (850, 440),  0.45, 0, 0.50, (4, 4)),
    ("fx_sweat",     "fx",          98, (790, 520),  0.45, 0, 0.50, (4, 4)),
    ("fx_question",  "fx",          98, (855, 435),  0.45, 0, 0.50, (4, 4)),
    ("fx_anger",     "fx",          98, (835, 445),  0.45, 0, 0.50, (4, 4)),
]


def pack_rects(items: list[tuple[str, Image.Image, tuple[int, int, int, int]]]) -> tuple[Image.Image, dict]:
    """Shelf-pack cropped RGBA sprites into a single 2048x2048 atlas with safe transparent margins."""
    # Sort tallest first for high packing efficiency
    ordered = sorted(items, key=lambda it: it[1].height, reverse=True)
    atlas = Image.new("RGBA", (ATLAS_SIZE, ATLAS_SIZE), (0, 0, 0, 0))
    placements = {}
    x, y, row_h = PAD, PAD, 0
    for name, crop, orig_box in ordered:
        cw, ch = crop.size
        if x + cw + PAD > ATLAS_SIZE:
            x = PAD
            y += row_h + PAD
            row_h = 0
        if y + ch + PAD > ATLAS_SIZE:
            raise RuntimeError(f"Atlas overflow while packing {name} ({cw}x{ch}) at y={y}")
        atlas.paste(crop, (x, y))
        placements[name] = {
            "atlasRect": [x, y, cw, ch],
            "uv": [x / ATLAS_SIZE, y / ATLAS_SIZE, cw / ATLAS_SIZE, ch / ATLAS_SIZE],
            "rect": [orig_box[0], orig_box[1], orig_box[2] - orig_box[0], orig_box[3] - orig_box[1]],
        }
        x += cw + PAD
        row_h = max(row_h, ch)
    print(f"Packed {len(placements)} layers into {ATLAS_SIZE}x{ATLAS_SIZE} (used height: {y + row_h + PAD}px)")
    return atlas, placements


def build_hit_mask() -> Image.Image:
    """Create a generous 320x320 opaque silhouette mask covering rest pose + sway envelope."""
    ref = Image.open(RIG_SRC / "reference.png").convert("RGBA")
    a = ref.getchannel("A")
    # Dilate generously so swinging hair, hands, and shoes remain clickable/unclipped on Windows layered window
    dil = a.resize((320, 320), Image.Resampling.LANCZOS)
    for _ in range(3):
        dil = dil.filter(ImageFilter.MaxFilter(5))
    mask = Image.new("RGBA", (320, 320), (0, 0, 0, 0))
    black = Image.new("RGBA", (320, 320), (0, 0, 0, 255))
    mask.paste(black, (0, 0), dil.point(lambda v: 255 if v > 8 else 0))
    return mask


def build_expression_palette() -> Image.Image:
    """Render a clean 6x3 (18-expression) hand-painted preview sheet for PetExpressionPicker.qml."""
    # Load canonical layers to composite crisp 180x180 head portraits!
    def L(name: str) -> Image.Image:
        return Image.open(LAYERS_DIR / f"{name}.png").convert("RGBA")

    hb = L("hair_back")
    el, er = L("ear_l"), L("ear_r")
    face = L("face_base")
    bmark, brosy = L("blush_marks"), L("blush_rosy")
    sl, sr = L("sclera_l"), L("sclera_r")
    il, ir = L("iris_l"), L("iris_r")
    hl, hr = L("highlight_l"), L("highlight_r")
    lul, lur = L("lash_upper_l"), L("lash_upper_r")
    lll, llr = L("lash_lower_l"), L("lash_lower_r")
    eshut_l, eshut_r = L("eye_shut_l"), L("eye_shut_r")
    ehap_l, ehap_r = L("eye_happy_l"), L("eye_happy_r")
    bl, br = L("brow_l"), L("brow_r")
    bsh = L("bangs_shadow")
    hsl, hsr = L("hair_side_l"), L("hair_side_r")
    bangs, ahoge = L("hair_bangs"), L("hair_ahoge")

    mouths = {k: L(f"mouth_{k}") for k in ("closed", "open", "wide", "oh", "cat", "tongue", "pout")}
    fxs = {k: L(f"fx_{k}") for k in ("sparkle", "music", "heart", "sweat", "question", "anger")}
    star_l, star_r = L("eye_star_l"), L("eye_star_r")
    tear_l, tear_r = L("eye_tear_l"), L("eye_tear_r")

    def clip_by(im: Image.Image, mask_img: Image.Image) -> Image.Image:
        out = im.copy()
        out.putalpha(Image.eval(out.getchannel("A"), lambda v: v))
        from PIL import ImageChops
        out.putalpha(ImageChops.multiply(out.getchannel("A"), mask_img.getchannel("A")))
        return out

    def alpha_scale(im: Image.Image, s: float) -> Image.Image:
        out = im.copy()
        out.putalpha(out.getchannel("A").point(lambda v: int(v * s)))
        return out

    # 18 curated VTuber expressions (id, eyes_mode, mouth, rosy, fx, star, tear, brow_dy)
    presets = [
        ("smile",    "open",   "closed", 0.20, None,       False, False, 0),
        ("happy",    "happy",  "open",   0.65, "music",    False, False, -6),
        ("laugh",    "happy",  "wide",   0.80, "sparkle",  False, False, -8),
        ("wink",     "wink",   "tongue", 0.55, "sparkle",  False, False, -2),
        ("adore",    "happy",  "cat",    0.95, "heart",    False, False, -4),
        ("amazed",   "open",   "wide",   0.55, "sparkle",  True,  False, -10),
        ("playful",  "wink",   "cat",    0.45, "music",    False, False, -4),
        ("shy",      "open",   "pout",   0.95, None,       False, True,  4),
        ("proud",    "shut",   "closed", 0.45, "sparkle",  False, False, -4),
        ("thinking", "open",   "pout",   0.10, None,       False, False, 4),
        ("puzzled",  "open",   "oh",     0.15, "question", False, False, 4),
        ("focused",  "open",   "closed", 0.05, None,       False, False, 8),
        ("expect",   "open",   "oh",     0.50, "sparkle",  True,  False, -6),
        ("sleepy",   "shut",   "oh",     0.25, None,       False, False, 6),
        ("smug",     "open",   "cat",    0.35, "sparkle",  False, False, 2),
        ("pouting",  "open",   "pout",   0.75, None,       False, False, 10),
        ("nervous",  "open",   "pout",   0.35, "sweat",    False, False, 6),
        ("angry",    "open",   "wide",   0.85, "anger",    False, False, 14),
        ("sad",      "open",   "pout",   0.45, None,       False, True,  8),
        ("startled", "open",   "oh",     0.30, "sweat",    False, False, -12),
    ]
    # 5 columns x 4 rows = 20 expressions, each 180x180 -> 900x720
    cols, rows, cell = 5, 4, 180
    sheet = Image.new("RGBA", (cols * cell, rows * cell), (0, 0, 0, 0))
    for i, (pid, emode, mkey, rosy_a, fxk, has_star, has_tear, bdy) in enumerate(presets):
        c = Image.new("RGBA", (CANVAS, CANVAS), (0, 0, 0, 0))
        for im in (hb, el, er, face, bmark):
            c.alpha_composite(im)
        if rosy_a > 0:
            c.alpha_composite(alpha_scale(brosy, rosy_a))
        # Left eye
        if emode == "happy" or emode == "wink":
            c.alpha_composite(ehap_l)
        elif emode == "shut":
            c.alpha_composite(eshut_l)
        else:
            c.alpha_composite(sl)
            c.alpha_composite(clip_by(il, sl))
            c.alpha_composite(clip_by(hl, sl))
            if has_star:
                c.alpha_composite(clip_by(star_l, sl))
            if has_tear:
                c.alpha_composite(clip_by(tear_l, sl))
            c.alpha_composite(lll)
            c.alpha_composite(lul)
        # Right eye
        if emode == "happy":
            c.alpha_composite(ehap_r)
        elif emode == "shut":
            c.alpha_composite(eshut_r)
        else:
            c.alpha_composite(sr)
            c.alpha_composite(clip_by(ir, sr))
            c.alpha_composite(clip_by(hr, sr))
            if has_star:
                c.alpha_composite(clip_by(star_r, sr))
            if has_tear:
                c.alpha_composite(clip_by(tear_r, sr))
            c.alpha_composite(llr)
            c.alpha_composite(lur)
        c.alpha_composite(mouths[mkey])
        # Brows shifted by bdy
        for b in (bl, br):
            bs = Image.new("RGBA", (CANVAS, CANVAS), (0, 0, 0, 0))
            bs.paste(b, (0, bdy))
            c.alpha_composite(bs)
        for im in (bsh, hsl, hsr, bangs, ahoge):
            c.alpha_composite(im)
        for b in (bl, br):
            bs = Image.new("RGBA", (CANVAS, CANVAS), (0, 0, 0, 0))
            bs.paste(b, (0, bdy))
            c.alpha_composite(alpha_scale(bs, 0.58))
        if fxk:
            c.alpha_composite(fxs[fxk])
        # Crop head square (180..1030, 60..910)
        head_crop = c.crop((170, 55, 1030, 915)).resize((cell, cell), Image.Resampling.LANCZOS)
        r, col = divmod(i, cols)
        sheet.alpha_composite(head_crop, (col * cell, r * cell))
    return sheet, [p[0] for p in presets]


def main() -> None:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    # Unify bounding boxes for each eye's socket parts (sclera + upper lash + lower lash)
    # so uv.y in [0..1] represents the EXACT SAME canonical pixel Y during blinking/smiling!
    raw_imgs: dict[str, Image.Image] = {}
    raw_boxes: dict[str, tuple[int, int, int, int]] = {}
    for spec in LAYER_SPECS:
        lid = spec[0]
        path = LAYERS_DIR / f"{lid}.png"
        if not path.is_file():
            raise FileNotFoundError(f"Missing layer PNG: {path}")
        im = Image.open(path).convert("RGBA")
        bb = im.getbbox()
        if not bb:
            raise RuntimeError(f"Empty layer PNG: {path}")
        raw_imgs[lid] = im
        raw_boxes[lid] = (max(0, bb[0] - 2), max(0, bb[1] - 2), min(CANVAS, bb[2] + 2), min(CANVAS, bb[3] + 2))

    for group_ids in (("sclera_l", "lash_upper_l", "lash_lower_l"), ("sclera_r", "lash_upper_r", "lash_lower_r")):
        ux0 = min(raw_boxes[k][0] for k in group_ids)
        uy0 = min(raw_boxes[k][1] for k in group_ids)
        ux1 = max(raw_boxes[k][2] for k in group_ids)
        uy1 = max(raw_boxes[k][3] for k in group_ids)
        for k in group_ids:
            raw_boxes[k] = (ux0, uy0, ux1, uy1)

    items = []
    meta_map = {}
    for spec in LAYER_SPECS:
        lid, group, z, pivot, depth, mode, anchor_y, mesh_res = spec
        x0, y0, x1, y1 = raw_boxes[lid]
        crop = raw_imgs[lid].crop((x0, y0, x1, y1))
        items.append((lid, crop, (x0, y0, x1, y1)))
        meta_map[lid] = {
            "id": lid,
            "group": group,
            "z": z,
            "pivot": list(pivot),
            "depth": depth,
            "mode": mode,
            "anchorY": anchor_y,
            "mesh": list(mesh_res),
        }

    atlas, placements = pack_rects(items)
    atlas.save(OUT_DIR / "atlas.png", optimize=True)

    layers_out = []
    for spec in LAYER_SPECS:
        lid = spec[0]
        entry = {**meta_map[lid], **placements[lid]}
        layers_out.append(entry)

    # Also build expression sheet and hit mask
    faces_sheet, expr_ids = build_expression_palette()
    faces_sheet.save(OUT_DIR / "faces.png", optimize=True)
    build_hit_mask().save(OUT_DIR / "hit.png", optimize=True)

    rig = {
        "format": "umeko-live25d",
        "version": 1,
        "canvas": [CANVAS, CANVAS],
        "atlas": [ATLAS_SIZE, ATLAS_SIZE],
        "contentTop": 0.072,
        "expressions": expr_ids,
        "layers": layers_out,
    }
    (OUT_DIR / "rig.json").write_text(json.dumps(rig, indent=1) + "\n", encoding="utf-8")
    print(f"Wrote rig.json ({len(layers_out)} layers), atlas.png ({(OUT_DIR/'atlas.png').stat().st_size // 1024} KB), faces.png, hit.png")


if __name__ == "__main__":
    main()
