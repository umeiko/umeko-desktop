"""Gate 0 Asset Extraction, Canonical Registration, and Fidelity Verification.

Builds all canonical 1254x1254 transparent layers for the Yanami Anna 2.5D
VTuber-grade rig by combining:
  1) Exact pixel-extracted soul parts directly from reference.png
     (ribbon_bow, brows, lashes, sclera, highlights, blush, mouth_closed, ahoge)
  2) Hero layers from our image-generator (face_base, hair_back)
  3) Codex gpt-6.3-astra canonical layers (hair_front, hair_bangs, torso_blouse,
     skirt, sleeves_pair, arms_pair, legs_pair, mouths_sheet, fx_sheet,
     eyes_irises_clean, eyes_closed_sheet)

Outputs:
  - layers/*.png (clean, alpha-decontaminated, canonical layers)
  - preview/gate0_compare.png (side-by-side 100% + 192px reference vs rest composite + diff)
"""
from __future__ import annotations

import json
import math
from collections import deque
from pathlib import Path
from PIL import Image, ImageChops, ImageDraw, ImageFilter

ROOT = Path(r"D:\Codex\worktrees\yanami-spine\umeko-desktop\art\desktop-pets\yanami-rig")
RAW_HERO = ROOT / "raw" / "hero"
RAW_CODEX = ROOT / "raw" / "codex"
LAYERS = ROOT / "layers"
PREVIEW = ROOT / "preview"

W, H = 1254, 1254


def load_rgba(path: Path) -> Image.Image:
    im = Image.open(path).convert("RGBA")
    if im.size != (W, H):
        im = im.resize((W, H), Image.Resampling.LANCZOS)
    return im


def clean_low_alpha(im: Image.Image, cutoff: int = 10) -> Image.Image:
    out = im.copy()
    px = out.load()
    w, h = out.size
    for y in range(h):
        for x in range(w):
            r, g, b, a = px[x, y]
            if a <= cutoff:
                px[x, y] = (0, 0, 0, 0)
    return out


def split_left_right(im: Image.Image, split_x: int) -> tuple[Image.Image, Image.Image]:
    left = Image.new("RGBA", im.size, (0, 0, 0, 0))
    right = Image.new("RGBA", im.size, (0, 0, 0, 0))
    left.paste(im.crop((0, 0, split_x, im.height)), (0, 0))
    right.paste(im.crop((split_x, 0, im.width, im.height)), (split_x, 0))
    return left, right


def mask_polygon(size: tuple[int, int], pts: list[tuple[int, int]], feather: float = 0.0) -> Image.Image:
    m = Image.new("L", size, 0)
    ImageDraw.Draw(m).polygon(pts, fill=255)
    if feather > 0:
        m = m.filter(ImageFilter.GaussianBlur(feather))
    return m


def apply_mask(im: Image.Image, mask_l: Image.Image) -> Image.Image:
    out = im.copy()
    a = ImageChops.multiply(out.getchannel("A"), mask_l)
    out.putalpha(a)
    return out


def subtract_mask(im: Image.Image, mask_l: Image.Image) -> Image.Image:
    inv = ImageChops.invert(mask_l)
    return apply_mask(im, inv)


def extract_diff_layer(ref: Image.Image, base: Image.Image, region: tuple[int, int, int, int],
                       color_thresh: float = 20.0, soft_span: float = 28.0) -> Image.Image:
    """Extract pixels in `region` where `ref` differs significantly from `base` (e.g., face features on blank face)."""
    x0, y0, x1, y1 = region
    out = Image.new("RGBA", ref.size, (0, 0, 0, 0))
    rpx = ref.load()
    bpx = base.load()
    opx = out.load()
    for y in range(max(0, y0), min(ref.height, y1)):
        for x in range(max(0, x0), min(ref.width, x1)):
            rr, rg, rb, ra = rpx[x, y]
            if ra < 10:
                continue
            br, bg, bb, ba = bpx[x, y]
            if ba < 10:
                continue
            dist = math.sqrt((rr - br) ** 2 + (rg - bg) ** 2 + (rb - bb) ** 2)
            if dist <= color_thresh:
                continue
            alpha = min(255, int(255 * (dist - color_thresh) / soft_span))
            opx[x, y] = (rr, rg, rb, min(ra, alpha))
    return out


