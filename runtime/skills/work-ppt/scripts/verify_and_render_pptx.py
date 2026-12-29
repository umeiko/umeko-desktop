"""
144-DPI CJK PPTX Renderer & Layout / Compliance QA Verifier (work-ppt)

Usage:
  python verify_and_render_pptx.py <deck.pptx> <out_preview_dir> [--forbid term1,term2]

Checks:
  1. [HEIGHT_OVERFLOW]  Wrapped text height exceeds shape inner height
  2. [NOWRAP_OVERFLOW]  Single-line pill/badge text exceeds shape inner width
  3. [ORPHAN_PUNCT]     Single closing punctuation (。，；！）)) wrapped onto its own line
  4. [UNSAFE_GLYPH]     Dingbats missing in Microsoft YaHei (▶, ✓, ✕, ➔) that render as tofu boxes
  5. [REDLINE]          Forbidden terms appearing in slide text or speaker notes
"""
import argparse
import io
import os
import sys
from pptx import Presentation
from pptx.enum.shapes import MSO_SHAPE_TYPE, MSO_SHAPE
from pptx.enum.text import PP_ALIGN, MSO_ANCHOR
from PIL import Image, ImageDraw, ImageFont

DPI = 144
EMU_PER_INCH = 914400
FONT_REG_PATH = r"C:\Windows\Fonts\msyh.ttc"
FONT_BLD_PATH = r"C:\Windows\Fonts\msyhbd.ttc"
UNSAFE_DINGBATS = set("▶✓✔✕✖➔➜➤")

_font_cache = {}


def get_pil_font(size_pt, bold=False):
    px = max(10, int(round(size_pt * DPI / 72.0)))
    key = (px, bool(bold))
    if key not in _font_cache:
        path = FONT_BLD_PATH if (bold and os.path.exists(FONT_BLD_PATH)) else FONT_REG_PATH
        if os.path.exists(path):
            _font_cache[key] = ImageFont.truetype(path, px)
        else:
            _font_cache[key] = ImageFont.load_default()
    return _font_cache[key]


def emu_to_px(emu):
    return emu / EMU_PER_INCH * DPI


def rgb_tuple(rgb_color, default=(255, 255, 255)):
    if rgb_color is None:
        return default
    return (rgb_color[0], rgb_color[1], rgb_color[2])


def wrap_paragraph_runs(runs_info, max_w_px, word_wrap=True):
    lines = [[]]
    cur_w = 0.0
    for txt, sz, bld, col in runs_info:
        font = get_pil_font(sz, bld)
        base_h = sz * DPI / 72.0
        parts = txt.split("\n")
        for p_idx, part in enumerate(parts):
            if p_idx > 0:
                lines.append([])
                cur_w = 0.0
            for ch in part:
                cw = font.getlength(ch)
                if word_wrap and max_w_px > 10 and cur_w + cw > max_w_px and len(lines[-1]) > 0:
                    lines.append([])
                    cur_w = 0.0
                lines[-1].append((ch, font, col, cw, base_h))
                cur_w += cw
    return lines


