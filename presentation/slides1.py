"""Slides 1-7 of the Sentrix deck: title, agenda, problem, overview, architecture, pipeline, capabilities."""
from pptx.enum.shapes import MSO_SHAPE
from pptx.enum.dml import MSO_THEME_COLOR

from deck_lib import (AMBER, BLUE, GREEN, GREY, INK, NAVY, PALE, RED, WHITE, animate, arrow, badge, box, fill_text,
                      group, icon, new_slide, text, transition)

X0, W = 0.45, 12.43
PINK = MSO_THEME_COLOR.ACCENT_5
REPO = "https://github.com/chinthakuntaharini/Sentrix"
COLS3 = [0.45, 4.695, 8.94]          # the template's three-column grid (cards 3.94 wide)
CARD_W = 3.94


def feature_card(slide, x, y, w, h, color, icon_name, heading, body, hsize=17, bsize=14, name=None):
    g = group(slide, name or f"Card {heading}")
    box(g, x, y, w, h, color, alpha=6)
    icon(g, x + 0.3, y + 0.3, 0.62, color, icon_name)
    text(g, x + 1.1, y + 0.3, w - 1.4, 0.62, heading, hsize, True, color, anchor="m")
    text(g, x + 0.3, y + 1.12, w - 0.6, h - 1.3, body, bsize)
    return g


def s_title(prs):
    s = new_slide(prs, "TITLE", notes="Introduce the team and mentors. Sentrix is our capstone: a vehicle "
                  "surveillance and number plate recognition system that runs on one PC at the edge.")
    title_ph, body_ph = list(s.placeholders)
    fill_text(title_ph, "SENTRIX", 54, True, RED, "c", "m")
    fill_text(body_ph, "AI-Powered Vehicle Detection &\nLicense Plate Recognition System", 22, False, INK, "c", "m")
    team = text(s, 2.2, 4.25, 8.9, 0.35, [[("Team:  ", {"bold": True}),
                                          ("Vedanth Raj, Chinthakunta Harini, Sai Rishitha", {})]], 16, align="c")
    mentor = text(s, 2.2, 4.65, 8.9, 0.35, [[("Mentor:  ", {"bold": True}),
                                            ("Prof. Vinayak Mukkawar, Dr. Abhishek Jha", {})]], 16, align="c")
    chips = []
    labels = ["YOLOv8", "ByteTrack", "PaddleOCR", "PyQt6", "AWS", "v2.1.2"]
    for i, label in enumerate(labels):
        chip = box(s, 1.89 + i * 1.61, 5.24, 1.5, 0.42, RED, alpha=10, radius=0.2, name=f"Chip {label}")
        fill_text(chip, label, 14, True, RED, "c", "m")
        chips.append(chip)
    transition(s)
    animate(s, [("auto", [(team, "fade"), (mentor, "fade")] + [(c, "rise") for c in chips], 140)])
    return s


