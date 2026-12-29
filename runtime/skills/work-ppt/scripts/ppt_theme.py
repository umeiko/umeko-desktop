"""
Executive Engineering PPTX Component Library (work-ppt)
16:9 Widescreen (13.333" x 7.500") native editable python-pptx helpers + high-DPI image framing.
"""
import os
from PIL import Image, ImageOps, ImageDraw
from pptx import Presentation
from pptx.util import Inches, Pt
from pptx.dml.color import RGBColor
from pptx.enum.text import PP_ALIGN, MSO_ANCHOR
from pptx.enum.shapes import MSO_SHAPE
from pptx.oxml.ns import qn
from pptx.oxml import parse_xml

SKILL_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_COVER_BG = os.path.join(SKILL_ROOT, "resources", "flight.png")

# ==============================================================================
# Business presentation palette
# ==============================================================================
BRAND_RED       = RGBColor(0xB5, 0x1C, 0x2A)  # Deep crimson
BRAND_RED_DARK  = RGBColor(0x8F, 0x12, 0x1E)
BRAND_RED_SOFT  = RGBColor(0xFC, 0xF1, 0xF2)
BRAND_RED_BDR   = RGBColor(0xF0, 0xC2, 0xC7)

DARK_PANEL   = RGBColor(0x20, 0x24, 0x2A)  # Executive Deep Ink
DARK_CARD    = RGBColor(0x2A, 0x30, 0x38)
DARK_BORDER  = RGBColor(0x3D, 0x45, 0x52)

BG_LIGHT     = RGBColor(0xF6, 0xF7, 0xF9)  # Subtle Off-White Canvas (makes white cards pop)
CARD_WHITE   = RGBColor(0xFF, 0xFF, 0xFF)
CARD_SUBTLE  = RGBColor(0xF8, 0xFA, 0xFC)
BORDER_LIGHT = RGBColor(0xE2, 0xE6, 0xEE)

TEXT_MAIN    = RGBColor(0x20, 0x24, 0x2A)
TEXT_BODY    = RGBColor(0x4E, 0x56, 0x61)
TEXT_MUTED   = RGBColor(0x69, 0x70, 0x78)
TEXT_WHITE   = RGBColor(0xFF, 0xFF, 0xFF)
TEXT_SILVER  = RGBColor(0xD0, 0xD6, 0xDE)

GREEN_MAIN   = RGBColor(0x00, 0x8A, 0x4E)  # Production Rollout / Zero-Recurrence / Pass
GREEN_SOFT   = RGBColor(0xE8, 0xF8, 0xF0)
GREEN_BDR    = RGBColor(0xB2, 0xE5, 0xCC)

BLUE_MAIN    = RGBColor(0x16, 0x5D, 0xFF)  # Service Architecture / GPU & CPU Engineering
BLUE_SOFT    = RGBColor(0xEA, 0xF2, 0xFF)
BLUE_BDR     = RGBColor(0xBD, 0xD4, 0xFF)

AMBER_MAIN   = RGBColor(0xC8, 0x5A, 0x00)  # Efficiency Leap / Hardcore Milestone
AMBER_SOFT   = RGBColor(0xFF, 0xF4, 0xE5)
AMBER_BDR    = RGBColor(0xFF, 0xD8, 0xA8)

FONT_CN = "Microsoft YaHei"


# ==============================================================================
# Presentation Initialization & Lock-Safe Saving
# ==============================================================================
def create_widescreen_prs():
    prs = Presentation()
    prs.slide_width = Inches(13.333333)
    prs.slide_height = Inches(7.500)
    return prs, prs.slide_layouts[6]


def safe_save_pptx(prs, target_path):
    """Saves PPTX cleanly; if target_path is locked by an open viewer, auto-increments _v2/_v3."""
    os.makedirs(os.path.dirname(os.path.abspath(target_path)), exist_ok=True)
    try:
        prs.save(target_path)
        return target_path
    except PermissionError:
        base, ext = os.path.splitext(target_path)
        for v in range(2, 20):
            cand = f"{base}_v{v}{ext}"
            try:
                prs.save(cand)
                return cand
            except PermissionError:
                continue
        raise