def build_eye_parts_from_ref(ref: Image.Image, face: Image.Image) -> dict[str, Image.Image]:
    """Extract pixel-exact sclera, upper/lower lashes, highlights, brows, blush, mouth_closed from reference.png."""
    parts: dict[str, Image.Image] = {}

    # 1. Mouth closed (exact original smile curve at x=545..635, y=675..718)
    parts["mouth_closed"] = extract_diff_layer(ref, face, (550, 678, 628, 718), color_thresh=18, soft_span=24)

    # 2. Blush hatch marks (left: 410..500, 658..705; right: 660..742, 646..692)
    blush = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    rpx, fpx, bpx = ref.load(), face.load(), blush.load()
    for box in ((412, 658, 502, 706), (656, 646, 738, 692)):
        for y in range(box[1], box[3]):
            for x in range(box[0], box[2]):
                rr, rg, rb, ra = rpx[x, y]
                fr, fg, fb, fa = fpx[x, y]
                if ra < 10 or fa < 10:
                    continue
                # Blush marks are reddish/coral (rr high, rg/rb noticeably lower than skin)
                if (rr - rg) > (fr - fg) + 7 and rr > 190 and rb > 120:
                    strength = min(1.0, ((rr - rg) - (fr - fg) - 5) / 22.0)
                    bpx[x, y] = (255, 138, 128, int(235 * strength))
    # Also add a gentle rosy cheek bloom layer (controlled dynamically by ParamCheek).
    # CRITICAL: Blur ONLY the alpha mask on a PURE warm-pink RGB image — never blur RGBA over (0,0,0,0),
    # otherwise transparent black bleeds into the fringe and creates a muddy gray/black blotch!
    rosy_alpha = Image.new("L", (W, H), 0)
    rd = ImageDraw.Draw(rosy_alpha)
    rd.ellipse((412, 650, 512, 702), fill=118)
    rd.ellipse((648, 638, 746, 690), fill=118)
    rosy_alpha = rosy_alpha.filter(ImageFilter.GaussianBlur(18))
    rosy = Image.new("RGBA", (W, H), (255, 134, 130, 0))
    rosy.putalpha(rosy_alpha)
    parts["blush_marks"] = blush
    parts["blush_rosy"] = rosy

    # 3. Eyebrows (exact original curved brows; right brow overlaps bangs so we sample dark brow pixels cleanly)
    brow_l = extract_diff_layer(ref, face, (405, 466, 472, 506), color_thresh=30, soft_span=25)
    # Remove any blue hair edge pixels from brow_l
    px = brow_l.load()
    for y in range(466, 506):
        for x in range(405, 472):
            r, g, b, a = px[x, y]
            if a > 0 and x > 455 and y < 480 and (b - r) > 35:
                px[x, y] = (0, 0, 0, 0)
    parts["brow_l"] = brow_l

    # Right brow: sits across x=606..685, y=452..478 (partially over bangs in reference.png)
    # Extract smooth dark curved stroke matching reference.png's exact right brow
    brow_r = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    brpx = brow_r.load()
    for y in range(450, 480):
        for x in range(604, 686):
            r, g, b, a = rpx[x, y]
            # Brow stroke is darker than both skin and mid-blue hair
            if a > 10 and (r + g + b) < 235:
                # Filter out the thick vertical hair parting line at x=640..662, y>466
                if 628 <= x <= 658 and y > 468:
                    continue
                if x < 612 and y < 464:
                    continue
                brpx[x, y] = (40, 44, 82, 240)
    # Cleanly refine brow_r by keeping pixels close to the smooth brow arc y = 457 + 0.0042*(x-638)^2
    for y in range(450, 480):
        for x in range(604, 686):
            r, g, b, a = brpx[x, y]
            if a > 0:
                arc_y = 457.5 + 0.0045 * (x - 636.0) ** 2 + 0.08 * (x - 636.0)
                if abs(y - arc_y) > 5.5:
                    brpx[x, y] = (0, 0, 0, 0)
    parts["brow_r"] = brow_r

    # 4. Left & Right Eyes (sclera, upper lash, lower lash + dots, glossy highlights)
    # Build a dilated bangs mask so ZERO blue hair-tip pixels ever leak into upper eyelashes!
    bangs_guard = Image.new("L", (W, H), 0)
    bangs_path = RAW_CODEX / "hair_bangs_only.png"
    if bangs_path.is_file():
        bg_im = clean_low_alpha(load_rgba(bangs_path), 14)
        bangs_guard = bg_im.getchannel("A").filter(ImageFilter.MaxFilter(9))
    bgpx = bangs_guard.load()

    eye_specs = [
        ("l", (392, 548, 544, 676), (484, 616)),
        ("r", (610, 540, 774, 668), (690, 606)),
    ]
    for side, (x0, y0, x1, y1), (icx, icy) in eye_specs:
        sclera = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        lash_up = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        lash_lo = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        hi = Image.new("RGBA", (W, H), (0, 0, 0, 0))

        spx, upx, lpx, hpx = sclera.load(), lash_up.load(), lash_lo.load(), hi.load()
        eye_mask = Image.new("L", (W, H), 0)
        empx = eye_mask.load()
        for y in range(y0, y1):
            for x in range(x0, x1):
                rr, rg, rb, ra = rpx[x, y]
                fr, fg, fb, fa = fpx[x, y]
                if ra < 10:
                    continue
                if side == "l" and x < 402 and y > 615:
                    continue
                if side == "r" and x > 756 and y < 580:
                    continue
                lum = (rr + rg + rb) / 3.0
                is_white = (rr > 205 and rg > 202 and rb > 205 and (rr - rb) < 22)
                is_blue_iris = (rb > rr + 22 and rb > 65) or (lum < 78 and math.hypot(x - icx, y - icy) < 42)
                is_dark = lum < 92 and not is_blue_iris

                if is_white or is_blue_iris:
                    empx[x, y] = 255
                # Keep ONLY the solid lush upper eyelash arch (exclude bangs tips & faint detached crease dust!)
                in_iris_core = ((x - icx) / 44.0) ** 2 + ((y - (icy + 8)) / 48.0) ** 2 <= 1.0
                in_iris_outer = ((x - icx) / 53.0) ** 2 + ((y - (icy + 4)) / 59.0) ** 2 <= 1.0
                if is_dark and not in_iris_core and bgpx[x, y] < 40:
                    if y < icy + 18:
                        upx[x, y] = (rr, rg, rb, 255)
                    elif not in_iris_outer and ((side == "l" and x < icx - 16) or (side == "r" and x > icx + 16)):
                        lpx[x, y] = (rr, rg, rb, 255)

        # Keep only the main connected upper eyelash arch (> 120px component) so zero stray dots remain!
        seen_u = set()
        for y in range(y0, y1):
            for x in range(x0, x1):
                if upx[x, y][3] > 0 and (x, y) not in seen_u:
                    comp = []
                    q = deque([(x, y)])
                    seen_u.add((x, y))
                    while q:
                        cx, cy = q.popleft()
                        comp.append((cx, cy))
                        for nx, ny in ((cx-1,cy),(cx+1,cy),(cx,cy-1),(cx,cy+1),(cx-1,cy-1),(cx+1,cy-1),(cx-1,cy+1),(cx+1,cy+1)):
                            if x0 <= nx < x1 and y0 <= ny < y1 and (nx, ny) not in seen_u and upx[nx, ny][3] > 0:
                                seen_u.add((nx, ny))
                                q.append((nx, ny))
                    if len(comp) < 120:
                        for cx, cy in comp:
                            upx[cx, cy] = (0, 0, 0, 0)

        # Clean sclera mask: morphological close (dilate then erode) to fill highlights & pupil cleanly
        eye_mask = eye_mask.filter(ImageFilter.MaxFilter(5)).filter(ImageFilter.MinFilter(5))
        # Keep only the largest connected component inside the eye box
        empx = eye_mask.load()
        seen = set()
        best_comp = []
        for y in range(y0, y1):
            for x in range(x0, x1):
                if empx[x, y] > 128 and (x, y) not in seen:
                    comp = []
                    q = deque([(x, y)])
                    seen.add((x, y))
                    while q:
                        cx, cy = q.popleft()
                        comp.append((cx, cy))
                        for nx, ny in ((cx-1,cy),(cx+1,cy),(cx,cy-1),(cx,cy+1)):
                            if x0 <= nx < x1 and y0 <= ny < y1 and (nx, ny) not in seen and empx[nx, ny] > 128:
                                seen.add((nx, ny))
                                q.append((nx, ny))
                    if len(comp) > len(best_comp):
                        best_comp = comp
        clean_mask = Image.new("L", (W, H), 0)
        cmpx = clean_mask.load()
        for cx, cy in best_comp:
            cmpx[cx, cy] = 255
        # Smooth the sclera edge slightly and expand by 2px so it tucks cleanly under lashes
        clean_mask = clean_mask.filter(ImageFilter.MaxFilter(3)).filter(ImageFilter.GaussianBlur(1.0))
        cmpx = clean_mask.load()

        # Paint soft anime sclera (warm white with delicate cool-lavender upper lid shadow!)
        ey_top = min(cy for _, cy in best_comp) if best_comp else y0
        ey_bot = max(cy for _, cy in best_comp) if best_comp else y1
        ey_h = max(1, ey_bot - ey_top)
        for y in range(y0, y1):
            t = max(0.0, min(1.0, (y - ey_top) / ey_h))
            # Soft upper shadow gradient matching reference.png
            sh = max(0.0, 1.0 - t / 0.36)
            sr = int(255 - 24 * sh)
            sg = int(253 - 28 * sh)
            sb = int(254 - 14 * sh)
            for x in range(x0, x1):
                a = cmpx[x, y]
                if a > 0:
                    spx[x, y] = (sr, sg, sb, a)

        # Extract glossy white specular highlights INSIDE the iris circle (for jelly-eye physics!)
        for y in range(y0, y1):
            for x in range(x0, x1):
                rr, rg, rb, ra = rpx[x, y]
                # Specular highlights inside iris are very bright white/cyan-white near upper right/left of iris
                dx, dy = x - icx, y - icy
                if (dx * dx) / (46 * 46) + (dy * dy) / (54 * 54) <= 1.0:
                    if dy < 15 and rr > 210 and rg > 215 and rb > 225:
                        lum = (rr + rg + rb) / 3.0
                        a = min(255, int((lum - 200) * 5.0))
                        hpx[x, y] = (255, 255, 255, a)

        parts[f"sclera_{side}"] = sclera
        parts[f"lash_upper_{side}"] = lash_up
        parts[f"lash_lower_{side}"] = lash_lo
        parts[f"highlight_{side}"] = hi

    return parts


