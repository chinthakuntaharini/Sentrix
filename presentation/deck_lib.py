"""Helpers for building the Sentrix deck on the NMIMS capstone template (python-pptx)."""
import os
from lxml import etree
from pptx.util import Inches, Pt
from pptx.enum.shapes import MSO_SHAPE, MSO_CONNECTOR
from pptx.enum.text import PP_ALIGN, MSO_ANCHOR
from pptx.enum.dml import MSO_THEME_COLOR
from pptx.oxml.ns import qn

HERE = os.path.dirname(os.path.abspath(__file__))
ICONS = os.path.join(HERE, "icons")

RED, BLUE, GREEN, AMBER = (MSO_THEME_COLOR.ACCENT_1, MSO_THEME_COLOR.ACCENT_2,
                           MSO_THEME_COLOR.ACCENT_3, MSO_THEME_COLOR.ACCENT_4)
GREY = MSO_THEME_COLOR.ACCENT_6
INK, NAVY, WHITE, PALE = (MSO_THEME_COLOR.TEXT_1, MSO_THEME_COLOR.TEXT_2,
                          MSO_THEME_COLOR.BACKGROUND_1, MSO_THEME_COLOR.BACKGROUND_2)
NS_P = "http://schemas.openxmlformats.org/presentationml/2006/main"
ALIGN = {"l": PP_ALIGN.LEFT, "c": PP_ALIGN.CENTER, "r": PP_ALIGN.RIGHT}
ANCHOR = {"t": MSO_ANCHOR.TOP, "m": MSO_ANCHOR.MIDDLE, "b": MSO_ANCHOR.BOTTOM}


def _alpha(shape, percent):
    """Make a shape's solid scheme fill translucent (the template's cards are 6% tints)."""
    clr = shape._element.spPr.find(qn("a:solidFill"))[0]
    for old in clr.findall(qn("a:alpha")):
        clr.remove(old)
    etree.SubElement(clr, qn("a:alpha")).set("val", str(int(percent * 1000)))


def box(parent, x, y, w, h, color, alpha=None, radius=0.045, shape=MSO_SHAPE.ROUNDED_RECTANGLE, name=None,
        line=None):
    s = parent.shapes.add_shape(shape, Inches(x), Inches(y), Inches(w), Inches(h))
    if shape == MSO_SHAPE.ROUNDED_RECTANGLE:
        s.adjustments[0] = radius
    s.fill.solid()
    s.fill.fore_color.theme_color = color
    if alpha is not None:
        _alpha(s, alpha)
    if line is None:
        s.line.fill.background()
    else:
        s.line.color.theme_color = line
        s.line.width = Pt(1)
    s.shadow.inherit = False
    if name:
        s.name = name
    return s


def _para(tf, first, item, size, bold, color, align, italic):
    p = tf.paragraphs[0] if first else tf.add_paragraph()
    opts = {"size": size, "bold": bold, "color": color, "italic": italic, "bullet": False, "after": 0, "link": None}
    runs = item
    if isinstance(item, dict):
        opts.update({k: v for k, v in item.items() if k != "t"})
        runs = item["t"]
    if isinstance(runs, str):
        runs = [(runs, {})]
    if align:
        p.alignment = ALIGN[align]
    if opts["after"]:
        p.space_after = Pt(opts["after"])
    if opts["bullet"]:
        ppr = p._p.get_or_add_pPr()
        ppr.set("marL", "228600")
        ppr.set("indent", "-228600")
        etree.SubElement(ppr, qn("a:buFont")).set("typeface", "Arial")
        etree.SubElement(ppr, qn("a:buChar")).set("char", "•")
    for run_text, ropts in runs:
        o = dict(opts)
        o.update(ropts)
        r = p.add_run()
        r.text = run_text
        r.font.size = Pt(o["size"])
        r.font.bold = bool(o["bold"])
        r.font.italic = bool(o["italic"])
        r.font.color.theme_color = o["color"]
        if o.get("link"):
            r.hyperlink.address = o["link"]
    return p