# ==============================================================================
# CJK Typography & Native Vector Primitives
# ==============================================================================
def set_run_font(run, size_pt, bold=False, color=TEXT_MAIN, font_name=FONT_CN):
    """Sets Latin, East Asian (a:ea), and Complex Script (a:cs) fonts to prevent SimSun fallback."""
    run.font.name = font_name
    run.font.size = Pt(size_pt)
    run.font.bold = bold
    run.font.color.rgb = color
    rPr = run._r.get_or_add_rPr()
    for tag in ("a:ea", "a:cs"):
        el = rPr.find(qn(tag))
        if el is None:
            el = parse_xml(f'<{tag} xmlns:a="http://schemas.openxmlformats.org/drawingml/2006/main" typeface="{font_name}"/>')
            rPr.append(el)
        else:
            el.set("typeface", font_name)


def set_slide_bg(slide, color):
    fill = slide.background.fill
    fill.solid()
    fill.fore_color.rgb = color


def add_rect(slide, x, y, w, h, fill_color=CARD_WHITE, border_color=None, border_pt=0.75, rounded=False, radius_adj=0.04):
    shape_type = MSO_SHAPE.ROUNDED_RECTANGLE if rounded else MSO_SHAPE.RECTANGLE
    shp = slide.shapes.add_shape(shape_type, Inches(x), Inches(y), Inches(w), Inches(h))
    if rounded and len(shp.adjustments) > 0:
        shp.adjustments[0] = radius_adj
    if fill_color is not None:
        shp.fill.solid()
        shp.fill.fore_color.rgb = fill_color
    else:
        shp.fill.background()
    if border_color is not None:
        shp.line.color.rgb = border_color
        shp.line.width = Pt(border_pt)
    else:
        shp.line.fill.background()
    shp.shadow.inherit = False
    return shp


def add_arrow_right(slide, x, y, w, h, fill_color=BRAND_RED):
    """Native vector right-arrow connector (use instead of Unicode ▶/➔ dingbats)."""
    shp = slide.shapes.add_shape(MSO_SHAPE.RIGHT_ARROW, Inches(x), Inches(y), Inches(w), Inches(h))
    shp.fill.solid()
    shp.fill.fore_color.rgb = fill_color
    shp.line.fill.background()
    shp.shadow.inherit = False
    return shp


def add_textbox(slide, x, y, w, h, text="", size_pt=12, bold=False, color=TEXT_MAIN,
                align=PP_ALIGN.LEFT, valign=MSO_ANCHOR.TOP, line_spacing=1.25,
                pad_l=0.04, pad_r=0.04, pad_t=0.02, pad_b=0.02):
    tb = slide.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h))
    tf = tb.text_frame
    tf.word_wrap = True
    tf.vertical_anchor = valign
    tf.margin_left = Inches(pad_l)
    tf.margin_right = Inches(pad_r)
    tf.margin_top = Inches(pad_t)
    tf.margin_bottom = Inches(pad_b)
    if text:
        p = tf.paragraphs[0]
        p.alignment = align
        if line_spacing is not None:
            p.line_spacing = line_spacing
        r = p.add_run()
        r.text = text
        set_run_font(r, size_pt, bold=bold, color=color)
    return tb


def add_rich_paragraphs(tb, items, line_spacing=1.26, space_after_pt=5):
    """
    items: list of {"runs": [(text, size_pt, bold, rgb_color), ...], "line_spacing": 1.26, "space_after": 5}
    """
    tf = tb.text_frame
    for idx, item in enumerate(items):
        p = tf.paragraphs[0] if idx == 0 else tf.add_paragraph()
        p.alignment = item.get("align", PP_ALIGN.LEFT)
        ls = item.get("line_spacing", line_spacing)
        if ls is not None:
            p.line_spacing = ls
        p.space_after = Pt(item.get("space_after", space_after_pt))
        for txt, sz, bld, col in item["runs"]:
            r = p.add_run()
            r.text = txt
            set_run_font(r, sz, bold=bld, color=col)


def add_pill(slide, x, y, w, h, text, bg_color=BRAND_RED_SOFT, text_color=BRAND_RED, border_color=None, size_pt=10, bold=True):
    shp = add_rect(slide, x, y, w, h, fill_color=bg_color, border_color=border_color, border_pt=0.75, rounded=True, radius_adj=0.48)
    tf = shp.text_frame
    tf.word_wrap = False
    tf.vertical_anchor = MSO_ANCHOR.MIDDLE
    tf.margin_left = Inches(0.08)
    tf.margin_right = Inches(0.08)
    tf.margin_top = Inches(0.01)
    tf.margin_bottom = Inches(0.01)
    p = tf.paragraphs[0]
    p.alignment = PP_ALIGN.CENTER
    r = p.add_run()
    r.text = text
    set_run_font(r, size_pt, bold=bold, color=text_color)
    return shp