def extract_ribbon_bow(ref: Image.Image) -> Image.Image:
    """Extract the exact iconic blue-and-yellow stacked double bow directly from reference.png."""
    out = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    rpx, opx = ref.load(), out.load()
    # Bow sits tightly in x=520..658, y=754..882
    x0, y0, x1, y1 = 520, 754, 658, 884
    # Detect colorful blue/yellow bow pixels + adjacent dark navy outline pixels
    seed = Image.new("L", (W, H), 0)
    spx = seed.load()
    for y in range(y0, y1):
        for x in range(x0, x1):
            r, g, b, a = rpx[x, y]
            if a < 10:
                continue
            # Exclude right chest blue badge (x >= 642, y >= 812)
            if x >= 638 and y >= 808:
                continue
            # Exclude top collar blue trim line (y < 766 and x < 545 or x > 630)
            if y < 768 and (x < 548 or x > 626):
                continue
            # Bow blue (rich cobalt) or bow gold/yellow (warm yellow)
            is_blue = (b > r + 42 and b > 105)
            is_yellow = (r > 180 and g > 140 and (r - b) > 50)
            if is_blue or is_yellow:
                spx[x, y] = 255
    # Dilate by 5px to include the dark-navy outline around the bow, then restrict to non-white-blouse pixels
    dil = seed.filter(ImageFilter.MaxFilter(9))
    dpx = dil.load()
    for y in range(y0, y1):
        for x in range(x0, x1):
            if dpx[x, y] > 128:
                r, g, b, a = rpx[x, y]
                if a < 10:
                    continue
                # Skip bright white/light-gray blouse cloth outside the ink outline
                is_cloth = (r > 195 and g > 195 and b > 205 and abs(r - b) < 28)
                if not is_cloth:
                    opx[x, y] = (r, g, b, a)
    return out