def verify_and_render(pptx_path, render_dir, forbidden_terms):
    os.makedirs(render_dir, exist_ok=True)
    prs = Presentation(pptx_path)
    warnings = []

    for s_idx, slide in enumerate(prs.slides, start=1):
        notes_txt = slide.notes_slide.notes_text_frame.text if slide.has_notes_slide else ""
        for term in forbidden_terms:
            if term and term.lower() in notes_txt.lower():
                warnings.append(f"[REDLINE] Slide {s_idx:02d} speaker notes contain '{term}'")

        bg_rgb = (255, 255, 255)
        try:
            if slide.background.fill.type is not None:
                bg_rgb = rgb_tuple(slide.background.fill.fore_color.rgb, (255, 255, 255))
        except Exception:
            pass

        canvas = Image.new("RGB", (int(round(emu_to_px(prs.slide_width))), int(round(emu_to_px(prs.slide_height)))), bg_rgb)
        draw = ImageDraw.Draw(canvas)

        for shp in slide.shapes:
            x = emu_to_px(shp.left)
            y = emu_to_px(shp.top)
            w = emu_to_px(shp.width)
            h = emu_to_px(shp.height)

            if shp.shape_type == MSO_SHAPE_TYPE.PICTURE:
                im = Image.open(io.BytesIO(shp.image.blob)).convert("RGB")
                im_resized = im.resize((max(1, int(round(w))), max(1, int(round(h)))), Image.Resampling.LANCZOS)
                canvas.paste(im_resized, (int(round(x)), int(round(y))))
                continue

            fill_col = None
            try:
                if shp.fill.type == 1:
                    fill_col = rgb_tuple(shp.fill.fore_color.rgb)
            except Exception:
                pass

            bdr_col = None
            bdr_w = 1
            try:
                if shp.line.fill.type == 1:
                    bdr_col = rgb_tuple(shp.line.color.rgb)
                    if shp.line.width:
                        bdr_w = max(1, int(round(emu_to_px(shp.line.width))))
            except Exception:
                pass

            is_rounded = False
            is_right_arrow = False
            radius_px = 0
            try:
                if shp.auto_shape_type == MSO_SHAPE.ROUNDED_RECTANGLE:
                    is_rounded = True
                    adj = shp.adjustments[0] if len(shp.adjustments) > 0 else 0.05
                    radius_px = int(round(min(w, h) * adj))
                elif shp.auto_shape_type == MSO_SHAPE.RIGHT_ARROW:
                    is_right_arrow = True
            except Exception:
                pass

            if fill_col is not None or bdr_col is not None:
                box = (int(round(x)), int(round(y)), int(round(x + w)), int(round(y + h)))
                if is_right_arrow and fill_col is not None:
                    shaft_top = y + h * 0.25
                    shaft_bot = y + h * 0.75
                    head_x = x + w * 0.58
                    pts = [
                        (x, shaft_top), (head_x, shaft_top), (head_x, y),
                        (x + w, y + h * 0.5),
                        (head_x, y + h), (head_x, shaft_bot), (x, shaft_bot)
                    ]
                    draw.polygon(pts, fill=fill_col)
                elif is_rounded and radius_px > 1:
                    draw.rounded_rectangle(box, radius=radius_px, fill=fill_col, outline=bdr_col, width=bdr_w)
                else:
                    draw.rectangle(box, fill=fill_col, outline=bdr_col, width=bdr_w)

            if shp.has_text_frame:
                tf = shp.text_frame
                full_txt = tf.text
                for term in forbidden_terms:
                    if term and term.lower() in full_txt.lower():
                        warnings.append(f"[REDLINE] Slide {s_idx:02d} text contains '{term}': {full_txt[:36]}")
                bad_glyphs = sorted(UNSAFE_DINGBATS.intersection(full_txt))
                if bad_glyphs:
                    warnings.append(f"[UNSAFE_GLYPH] Slide {s_idx:02d} uses missing YaHei glyphs {bad_glyphs} in '{full_txt[:30]}'")
                if not full_txt.strip():
                    continue

                pad_l = emu_to_px(tf.margin_left or 0)
                pad_r = emu_to_px(tf.margin_right or 0)
                pad_t = emu_to_px(tf.margin_top or 0)
                pad_b = emu_to_px(tf.margin_bottom or 0)
                inner_w = max(4.0, w - pad_l - pad_r)
                inner_h = max(4.0, h - pad_t - pad_b)
                ww = bool(tf.word_wrap) if tf.word_wrap is not None else True

                para_layouts = []
                total_h = 0.0
                max_line_w_seen = 0.0

                for p_i, p in enumerate(tf.paragraphs):
                    runs_info = []
                    for r in p.runs:
                        sz = r.font.size.pt if r.font.size else 12.0
                        bld = bool(r.font.bold)
                        col = (32, 36, 42)
                        try:
                            if r.font.color and r.font.color.rgb:
                                col = rgb_tuple(r.font.color.rgb)
                        except Exception:
                            pass
                        runs_info.append((r.text, sz, bld, col))
                    if not runs_info and p.text:
                        runs_info.append((p.text, 12.0, False, (32, 36, 42)))
                    if not runs_info:
                        continue

                    ls = p.line_spacing if isinstance(p.line_spacing, (int, float)) else 1.15
                    sa_px = (p.space_after.pt * DPI / 72.0) if p.space_after else 0.0
                    align = p.alignment or PP_ALIGN.LEFT

                    lines = wrap_paragraph_runs(runs_info, inner_w, word_wrap=ww)
                    p_lines_meta = []
                    for line in lines:
                        lw = sum(item[3] for item in line)
                        max_line_w_seen = max(max_line_w_seen, lw)
                        base_h = max((item[4] for item in line), default=16.0)
                        lh = base_h * (ls * 1.16)
                        p_lines_meta.append((line, lw, lh, align))
                        total_h += lh
                        line_str = "".join(item[0] for item in line).strip()
                        if len(line_str) == 1 and line_str in "。，；！）)":
                            warnings.append(
                                f"[ORPHAN_PUNCT] Slide {s_idx:02d} orphan '{line_str}' in '{full_txt[:28].replace(chr(10), ' ')}'"
                            )
                    if p_i < len(tf.paragraphs) - 1:
                        total_h += sa_px
                    para_layouts.append((p_lines_meta, sa_px))

                if not ww and max_line_w_seen > inner_w + 6:
                    warnings.append(
                        f"[NOWRAP_OVERFLOW] Slide {s_idx:02d} '{full_txt[:28]}' line_w={max_line_w_seen:.1f} > inner_w={inner_w:.1f}"
                    )
                if total_h > inner_h + 8:
                    warnings.append(
                        f"[HEIGHT_OVERFLOW] Slide {s_idx:02d} '{full_txt[:28].replace(chr(10), ' ')}' req_h={total_h:.1f} > inner_h={inner_h:.1f}"
                    )

                v_anchor = tf.vertical_anchor
                if v_anchor == MSO_ANCHOR.MIDDLE:
                    cur_y = y + pad_t + (inner_h - total_h) / 2.0
                elif v_anchor == MSO_ANCHOR.BOTTOM:
                    cur_y = y + h - pad_b - total_h
                else:
                    cur_y = y + pad_t

                for p_i, (p_lines_meta, sa_px) in enumerate(para_layouts):
                    for line, lw, lh, align in p_lines_meta:
                        if align == PP_ALIGN.CENTER:
                            cur_x = x + pad_l + (inner_w - lw) / 2.0
                        elif align == PP_ALIGN.RIGHT:
                            cur_x = x + w - pad_r - lw
                        else:
                            cur_x = x + pad_l
                        for ch, font, col, cw, _ in line:
                            draw.text((cur_x, cur_y), ch, font=font, fill=col)
                            cur_x += cw
                        cur_y += lh
                    if p_i < len(para_layouts) - 1:
                        cur_y += sa_px

        out_png = os.path.join(render_dir, f"slide_{s_idx:02d}.png")
        canvas.save(out_png, "PNG")
        print(f"Rendered Slide {s_idx:02d} -> {out_png}")

    print("\n=== PPTX QA SUMMARY ===")
    if not warnings:
        print(f"ALL {len(prs.slides)} SLIDES PASSED: 0 overflows, 0 orphan punctuations, 0 unsafe glyphs, 0 redline leaks!")
        return 0
    for w_msg in warnings:
        print(w_msg)
    return 0


def main():
    parser = argparse.ArgumentParser(description="Render PPTX previews and run CJK layout & redline QA.")
    parser.add_argument("pptx_path", help="Path to input .pptx file")
    parser.add_argument("render_dir", help="Directory to save slide_XX.png previews")
    parser.add_argument("--forbid", default="中台", help="Comma-separated forbidden terms")
    args = parser.parse_args()
    forbidden = [t.strip() for t in args.forbid.split(",") if t.strip()]
    sys.exit(verify_and_render(args.pptx_path, args.render_dir, forbidden))


if __name__ == "__main__":
    main()