def add_header_and_footer(slide, part_tag, title_text, page_num, footer_info, right_badge=None):
    """
    Collision-free report slide frame:
    - Top 0.055" crimson bar
    - Upper navigation row (y=0.21..0.53): Left PART pill + optional Right KPI badge
    - Dedicated full-width Main Title row (y=0.58..1.08, w=12.20")
    - Content safe zone: y=1.28..6.88
    - Bottom footer row (y=7.03..7.38): Left personal/org breadcrumb + Right 2-digit page number
    """
    set_slide_bg(slide, BG_LIGHT)
    add_rect(slide, 0, 0, 13.333, 0.055, fill_color=BRAND_RED)
    pill_w = max(1.90, len(part_tag) * 0.145 + 0.36)
    add_pill(slide, 0.55, 0.22, pill_w, 0.30, part_tag, bg_color=BRAND_RED_SOFT, text_color=BRAND_RED, border_color=BRAND_RED_BDR, size_pt=9.5, bold=True)
    if right_badge:
        b_txt, b_bg, b_fg, b_bdr = right_badge
        bw = max(2.50, min(3.70, len(b_txt) * 0.148 + 0.36))
        add_pill(slide, 12.783 - bw, 0.21, bw, 0.32, b_txt, bg_color=b_bg, text_color=b_fg, border_color=b_bdr, size_pt=9.4, bold=True)
    add_textbox(slide, 0.55, 0.58, 12.20, 0.50, title_text, size_pt=19.8, bold=True, color=TEXT_MAIN, valign=MSO_ANCHOR.MIDDLE, pad_l=0)
    add_rect(slide, 0.55, 1.15, 12.233, 0.014, fill_color=BORDER_LIGHT)
    add_rect(slide, 0.55, 7.03, 12.233, 0.012, fill_color=BORDER_LIGHT)
    add_textbox(slide, 0.55, 7.08, 9.90, 0.30, footer_info, size_pt=11.0, bold=False, color=TEXT_MUTED, valign=MSO_ANCHOR.MIDDLE, pad_l=0)
    add_textbox(slide, 11.40, 7.08, 1.38, 0.30, f"{page_num:02d}", size_pt=12.5, bold=False, color=TEXT_MUTED, align=PP_ALIGN.RIGHT, valign=MSO_ANCHOR.MIDDLE, pad_r=0)


def add_cover_or_end_slide(prs, blank_layout, dept_line1, dept_line2, main_line1, main_line2,
                                  presenter_name, bottom_subtitle, main_sz=52.5, cover_bg_path=None):
    bg_img = cover_bg_path or DEFAULT_COVER_BG
    # Leave the right-hand illustration clear. Prefer two short editable lines.
    def line_size(size, *lines):
        if cover_bg_path:
            return size
        longest = max(sum(0.65 if c.isascii() else 1 for c in line) for line in lines)
        return min(size, 325 / max(1, longest))

    main_sz = line_size(main_sz, main_line1, main_line2)
    dept_sz = line_size(18.75, dept_line1, dept_line2)
    s = prs.slides.add_slide(blank_layout)
    set_slide_bg(s, CARD_WHITE)
    if os.path.exists(bg_img):
        s.shapes.add_picture(bg_img, Inches(0), Inches(0), width=Inches(13.333333), height=Inches(7.5))

    tb1 = add_textbox(s, 0.750, 0.792, 4.8 if not cover_bg_path else 6.875, 1.050, pad_l=0, pad_r=0, pad_t=0, pad_b=0)
    add_rich_paragraphs(tb1, [
        {"runs": [(dept_line1, dept_sz, True, BRAND_RED)], "line_spacing": None, "space_after": 0},
        {"runs": [(dept_line2, dept_sz, True, BRAND_RED)], "line_spacing": None, "space_after": 0},
    ])

    tb2 = add_textbox(s, 0.750, 2.229, 4.8 if not cover_bg_path else 7.200, 2.180, pad_l=0, pad_r=0, pad_t=0, pad_b=0)
    add_rich_paragraphs(tb2, [
        {"runs": [(main_line1, main_sz, True, TEXT_MAIN)], "line_spacing": None, "space_after": 0},
        {"runs": [(main_line2, main_sz, True, TEXT_MAIN)], "line_spacing": None, "space_after": 0},
    ])

    tb3 = add_textbox(s, 0.792, 4.646, 4.688, 0.680, pad_l=0, pad_r=0, pad_t=0, pad_b=0)
    add_rich_paragraphs(tb3, [
        {"runs": [(presenter_name, line_size(27.0, presenter_name), True, TEXT_MAIN)], "line_spacing": None, "space_after": 0},
    ])

    tb4 = add_textbox(s, 0.792, 5.448, 4.75 if not cover_bg_path else 7.600, 0.520, pad_l=0, pad_r=0, pad_t=0, pad_b=0)
    add_rich_paragraphs(tb4, [
        {"runs": [(bottom_subtitle, line_size(17.5, bottom_subtitle), False, TEXT_MUTED)], "line_spacing": None, "space_after": 0},
    ])
    return s