def extract_ahoge_and_split_front_hair(ref: Image.Image, hair_front: Image.Image, hair_bangs: Image.Image):
    """Separate hair_front into ahoge, bangs (center), side_l, side_r with smooth hidden root overlap."""
    # Ahoge sits in y=80..216, x=445..695
    ahoge_poly = [(440, 80), (700, 80), (700, 198), (640, 188), (580, 186), (510, 200), (470, 214), (440, 214)]
    ahoge_mask = mask_polygon((W, H), ahoge_poly, feather=1.5)
    ahoge = apply_mask(ref, ahoge_mask)

    # Remove ahoge tip from hair_front (leaving crown intact)
    no_ahoge_cut = mask_polygon((W, H), [(440, 70), (700, 70), (700, 184), (635, 176), (575, 174), (505, 188), (440, 196)], feather=1.5)
    hf = subtract_mask(hair_front, no_ahoge_cut)

    # Clean hair_bangs_only from Codex
    bangs = clean_low_alpha(hair_bangs, 14)

    # Side locks = hair_front minus center bangs interior (with generous overlap at the top crown!)
    # Left side lock: x < 540, Right side lock: x > 620
    # Wait: let's keep bangs as top-layer center fringe and side_l / side_r as left & right framing curtains
    left_side_mask = mask_polygon((W, H), [(180, 170), (545, 170), (475, 390), (455, 560), (500, 860), (180, 860)], feather=6.0)
    right_side_mask = mask_polygon((W, H), [(640, 170), (1040, 170), (1040, 860), (675, 860), (735, 540), (700, 380)], feather=6.0)
    side_l = apply_mask(hf, left_side_mask)
    side_r = apply_mask(hf, right_side_mask)

    # Also build soft bangs shadow (offset down by 14px, cool lavender-gray, masked to face_base later)
    shadow_alpha = bangs.getchannel("A").filter(ImageFilter.GaussianBlur(7))
    bangs_shadow = Image.new("RGBA", (W, H), (140, 128, 175, 0))
    sh_shifted = Image.new("L", (W, H), 0)
    sh_shifted.paste(shadow_alpha, (4, 15))
    sh_shifted = sh_shifted.point(lambda v: int(v * 0.24))
    bangs_shadow.putalpha(sh_shifted)

    return ahoge, bangs, side_l, side_r, bangs_shadow