def fill_text(shape, content, size=16, bold=False, color=INK, align=None, anchor="t", italic=False, inset=0.0):
    tf = shape.text_frame
    tf.word_wrap = True
    for side in ("margin_left", "margin_right", "margin_top", "margin_bottom"):
        setattr(tf, side, Inches(inset))
    tf.vertical_anchor = ANCHOR[anchor]
    items = content if isinstance(content, list) else [content]
    for i, item in enumerate(items):
        _para(tf, i == 0, item, size, bold, color, align, italic)
    return shape


def text(parent, x, y, w, h, content, size=16, bold=False, color=INK, align=None, anchor="t", italic=False,
         name=None):
    tb = parent.shapes.add_textbox(Inches(x), Inches(y), Inches(w), Inches(h))
    if name:
        tb.name = name
    return fill_text(tb, content, size, bold, color, align, anchor, italic)


def icon(parent, x, y, d, color, name, scale=0.5):
    """An icon in a solid coloured circle (the template's motif)."""
    circle = box(parent, x, y, d, d, color, shape=MSO_SHAPE.OVAL, name=f"{name} circle")
    size = d * scale
    pic = parent.shapes.add_picture(os.path.join(ICONS, f"{name}.png"), Inches(x + (d - size) / 2),
                                    Inches(y + (d - size) / 2), Inches(size), Inches(size))
    pic.name = f"{name} icon"
    return circle


def badge(parent, x, y, d, color, label, size=16):
    circle = box(parent, x, y, d, d, color, shape=MSO_SHAPE.OVAL, name=f"Badge {label}")
    fill_text(circle, label, size, True, WHITE, "c", "m")
    return circle


def group(slide, name):
    g = slide.shapes.add_group_shape()
    g.name = name
    return g


def arrow(parent, x1, y1, x2, y2, color=GREY, width=1.75):
    c = parent.shapes.add_connector(MSO_CONNECTOR.STRAIGHT, Inches(x1), Inches(y1), Inches(x2), Inches(y2))
    c.line.color.theme_color = color
    c.line.width = Pt(width)
    ln = c._element.spPr.find(qn("a:ln"))
    etree.SubElement(ln, qn("a:tailEnd")).set("type", "triangle")
    return c


def link_to_slide(shape, slide):
    shape.click_action.target_slide = slide


def link_to_url(shape, url):
    shape.click_action.hyperlink.address = url


# ---------------------------------------------------------------------------
# Transitions and animations (python-pptx has no API for either)
# ---------------------------------------------------------------------------

def transition(slide, kind="fade"):
    inner = {"fade": "<p:fade/>", "push": '<p:push dir="l"/>', "wipe": '<p:wipe dir="r"/>'}[kind]
    el = etree.fromstring(f'<p:transition xmlns:p="{NS_P}" spd="med">{inner}</p:transition>')
    slide._element.find(qn("p:clrMapOvr")).addnext(el)


class _Ids:
    def __init__(self):
        self.n = 0

    def __call__(self):
        self.n += 1
        return self.n


def _effect(ids, spid, kind, node, delay, dur=450):
    vis = (f'<p:set><p:cBhvr><p:cTn id="{ids()}" dur="1" fill="hold"><p:stCondLst><p:cond delay="0"/></p:stCondLst>'
           f'</p:cTn><p:tgtEl><p:spTgt spid="{spid}"/></p:tgtEl><p:attrNameLst><p:attrName>style.visibility'
           f'</p:attrName></p:attrNameLst></p:cBhvr><p:to><p:strVal val="visible"/></p:to></p:set>')

    def fx(filt):
        return (f'<p:animEffect transition="in" filter="{filt}"><p:cBhvr><p:cTn id="{ids()}" dur="{dur}"/>'
                f'<p:tgtEl><p:spTgt spid="{spid}"/></p:tgtEl></p:cBhvr></p:animEffect>')

    def move(attr, start):
        return (f'<p:anim calcmode="lin" valueType="num"><p:cBhvr><p:cTn id="{ids()}" dur="{dur}" decel="100000"/>'
                f'<p:tgtEl><p:spTgt spid="{spid}"/></p:tgtEl><p:attrNameLst><p:attrName>{attr}</p:attrName>'
                f'</p:attrNameLst></p:cBhvr><p:tavLst><p:tav tm="0"><p:val><p:strVal val="{start}"/></p:val></p:tav>'
                f'<p:tav tm="100000"><p:val><p:strVal val="#{attr}"/></p:val></p:tav></p:tavLst></p:anim>')

    if kind == "fade":
        preset, subtype, body = 10, 0, fx("fade")
    elif kind == "wipe":            # from the left
        preset, subtype, body = 22, 8, fx("wipe(left)")
    elif kind == "wipe_down":       # from the top
        preset, subtype, body = 22, 1, fx("wipe(up)")
    elif kind == "wipe_up":         # from the bottom (bars growing)
        preset, subtype, body = 22, 4, fx("wipe(down)")
    else:                           # "rise": fade in while floating up
        preset, subtype = 47, 0
        body = fx("fade") + move("ppt_x", "#ppt_x") + move("ppt_y", "#ppt_y+.08")
    return (f'<p:par><p:cTn id="{ids()}" presetID="{preset}" presetClass="entr" presetSubtype="{subtype}" '
            f'fill="hold" nodeType="{node}"><p:stCondLst><p:cond delay="{delay}"/></p:stCondLst>'
            f'<p:childTnLst>{vis}{body}</p:childTnLst></p:cTn></p:par>')