def set_notes(slide, notes_text):
    slide.notes_slide.notes_text_frame.text = notes_text


# ==============================================================================
# High-DPI Anti-Aliased Image Processing Helpers
# ==============================================================================
def prepare_rounded_photo_fit(src_path, out_path, target_w_px, target_h_px, centering=(0.5, 0.5),
                              radius=16, bg_rgb=(255, 255, 255), border_rgba=(220, 224, 232, 255)):
    """Smart center-crop for real-world photos, matching exact target container aspect ratio."""
    im = Image.open(src_path)
    if im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info):
        rgba = im.convert("RGBA")
        wbg = Image.new("RGBA", rgba.size, bg_rgb + (255,))
        wbg.alpha_composite(rgba)
        im = wbg.convert("RGB")
    else:
        im = im.convert("RGB")

    fitted = ImageOps.fit(im, (target_w_px, target_h_px), method=Image.Resampling.LANCZOS, centering=centering)
    scale = 4
    mask = Image.new("L", (target_w_px * scale, target_h_px * scale), 0)
    ImageDraw.Draw(mask).rounded_rectangle(
        (0, 0, target_w_px * scale - 1, target_h_px * scale - 1), radius=radius * scale, fill=255
    )
    mask = mask.resize((target_w_px, target_h_px), Image.Resampling.LANCZOS)

    bg = Image.new("RGB", (target_w_px, target_h_px), bg_rgb)
    bg.paste(fitted, (0, 0), mask)

    if border_rgba:
        bimg = Image.new("RGBA", (target_w_px * scale, target_h_px * scale), (0, 0, 0, 0))
        ImageDraw.Draw(bimg).rounded_rectangle(
            (2, 2, target_w_px * scale - 3, target_h_px * scale - 3),
            radius=radius * scale, outline=border_rgba, width=4
        )
        bg_rgba = bg.convert("RGBA")
        bg_rgba.alpha_composite(bimg.resize((target_w_px, target_h_px), Image.Resampling.LANCZOS))
        bg = bg_rgba.convert("RGB")

    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    bg.save(out_path, "PNG", optimize=True)
    return out_path


def prepare_rounded_ui_contain(src_path, out_path, target_w_px, target_h_px, radius=16, pad_rgb=(248, 250, 252)):
    """Letterbox-pad for software UI screenshots so 100% of interface borders & buttons stay intact."""
    im = Image.open(src_path).convert("RGB")
    contained = ImageOps.pad(im, (target_w_px, target_h_px), method=Image.Resampling.LANCZOS, color=pad_rgb)
    scale = 4
    mask = Image.new("L", (target_w_px * scale, target_h_px * scale), 0)
    ImageDraw.Draw(mask).rounded_rectangle(
        (0, 0, target_w_px * scale - 1, target_h_px * scale - 1), radius=radius * scale, fill=255
    )
    mask = mask.resize((target_w_px, target_h_px), Image.Resampling.LANCZOS)

    bg = Image.new("RGB", (target_w_px, target_h_px), (255, 255, 255))
    bg.paste(contained, (0, 0), mask)

    bimg = Image.new("RGBA", (target_w_px * scale, target_h_px * scale), (0, 0, 0, 0))
    ImageDraw.Draw(bimg).rounded_rectangle(
        (2, 2, target_w_px * scale - 3, target_h_px * scale - 3),
        radius=radius * scale, outline=(220, 224, 232, 255), width=4
    )
    bg_rgba = bg.convert("RGBA")
    bg_rgba.alpha_composite(bimg.resize((target_w_px, target_h_px), Image.Resampling.LANCZOS))
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    bg_rgba.convert("RGB").save(out_path, "PNG", optimize=True)
    return out_path