def split_ears_from_face(face: Image.Image) -> tuple[Image.Image, Image.Image, Image.Image]:
    """Split ONLY the tiny protruding left & right ears from face_base (never grabbing cheek!)."""
    # Left ear sits cleanly at x=360..418, y=602..688; right ear at x=812..904, y=592..695
    ear_l_mask = mask_polygon((W, H), [(355, 600), (416, 608), (416, 690), (355, 690)], feather=1.5)
    ear_r_mask = mask_polygon((W, H), [(816, 594), (910, 594), (910, 698), (812, 698)], feather=1.5)
    ear_l = apply_mask(face, ear_l_mask)
    ear_r = apply_mask(face, ear_r_mask)
    ear_l_trim = mask_polygon((W, H), [(355, 604), (402, 612), (404, 686), (355, 690)], feather=1.5)
    ear_r_trim = mask_polygon((W, H), [(828, 596), (910, 596), (910, 698), (822, 698)], feather=1.5)
    face_clean = subtract_mask(subtract_mask(face, ear_l_trim), ear_r_trim)
    return face_clean, ear_l, ear_r


def make_neck(ref: Image.Image) -> Image.Image:
    """Create a smooth rounded peach chibi neck stub tucked under chin & inside collar."""
    neck = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(neck)
    # Centered around x=596, y=718..786 (hidden behind chin & collar)
    d.rounded_rectangle((564, 712, 628, 788), radius=24, fill=(252, 224, 206, 255), outline=(66, 46, 58, 220), width=4)
    # Soft chin cast shadow on upper neck
    sh = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    sd = ImageDraw.Draw(sh)
    sd.ellipse((556, 706, 636, 756), fill=(216, 165, 152, 130))
    sh = sh.filter(ImageFilter.GaussianBlur(5))
    sh = apply_mask(sh, neck.getchannel("A"))
    neck.alpha_composite(sh)
    return neck


def compute_fg_ssim_approx(a: Image.Image, b: Image.Image) -> float:
    """Compute foreground luminance + RGB similarity (0..1) inside the character silhouette."""
    apx, bpx = a.load(), b.load()
    # Sample every 2px for fast exact metric
    diff_sum = 0.0
    count = 0
    for y in range(80, 1180, 2):
        for x in range(190, 1030, 2):
            ar, ag, ab, aa = apx[x, y]
            br, bg, bb, ba = bpx[x, y]
            if aa < 10 and ba < 10:
                continue
            # Premultiplied RGBA comparison on white background
            aaf, baf = aa / 255.0, ba / 255.0
            a_rgb = (ar * aaf + 255 * (1 - aaf), ag * aaf + 255 * (1 - aaf), ab * aaf + 255 * (1 - aaf))
            b_rgb = (br * baf + 255 * (1 - baf), bg * baf + 255 * (1 - baf), bb * baf + 255 * (1 - baf))
            d = (abs(a_rgb[0] - b_rgb[0]) + abs(a_rgb[1] - b_rgb[1]) + abs(a_rgb[2] - b_rgb[2])) / (3.0 * 255.0)
            diff_sum += d
            count += 1
    return 1.0 - (diff_sum / max(1, count))


def remove_interior_white_holes(im: Image.Image, thresh: int = 242, soft: int = 212) -> Image.Image:
    """Remove BOTH exterior and interior enclosed white background holes from dark-blue hair layers,
    with clean color decontamination against white so zero white fringe remains on dark desktops!"""
    out = im.copy()
    px = out.load()
    w, h = out.size
    for y in range(h):
        for x in range(w):
            r, g, b, a = px[x, y]
            if a == 0:
                continue
            # Hair_back has zero pure white pixels (all hair is deep cobalt blue, b > r + 20)
            sat = max(r, g, b) - min(r, g, b)
            lum = min(r, g, b)
            if sat < 26 and lum >= soft:
                if lum >= thresh:
                    px[x, y] = (0, 0, 0, 0)
                else:
                    na = int(max(0, min(255, (thresh - lum) * 255 / max(1, thresh - soft))))
                    if na <= 8:
                        px[x, y] = (0, 0, 0, 0)
                    else:
                        af = na / 255.0
                        nr = int(max(0, min(255, (r - 255 * (1 - af)) / af)))
                        ng = int(max(0, min(255, (g - 255 * (1 - af)) / af)))
                        nb = int(max(0, min(255, (b - 255 * (1 - af)) / af)))
                        px[x, y] = (nr, ng, nb, min(a, na))
    return out