def animate(slide, steps):
    """Entrance animations.

    steps: list of (trigger, [(shape, effect), ...], stagger_ms). trigger is "auto" (plays when
    the slide appears; only honoured for the first step) or "click". Shapes in a step appear
    one after another, stagger_ms apart.
    """
    ids = _Ids()
    root, seq = ids(), ids()
    pars = []
    for index, (trigger, shapes, stagger) in enumerate(steps):
        auto = trigger == "auto" and index == 0
        outer, inner = ids(), ids()
        effects = []
        for k, (shape, kind) in enumerate(shapes):
            node = ("afterEffect" if auto else "clickEffect") if k == 0 else "withEffect"
            effects.append(_effect(ids, shape.shape_id, kind, node, k * stagger))
        cond = '<p:cond delay="indefinite"/>'
        if auto:
            cond += f'<p:cond evt="onBegin" delay="0"><p:tn val="{seq}"/></p:cond>'
        pars.append(f'<p:par><p:cTn id="{outer}" fill="hold"><p:stCondLst>{cond}</p:stCondLst><p:childTnLst>'
                    f'<p:par><p:cTn id="{inner}" fill="hold"><p:stCondLst><p:cond delay="0"/></p:stCondLst>'
                    f'<p:childTnLst>{"".join(effects)}</p:childTnLst></p:cTn></p:par></p:childTnLst></p:cTn></p:par>')
    xml = (f'<p:timing xmlns:p="{NS_P}"><p:tnLst><p:par><p:cTn id="{root}" dur="indefinite" restart="never" '
           f'nodeType="tmRoot"><p:childTnLst><p:seq concurrent="1" nextAc="seek"><p:cTn id="{seq}" dur="indefinite" '
           f'nodeType="mainSeq"><p:childTnLst>{"".join(pars)}</p:childTnLst></p:cTn><p:prevCondLst>'
           f'<p:cond evt="onPrev" delay="0"><p:tgtEl><p:sldTgt/></p:tgtEl></p:cond></p:prevCondLst><p:nextCondLst>'
           f'<p:cond evt="onNext" delay="0"><p:tgtEl><p:sldTgt/></p:tgtEl></p:cond></p:nextCondLst></p:seq>'
           f'</p:childTnLst></p:cTn></p:par></p:tnLst></p:timing>')
    slide._element.append(etree.fromstring(xml))


def drop_all_slides(prs):
    lst = prs.slides._sldIdLst
    for sld_id in list(lst):
        prs.part.drop_rel(sld_id.rId)
        lst.remove(sld_id)


def new_slide(prs, layout, title=None, notes=None):
    slide = prs.slides.add_slide(next(l for l in prs.slide_layouts if l.name == layout))
    if title is not None:
        if slide.shapes.title is not None:
            slide.shapes.title.text = title
        else:
            for sh in slide.shapes:
                if sh.is_placeholder and "title" in sh.name.lower():
                    sh.text = title
                    break
    if notes:
        slide.notes_slide.notes_text_frame.text = notes
    return slide