def s_agenda(prs):
    s = new_slide(prs, "CONTENT", "Agenda", "Six parts. In slide show mode each card is a link to its section.")
    items = [("01", "Problem and objectives", "Why plate recognition is hard at a gate", RED),
             ("02", "Solution and architecture", "The edge-first design and its layers", BLUE),
             ("03", "How a plate is read", "From camera frame to one verified result", GREEN),
             ("04", "Results and conclusion", "What we measured and what it shows", RED),
             ("05", "Future scope", "Where the project goes next", BLUE),
             ("06", "Code, paper and pitch", "Repository, manuscript and product case", GREEN)]
    cards = []
    for i, (num, head, desc, color) in enumerate(items):
        x, y = COLS3[i % 3], 1.55 + (i // 3) * 2.5
        g = group(s, f"Agenda {num}")
        bg = box(g, x, y, CARD_W, 2.25, color, alpha=6)
        text(g, x + 0.3, y + 0.25, 1.5, 0.7, num, 36, True, color, anchor="m")
        text(g, x + 0.3, y + 1.05, CARD_W - 0.6, 0.4, head, 18, True, INK)
        text(g, x + 0.3, y + 1.5, CARD_W - 0.6, 0.6, desc, 14, False, GREY)
        cards.append((g, bg))
    tip = text(s, X0, 6.6, W, 0.3, "In slide show mode, click a card to jump to that section", 12, False, GREY,
               "c", italic=True)
    transition(s)
    animate(s, [("auto", [(g, "rise") for g, _bg in cards] + [(tip, "fade")], 120)])
    return s, [bg for _g, bg in cards]


def s_problem(prs):
    s = new_slide(prs, "CONTENT", "Problem and Objectives",
                  "Three problems motivate the project: cloud dependence, blurred video frames, and the variety of "
                  "Indian plates. The four objectives on the right are what we set out to build.")
    rows = [(RED, "cloud", "Cloud ANPR depends on the network",
             "Streaming every camera to a server costs bandwidth and a per-camera fee, and stops when the link does"),
            (AMBER, "camera", "Video frames are blurred",
             "A moving vehicle smears across the frame, so reading a single frame gives a different plate each time"),
            (BLUE, "idcard", "Indian plates are not uniform",
             "Fonts, two-line plates and look-alike characters (O and 0, I and 1, B and 8) cause misreads")]
    left = []
    for i, (color, icon_name, head, body) in enumerate(rows):
        y = 1.55 + i * 1.72
        g = group(s, f"Problem {i + 1}")
        box(g, X0, y, 7.0, 1.52, color, alpha=6)
        icon(g, X0 + 0.3, y + 0.41, 0.7, color, icon_name)
        text(g, X0 + 1.25, y + 0.2, 5.5, 0.4, head, 17, True, color)
        text(g, X0 + 1.25, y + 0.63, 5.5, 0.8, body, 14)
        left.append(g)
    g = group(s, "Objectives")
    box(g, 7.75, 1.55, 5.13, 4.96, NAVY, radius=0.03)
    text(g, 8.1, 1.82, 4.4, 0.35, "OBJECTIVES", 16, True, PINK)
    goals = ["Detect and track vehicles from several cameras in real time on one PC",
             "Publish one verified number plate per vehicle",
             "Work fully offline, with cloud sync as an option",
             "Run on ordinary hardware and use a GPU when one is present"]
    for i, goal in enumerate(goals):
        y = 2.4 + i * 1.0
        badge(g, 8.1, y, 0.46, RED, str(i + 1), 14)
        text(g, 8.75, y - 0.06, 3.85, 0.8, goal, 15, False, WHITE, anchor="m")
    transition(s)
    animate(s, [("auto", [(x, "rise") for x in left], 200), ("click", [(g, "fade")], 0)])
    return s


def s_overview(prs):
    s = new_slide(prs, "CONTENT", "Solution Overview",
                  "One sentence: Sentrix turns ordinary cameras and one PC into a plate-reading security desk. "
                  "The three pillars are edge inference, verified plate reading and optional cloud.")
    top = group(s, "Statement")
    box(top, X0, 1.55, W, 1.8, RED, alpha=6)
    text(top, 0.85, 1.75, 11.6, 0.35, "SENTRIX v2.1", 16, True, RED)
    text(top, 0.85, 2.15, 11.6, 0.75,
         "An edge-first system that follows every vehicle across several cameras and publishes one verified "
         "number plate for each", 20)
    text(top, 0.85, 2.93, 11.6, 0.3, "Runs on one PC, with or without a GPU. Works offline; cloud sync is optional",
         14, False, GREY)
    pillars = [(BLUE, "chip", "EDGE AI INFERENCE",
                "YOLOv8 finds vehicles, ByteTrack follows them, and a trained plate model locates the plate"),
               (GREEN, "check", "VERIFIED PLATE READING",
                "Two OCR engines vote across video frames, then the sharpest snapshot is read again before "
                "anything is published"),
               (AMBER, "cloud", "OPTIONAL AWS CLOUD",
                "DynamoDB history, S3 evidence images, Cognito sign-in and a serverless web dashboard")]
    cards = [feature_card(s, COLS3[i], 3.6, CARD_W, 3.05, c, ic, h, b, hsize=16) for i, (c, ic, h, b) in enumerate(pillars)]
    transition(s)
    animate(s, [("auto", [(top, "fade")] + [(c, "rise") for c in cards], 220)])
    return s


def _band(slide, y, h, color, icon_name, label, name):
    g = group(slide, name)
    box(g, X0, y, W, h, color, alpha=7, radius=0.06)
    icon(g, X0 + 0.2, y + (h - 0.5) / 2, 0.5, color, icon_name)
    text(g, X0 + 0.82, y, 1.15, h, label, 12, True, color, anchor="m")
    return g


def _node(parent, x, y, w, h, color, title, desc=None):
    b = box(parent, x, y, w, h, WHITE, radius=0.12, line=color)
    content = [{"t": title, "size": 13, "bold": True}]
    if desc:
        content.append({"t": desc, "size": 11, "color": GREY})
    fill_text(b, content, 13, False, INK, "c", "m", inset=0.06)
    return b


def s_architecture(prs):
    s = new_slide(prs, "CONTENT", "System Architecture",
                  "Walk down the layers, one click each. Sources feed the edge AI engine; the engine writes to "
                  "local storage; the desktop app, web dashboard and optional AWS cloud read from it. Only the "
                  "last box needs the internet.")
    inner_x, inner_w = 2.5, 10.18

    def down_arrow(parent, y):
        box(parent, inner_x + inner_w / 2 - 0.17, y, 0.34, 0.2, GREY, shape=MSO_SHAPE.DOWN_ARROW)

    b1 = _band(s, 1.42, 0.92, GREY, "camera", "SOURCES", "Layer sources")
    for i, label in enumerate(["USB or built-in webcam", "RTSP IP camera", "Video file", "Phone camera (Iriun)"]):
        _node(b1, inner_x + i * 2.6, 1.62, 2.38, 0.52, GREY, label)

    b2 = _band(s, 2.56, 1.78, RED, "chip", "EDGE AI\nENGINE", "Layer engine")
    down_arrow(b2, 2.35)
    stages = [("Capture", "One thread per camera, newest frame only"),
              ("Schedule", "Shares AI passes among live cameras"),
              ("Detect + track", "YOLOv8n and ByteTrack on the GPU"),
              ("Read plate", "Plate model, PaddleOCR process, EasyOCR"),
              ("Verify", "Votes, snapshot re-read, plate grammar")]
    for i, (title, desc) in enumerate(stages):
        x = inner_x + i * 2.095
        _node(b2, x, 2.8, 1.8, 1.3, RED, title, desc)
        if i:
            arrow(b2, x - 0.275, 3.45, x - 0.02, 3.45, RED)

    b3 = _band(s, 4.56, 0.92, BLUE, "db", "DATA", "Layer data")
    down_arrow(b3, 4.35)
    for i, label in enumerate(["History store (SQLite)", "Evidence snapshots", "Vehicle identity, re-ID",
                               "Site map and speed"]):
        _node(b3, inner_x + i * 2.6, 4.76, 2.38, 0.52, BLUE, label)

    b4 = _band(s, 5.7, 1.08, GREEN, "desktop", "ACCESS", "Layer access")
    down_arrow(b4, 5.49)
    access = [(GREEN, "Desktop app (PyQt6)", "Live grid, detections, events, history"),
              (GREEN, "Web dashboard (PWA)", "Served locally or from AWS Lambda"),
              (AMBER, "AWS cloud (optional)", "DynamoDB, S3, Cognito, API Gateway")]
    for i, (color, title, desc) in enumerate(access):
        _node(b4, inner_x + i * 3.49, 5.88, 3.2, 0.72, color, title, desc)
    transition(s)
    animate(s, [("auto", [(b1, "fade")], 0), ("click", [(b2, "wipe_down")], 0), ("click", [(b3, "wipe_down")], 0),
                ("click", [(b4, "wipe_down")], 0)])
    return s


def s_pipeline(prs):
    s = new_slide(prs, "CONTENT", "How a Plate Is Read",
                  "Seven steps from frame to result. The key idea: we never trust one frame. Readings from several "
                  "frames must agree, and the sharpest snapshot is read again before the plate is published. "
                  "Click once for the three guards.")
    steps = [("Detect", "YOLOv8n finds cars, bikes, buses and trucks"),
             ("Track", "ByteTrack follows each vehicle between frames"),
             ("Locate", "A trained model finds the plate on the vehicle"),
             ("Read", "PaddleOCR and EasyOCR read the plate crop"),
             ("Vote", "Readings from several frames must agree"),
             ("Verify", "The sharpest snapshot is read again, slowly"),
             ("Publish", "One result per vehicle: table, history, cloud")]
    w, gap = 1.55, 0.263
    cards = []
    for i, (title, desc) in enumerate(steps):
        x = X0 + i * (w + gap)
        color = GREEN if i == len(steps) - 1 else BLUE
        g = group(s, f"Step {i + 1} {title}")
        box(g, x, 1.55, w, 2.3, color, alpha=6)
        badge(g, x + (w - 0.56) / 2, 1.72, 0.56, color, str(i + 1), 16)
        text(g, x + 0.1, 2.4, w - 0.2, 0.32, title, 15, True, color, "c")
        text(g, x + 0.12, 2.78, w - 0.24, 1.0, desc, 12, False, INK, "c")
        if i:
            box(g, x - gap + 0.05, 2.58, 0.16, 0.24, GREY, shape=MSO_SHAPE.CHEVRON)
        cards.append(g)
    label = text(s, X0, 4.12, W, 0.3, "GUARDS AGAINST WRONG PLATES", 14, True, RED)
    guards = [(RED, "search", "Too small to read", "Plate crops under 56 x 20 pixels are skipped, not guessed"),
              (AMBER, "crop", "Cut off by the frame",
               "A plate touching the picture edge waits until the vehicle is fully in view"),
              (GREEN, "idcard", "Must be a registration",
               "Indian plate grammar repairs O/0, I/1, B/8 and rejects other text on the vehicle")]
    gcards = [feature_card(s, COLS3[i], 4.5, CARD_W, 2.2, c, ic, h, b, hsize=16)
              for i, (c, ic, h, b) in enumerate(guards)]
    transition(s)
    animate(s, [("auto", [(c, "wipe") for c in cards], 220),
                ("click", [(label, "fade")] + [(c, "rise") for c in gcards], 160)])
    return s


def s_capabilities(prs):
    s = new_slide(prs, "CONTENT", "Key Capabilities",
                  "Six things an operator gets. Mention the live wall and the site map; the rest are on the slide.")
    items = [(RED, "desktop", "Multi-camera wall", "2 x 2, 4 x 4 and 6 x 6 live grids; click a tile to enlarge it"),
             (BLUE, "idcard", "Verified plates", "One plate per vehicle, checked on a sharp snapshot before it is shown"),
             (GREEN, "route", "Cross-camera identity", "The same vehicle is recognised again on the other cameras"),
             (RED, "map", "Site map and speed alarms", "Average speed between checkpoints raises an alarm"),
             (BLUE, "globe", "Web dashboard", "An installable web app, served on site or from AWS Lambda"),
             (GREEN, "shield", "Private by default", "All AI runs on site; sending anything to the cloud is opt-in")]
    cards = [feature_card(s, COLS3[i % 3], 1.55 + (i // 3) * 2.62, CARD_W, 2.4, c, ic, h, b)
             for i, (c, ic, h, b) in enumerate(items)]
    transition(s)
    animate(s, [("auto", [(c, "rise") for c in cards], 130)])
    return s