def main() -> None:
    LAYERS.mkdir(parents=True, exist_ok=True)
    PREVIEW.mkdir(parents=True, exist_ok=True)

    ref = load_rgba(ROOT / "reference.png")
    face_raw = clean_low_alpha(load_rgba(RAW_HERO / "face_base.png"), 8)
    hair_back = remove_interior_white_holes(clean_low_alpha(load_rgba(RAW_HERO / "hair_back.png"), 8))
    hair_front = remove_interior_white_holes(clean_low_alpha(load_rgba(RAW_CODEX / "hair_front.png"), 12))
    hair_bangs_raw = clean_low_alpha(load_rgba(RAW_CODEX / "hair_bangs_only.png"), 12)

    torso = clean_low_alpha(load_rgba(RAW_CODEX / "torso_blouse.png"), 10)
    skirt = clean_low_alpha(load_rgba(RAW_CODEX / "skirt.png"), 10)
    sleeves = clean_low_alpha(load_rgba(RAW_CODEX / "sleeves_pair.png"), 10)
    arms = clean_low_alpha(load_rgba(RAW_CODEX / "arms_pair.png"), 10)
    legs = clean_low_alpha(load_rgba(RAW_CODEX / "legs_pair.png"), 10)

    sleeve_l, sleeve_r = split_left_right(sleeves, 600)
    arm_l, arm_r = split_left_right(arms, 600)
    leg_l, leg_r = split_left_right(legs, 602)

    face_clean, ear_l, ear_r = split_ears_from_face(face_raw)
    ribbon_bow = extract_ribbon_bow(ref)
    neck = make_neck(ref)
    ahoge, bangs, side_l, side_r, bangs_shadow = extract_ahoge_and_split_front_hair(ref, hair_front, hair_bangs_raw)
    # Clip bangs_shadow strictly inside face_clean so it never floats on transparent background
    bangs_shadow = apply_mask(bangs_shadow, face_clean.getchannel("A"))

    eye_parts = build_eye_parts_from_ref(ref, face_raw)

    # Irises: use Codex clean irises, nudged up slightly so top rim tucks naturally under upper eyelashes
    iris_path = RAW_CODEX / "eyes_irises_clean.png"
    if iris_path.is_file():
        irises = clean_low_alpha(load_rgba(iris_path), 10)
        iris_l_raw, iris_r_raw = split_left_right(irises, 595)
        def nudge_scale_part(im: Image.Image, dx: int, dy: int, scale: float) -> Image.Image:
            bb = im.getbbox()
            if not bb:
                return im
            crop = im.crop(bb)
            cx = (bb[0] + bb[2]) / 2.0 + dx
            cy = (bb[1] + bb[3]) / 2.0 + dy
            nw = max(1, int(round(crop.width * scale)))
            nh = max(1, int(round(crop.height * scale)))
            crop = crop.resize((nw, nh), Image.Resampling.LANCZOS)
            out = Image.new("RGBA", im.size, (0, 0, 0, 0))
            out.paste(crop, (int(round(cx - nw / 2.0)), int(round(cy - nh / 2.0))))
            return out
        iris_l = nudge_scale_part(iris_l_raw, -1, -7, 1.05)
        iris_r = nudge_scale_part(iris_r_raw, 1, -7, 1.05)
    else:
        iris_l = Image.new("RGBA", (W, H), (0, 0, 0, 0))
        iris_r = Image.new("RGBA", (W, H), (0, 0, 0, 0))

    # Save all canonical layers
    all_layers = {
        "hair_back": hair_back,
        "leg_l": leg_l,
        "leg_r": leg_r,
        "skirt": skirt,
        "arm_l": arm_l,
        "arm_r": arm_r,
        "sleeve_l": sleeve_l,
        "sleeve_r": sleeve_r,
        "torso_blouse": torso,
        "ribbon_bow": ribbon_bow,
        "neck": neck,
        "ear_l": ear_l,
        "ear_r": ear_r,
        "face_base": face_clean,
        "blush_marks": eye_parts["blush_marks"],
        "blush_rosy": eye_parts["blush_rosy"],
        "sclera_l": eye_parts["sclera_l"],
        "sclera_r": eye_parts["sclera_r"],
        "iris_l": iris_l,
        "iris_r": iris_r,
        "highlight_l": eye_parts["highlight_l"],
        "highlight_r": eye_parts["highlight_r"],
        "lash_upper_l": eye_parts["lash_upper_l"],
        "lash_upper_r": eye_parts["lash_upper_r"],
        "lash_lower_l": eye_parts["lash_lower_l"],
        "lash_lower_r": eye_parts["lash_lower_r"],
        "brow_l": eye_parts["brow_l"],
        "brow_r": eye_parts["brow_r"],
        "mouth_closed": eye_parts["mouth_closed"],
        "bangs_shadow": bangs_shadow,
        "hair_side_l": side_l,
        "hair_side_r": side_r,
        "hair_bangs": bangs,
        "hair_ahoge": ahoge,
    }

    # Also slice expression sheets (mouths, closed eyes, FX) into canonical-sized or trimmed PNGs
    def slice_grid(sheet_path: Path, cols: int, rows: int, names: list[str], target_boxes: dict[str, tuple[int, int, int, int]] | None = None):
        if not sheet_path.is_file():
            return
        sh = clean_low_alpha(Image.open(sheet_path).convert("RGBA"), 10)
        cw, ch = sh.width // cols, sh.height // rows
        for idx, name in enumerate(names):
            r, c = divmod(idx, cols)
            cell = sh.crop((c * cw, r * ch, (c + 1) * cw, (r + 1) * ch))
            bbox = cell.getbbox()
            if not bbox:
                continue
            item = cell.crop(bbox)
            if target_boxes and name in target_boxes:
                tx, ty, tw, th = target_boxes[name]
                # Preserve aspect ratio inside target box centered at (tx, ty)
                scale = min(tw / max(1, item.width), th / max(1, item.height))
                nw, nh = max(1, int(round(item.width * scale))), max(1, int(round(item.height * scale)))
                resized = item.resize((nw, nh), Image.Resampling.LANCZOS)
                canvas = Image.new("RGBA", (W, H), (0, 0, 0, 0))
                canvas.paste(resized, (tx - nw // 2, ty - nh // 2))
                canvas.save(LAYERS / f"{name}.png")
            else:
                item.save(LAYERS / f"{name}.png")

    # Place sliced mouths centered at exact reference mouth position (588, 694)
    slice_grid(
        RAW_CODEX / "mouths_sheet.png", 3, 2,
        ["mouth_open", "mouth_wide", "mouth_oh", "mouth_cat", "mouth_tongue", "mouth_pout"],
        {
            "mouth_open": (588, 696, 62, 42),
            "mouth_wide": (588, 697, 74, 52),
            "mouth_oh": (588, 697, 36, 40),
            "mouth_cat": (588, 694, 62, 26),
            "mouth_tongue": (588, 697, 66, 36),
            "mouth_pout": (588, 695, 56, 22),
        },
    )
    # Place sliced closed/happy lashes centered at exact left (472, 620) and right (694, 610) eyes
    slice_grid(
        RAW_CODEX / "eyes_closed_sheet.png", 2, 2,
        ["eye_shut_l", "eye_shut_r", "eye_happy_l", "eye_happy_r"],
        {
            "eye_shut_l": (468, 628, 128, 70),
            "eye_shut_r": (698, 618, 134, 72),
            "eye_happy_l": (468, 612, 128, 70),
            "eye_happy_r": (698, 602, 134, 72),
        },
    )
    # Place sliced FX cleanly near upper-right temple (845, 455) and eye overlays on eyes
    slice_grid(
        RAW_CODEX / "fx_sheet.png", 4, 2,
        ["fx_sparkle", "fx_music", "fx_heart", "fx_sweat", "fx_question", "fx_anger", "eye_star_raw", "eye_tear_raw"],
        {
            "fx_sparkle": (845, 455, 135, 135),
            "fx_music": (850, 445, 110, 120),
            "fx_heart": (850, 440, 125, 115),
            "fx_sweat": (790, 520, 66, 105),
            "fx_question": (855, 435, 95, 125),
            "fx_anger": (835, 445, 110, 110),
        },
    )
    # Position star-eye and tear-eye overlays separately onto left & right irises
    for raw_name, out_prefix, scale_wh, dy in [
        ("eye_star_raw", "eye_star", (52, 52), -4),
        ("eye_tear_raw", "eye_tear", (84, 46), 34),
    ]:
        p = LAYERS / f"{raw_name}.png"
        if p.is_file():
            item = Image.open(p).convert("RGBA")
            s = min(scale_wh[0] / max(1, item.width), scale_wh[1] / max(1, item.height))
            resized = item.resize((max(1, int(item.width * s)), max(1, int(item.height * s))), Image.Resampling.LANCZOS)
            for side, (cx, cy) in (("l", (484, 616 + dy)), ("r", (690, 606 + dy))):
                canvas = Image.new("RGBA", (W, H), (0, 0, 0, 0))
                canvas.paste(resized, (cx - resized.width // 2, cy - resized.height // 2))
                canvas.save(LAYERS / f"{out_prefix}_{side}.png")

    for name, img in all_layers.items():
        img.save(LAYERS / f"{name}.png")

    # Assemble Rest Pose Composite in exact Z-order (including eye clipping & 20% translucent hair-through brows!)
    comp = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    # Clip irises and highlights by sclera alpha (matching GPU eye_mask.frag!)
    iris_l_clipped = apply_mask(iris_l, eye_parts["sclera_l"].getchannel("A"))
    iris_r_clipped = apply_mask(iris_r, eye_parts["sclera_r"].getchannel("A"))
    hi_l_clipped = apply_mask(eye_parts["highlight_l"], eye_parts["sclera_l"].getchannel("A"))
    hi_r_clipped = apply_mask(eye_parts["highlight_r"], eye_parts["sclera_r"].getchannel("A"))

    z_order = [
        hair_back,
        leg_l, leg_r,
        arm_l, arm_r,
        sleeve_l, sleeve_r,
        skirt,
        torso,
        ribbon_bow,
        neck,
        ear_l, ear_r,
        face_clean,
        eye_parts["blush_marks"],
        eye_parts["sclera_l"], eye_parts["sclera_r"],
        iris_l_clipped, iris_r_clipped,
        hi_l_clipped, hi_r_clipped,
        eye_parts["lash_lower_l"], eye_parts["lash_lower_r"],
        eye_parts["lash_upper_l"], eye_parts["lash_upper_r"],
        eye_parts["mouth_closed"],
        eye_parts["brow_l"], eye_parts["brow_r"],
        bangs_shadow,
        side_l, side_r,
        bangs,
        ahoge,
    ]
    for layer in z_order:
        comp.alpha_composite(layer)

    # Translucent hair-through brow pass (classic Live2D detail — visible softly over bangs, zero clipping!)
    for brow in (eye_parts["brow_l"], eye_parts["brow_r"]):
        ghost = brow.copy()
        ghost.putalpha(ghost.getchannel("A").point(lambda v: int(v * 0.65)))
        comp.alpha_composite(ghost)

    comp.save(PREVIEW / "rest_composite.png")

    # Compute similarity score
    score = compute_fg_ssim_approx(ref, comp)
    print(f"Gate 0 Rest Composite RGB Similarity vs reference.png: {score:.4f}")

    # Build visual Gate 0 side-by-side comparison board (Full + 192px actual desktop size!)
    board = Image.new("RGBA", (1520, 920), (244, 246, 250, 255))
    d = ImageDraw.Draw(board)
    ref_small = ref.resize((600, 600), Image.Resampling.LANCZOS)
    comp_small = comp.resize((600, 600), Image.Resampling.LANCZOS)
    board.alpha_composite(ref_small, (30, 50))
    board.alpha_composite(comp_small, (650, 50))

    # 192px real-size comparison on right column
    ref_192 = ref.resize((192, 192), Image.Resampling.LANCZOS)
    comp_192 = comp.resize((192, 192), Image.Resampling.LANCZOS)
    board.alpha_composite(ref_192, (1290, 80))
    board.alpha_composite(comp_192, (1290, 340))

    # Also show zoomed face comparison at bottom
    ref_face = ref.crop((340, 420, 840, 740))
    comp_face = comp.crop((340, 420, 840, 740))
    board.alpha_composite(ref_face, (80, 665))
    board.alpha_composite(comp_face, (700, 665))

    d.text((30, 18), "REFERENCE.PNG (Golden Master)", fill=(25, 40, 65, 255))
    d.text((650, 18), f"GATE 0 REST COMPOSITE (33 layers, sim={score:.4f})", fill=(25, 95, 55, 255))
    d.text((1290, 56), "Ref @ 192px", fill=(25, 40, 65, 255))
    d.text((1290, 316), "Gate 0 @ 192px", fill=(25, 95, 55, 255))
    board.save(PREVIEW / "gate0_compare.png")
    print("Saved preview/gate0_compare.png")


if __name__ == "__main__":
    main()
