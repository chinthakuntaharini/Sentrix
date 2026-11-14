"""Slides 8-16 of the Sentrix deck: results, conclusion, future scope, repository, paper, pitch, team, close."""
import os
import sys

from pptx.chart.data import CategoryChartData
from pptx.enum.chart import XL_CHART_TYPE, XL_LABEL_POSITION
from pptx.util import Inches, Pt

from deck_lib import (AMBER, BLUE, GREEN, GREY, HERE, INK, NAVY, PALE, RED, WHITE, animate, badge, box, fill_text,
                      group, icon, link_to_url, new_slide, text, transition)
from slides1 import CARD_W, COLS3, PINK, REPO, W, X0, feature_card

sys.path.insert(0, os.path.join(HERE, "pylib"))


def _column_chart(slide, x, y, w, h, title, categories, values, colors, number_format="0"):
    data = CategoryChartData()
    data.categories = categories
    data.add_series(title, values)
    frame = slide.shapes.add_chart(XL_CHART_TYPE.COLUMN_CLUSTERED, Inches(x), Inches(y), Inches(w), Inches(h), data)
    frame.name = f"Chart {title}"
    chart = frame.chart
    chart.has_legend = False
    chart.has_title = True
    chart.chart_title.include_in_layout = False
    tf = chart.chart_title.text_frame
    tf.text = title
    run = tf.paragraphs[0].runs[0]
    run.font.size, run.font.bold = Pt(14), True
    run.font.color.theme_color = INK
    plot = chart.plots[0]
    plot.gap_width = 70
    plot.vary_by_categories = False
    for point_index, color in enumerate(colors):
        point = plot.series[0].points[point_index]
        point.format.fill.solid()
        point.format.fill.fore_color.theme_color = color
    plot.has_data_labels = True
    labels = plot.data_labels
    labels.number_format, labels.number_format_is_linked = number_format, False
    labels.position = XL_LABEL_POSITION.OUTSIDE_END
    labels.font.size, labels.font.bold = Pt(14), True
    labels.font.color.theme_color = INK
    chart.value_axis.visible = False
    chart.value_axis.has_major_gridlines = False
    chart.category_axis.tick_labels.font.size = Pt(12)
    chart.category_axis.tick_labels.font.color.theme_color = INK
    chart.category_axis.format.line.color.theme_color = GREY
    return frame


def _stat(slide, x, y, w, h, color, number, label, note, name):
    g = group(slide, name)
    box(g, x, y, w, h, color, alpha=6)
    text(g, x + 0.2, y + 0.12, w - 0.4, 0.75, number, 40, True, color, "c", "m")
    text(g, x + 0.2, y + 0.9, w - 0.4, 0.32, label, 15, False, INK, "c")
    if note:
        text(g, x + 0.2, y + 1.22, w - 0.4, 0.28, note, 12, False, GREY, "c")
    return g


def s_results(prs):
    s = new_slide(prs, "CONTENT", "Results: Real Time on a Laptop GPU",
                  "All of these are our own measurements on an RTX 3050 laptop. The headline: after the pipeline "
                  "fixes the engine does 26 AI passes a second instead of 4 and reads 8 plates on the test clip "
                  "instead of 2. Click to bring in the charts.")
    stats = [(RED, "26", "AI passes per second", "before: 4"),
             (BLUE, "8", "plates read on a 55 s clip", "before: 2"),
             (GREEN, "30 fps", "on screen with 4K video", "before: 2 fps")]
    cards = [_stat(s, COLS3[i], 1.5, CARD_W, 1.62, c, n, l, note, f"Stat {l}") for i, (c, n, l, note) in enumerate(stats)]
    left = _column_chart(s, X0, 3.3, 6.06, 3.05, "AI passes per second",
                         ["Before", "After (GPU)", "After (CPU only)"], [4.1, 26.3, 9.7], [GREY, RED, AMBER], "0.0")
    right = _column_chart(s, X0 + 6.37, 3.3, 6.06, 3.05, "Plates read on the 55 s test clip",
                          ["Before", "After (GPU)", "After (CPU only)"], [2, 8, 6], [GREY, BLUE, AMBER])
    note = text(s, X0, 6.42, W, 0.3,
                "Measured on an RTX 3050 laptop, November 2026: 55 s campus clip (848 x 478) through the engine; "
                "4K traffic clip in the desktop app", 12, False, GREY, "c", italic=True)
    transition(s)
    animate(s, [("auto", [(c, "rise") for c in cards], 180),
                ("click", [(left, "wipe_up"), (right, "wipe_up"), (note, "fade")], 250)])
    return s


def s_engineering(prs):
    s = new_slide(prs, "CONTENT", "What Made It Real Time",
                  "Each row is a bottleneck we found by profiling, with the measurement before and after the fix. "
                  "The lesson: the model was never the slow part; how the work was scheduled was.")
    cols = [(X0, 4.2, "Bottleneck found by profiling"), (X0 + 4.2, 1.95, "Before"), (X0 + 6.15, 1.95, "After"),
            (X0 + 8.1, 4.33, "Fix")]
    header = group(s, "Table header")
    box(header, X0, 1.5, W, 0.5, RED, radius=0.08)
    for x, w, label in cols:
        text(header, x + 0.2, 1.5, w - 0.3, 0.5, label, 14, True, WHITE, anchor="m")
    rows = [("OCR ran inside the video loop", "21.7 s freeze", "< 0.02 s", "Moved to analysis threads"),
            ("Plate reader shared the app's process", "209 ms a read", "59 ms", "Runs in its own worker process"),
            ("Detection waited behind busy threads", "5,753 ms a pass", "21 ms", "0.5 ms interpreter switch interval"),
            ("Detections table rebuilt on every update", "557 ms", "5 ms", "One row is updated at a time"),
            ("An offline camera throttled the live one", "4 passes / s", "25 passes / s", "AI budget shared by live cameras")]
    groups = []
    for i, (problem, before, after, fix) in enumerate(rows):
        y = 2.08 + i * 0.9
        g = group(s, f"Row {i + 1}")
        box(g, X0, y, W, 0.82, PALE if i % 2 == 0 else WHITE, radius=0.08, line=PALE)
        text(g, cols[0][0] + 0.2, y, cols[0][1] - 0.3, 0.82, problem, 15, True, INK, anchor="m")
        text(g, cols[1][0] + 0.2, y, cols[1][1] - 0.3, 0.82, before, 15, True, RED, anchor="m")
        text(g, cols[2][0] + 0.2, y, cols[2][1] - 0.3, 0.82, after, 15, True, GREEN, anchor="m")
        text(g, cols[3][0] + 0.2, y, cols[3][1] - 0.3, 0.82, fix, 14, False, INK, anchor="m")
        groups.append(g)
    transition(s)
    animate(s, [("auto", [(header, "fade")] + [(g, "wipe") for g in groups], 320)])
    return s


def s_conclusion(prs):
    s = new_slide(prs, "CONTENT", "Conclusion",
                  "Four takeaways, then the one-sentence conclusion at the bottom. Be ready for the question "
                  "'how accurate is it?': we publish only plates that two readings agree on.")
    items = [(RED, "bolt", "Real time on ordinary hardware",
              "30 fps video and 12 to 26 AI passes a second on a laptop GPU; still usable without one"),
             (BLUE, "check", "One verified plate per vehicle",
              "Video voting plus a snapshot re-read; unreadable views are skipped instead of guessed"),
             (GREEN, "shield", "Edge first, cloud optional",
              "Everything runs offline on site; AWS adds sync, backup and a web dashboard"),
             (AMBER, "vial", "Tested and repeatable",
              "338 automated tests, a one-click installer and measured before-and-after results")]
    cards = []
    for i, (c, ic, h, b) in enumerate(items):
        cards.append(feature_card(s, X0 + (i % 2) * 6.37, 1.55 + (i // 2) * 2.02, 6.06, 1.82, c, ic, h, b))
    strip = group(s, "Conclusion strip")
    box(strip, X0, 5.62, W, 1.1, NAVY, radius=0.09)
    text(strip, 0.85, 5.78, 11.6, 0.3, "IN ONE SENTENCE", 14, True, PINK)
    text(strip, 0.85, 6.1, 11.6, 0.5,
         "Reliable multi-camera number plate recognition can run on a single PC at the edge", 20, False, WHITE)
    transition(s)
    animate(s, [("auto", [(c, "rise") for c in cards], 180), ("click", [(strip, "fade")], 0)])
    return s


def s_future(prs):
    s = new_slide(prs, "CONTENT", "Future Scope",
                  "Three horizons, one click each. 'Next' is what we would do with one more semester; 'Later' is "
                  "the research direction from the paper.")
    horizons = [(RED, "NEXT", "Prove and widen accuracy",
                 [("vial", "A labelled test set and accuracy benchmark across day, night and distance"),
                  ("moon", "Low-light and two-wheeler plates"),
                  ("bolt", "A GPU build of the plate reader for faster reads")]),
                (BLUE, "THEN", "Make it a product",
                 [("lock", "Separate cloud data for each customer"),
                  ("download", "A signed installer with automatic updates"),
                  ("box", "A low-cost edge box (Jetson or mini PC)")]),
                (GREEN, "LATER", "Go beyond plates",
                 [("gauge", "Violation analytics: speed, wrong way, no helmet"),
                  ("route", "Cooperative tracking between sites (V2X)"),
                  ("chart", "Anomaly detection on traffic patterns")])]
    groups = []
    for i, (color, tag, head, items) in enumerate(horizons):
        x = COLS3[i]
        g = group(s, f"Horizon {tag}")
        box(g, x, 1.5, CARD_W, 5.2, color, alpha=6)
        pill = box(g, x + 0.3, 1.75, 1.15, 0.4, color, radius=0.5)
        fill_text(pill, tag, 13, True, WHITE, "c", "m")
        text(g, x + 0.3, 2.3, CARD_W - 0.6, 0.4, head, 18, True, color)
        for k, (icon_name, line) in enumerate(items):
            y = 2.95 + k * 1.22
            icon(g, x + 0.3, y + 0.08, 0.5, color, icon_name)
            text(g, x + 1.0, y, CARD_W - 1.3, 1.0, line, 14, False, INK, anchor="m")
        groups.append(g)
    transition(s)
    animate(s, [("auto", [(groups[0], "rise")], 0), ("click", [(groups[1], "rise")], 0),
                ("click", [(groups[2], "rise")], 0)])
    return s


def s_github(prs):
    import qrcode
    s = new_slide(prs, "CONTENT", "Code Repository",
                  "The whole project is open on GitHub. Scan the code or click the button. The quick start at the "
                  "bottom is all a new machine needs.")
    qr_path = os.path.join(HERE, "repo_qr.png")
    qr = qrcode.QRCode(border=2, box_size=12, error_correction=qrcode.constants.ERROR_CORRECT_M)
    qr.add_data(REPO)
    qr.make(fit=True)
    qr.make_image(fill_color="#1A1A2E", back_color="white").save(qr_path)

    left = group(s, "Repository card")
    box(left, X0, 1.5, 4.4, 5.2, BLUE, alpha=6)
    pic = left.shapes.add_picture(qr_path, Inches(X0 + 0.85), Inches(1.78), Inches(2.7), Inches(2.7))
    pic.name = "Repository QR code"
    text(left, X0 + 0.2, 4.58, 4.0, 0.3, "Scan to open the repository", 14, False, GREY, "c")
    text(left, X0 + 0.2, 4.95, 4.0, 0.6, [[("github.com/chinthakuntaharini/Sentrix", {"link": REPO})]], 14, True,
         BLUE, "c")
    button = box(s, X0 + 0.85, 5.75, 2.7, 0.6, RED, radius=0.5, name="Open on GitHub button")
    fill_text(button, "Open on GitHub", 15, True, WHITE, "c", "m")
    link_to_url(button, REPO)

    right = group(s, "Repository contents")
    text(right, 5.2, 1.5, 7.6, 0.35, "WHAT IS IN THE REPOSITORY", 14, True, RED)
    rows = [("cogs", RED, "multicam/, detection/, ocr/", "The AI engine: detection, tracking, plate reading"),
            ("desktop", BLUE, "desktop/", "The PyQt6 desktop application"),
            ("globe", GREEN, "web/", "Web dashboard and the AWS Lambda handler"),
            ("vial", AMBER, "tests/", "338 automated tests"),
            ("download", RED, "Install_Sentrix.bat", "One-click Windows installer that picks the GPU build"),
            ("book", BLUE, "paper/, docs/", "Research manuscript and the AWS setup guide")]
    for i, (icon_name, color, path, desc) in enumerate(rows):
        y = 1.98 + i * 0.62
        icon(right, 5.2, y, 0.46, color, icon_name)
        text(right, 5.85, y, 2.75, 0.46, path, 14, True, INK, anchor="m")
        text(right, 8.6, y, 4.25, 0.46, desc, 14, False, INK, anchor="m")
    strip = group(s, "Quick start")
    box(strip, 5.15, 5.82, 7.73, 0.88, NAVY, radius=0.1)
    text(strip, 5.45, 5.9, 7.2, 0.28, "QUICK START", 12, True, PINK)
    cmd = text(strip, 5.45, 6.2, 7.2, 0.4, "git clone  >  run Install_Sentrix.bat  >  run Sentrix.bat", 15, True, WHITE)
    for run in cmd.text_frame.paragraphs[0].runs:
        run.font.name = "Courier New"
    transition(s)
    animate(s, [("auto", [(left, "fade"), (button, "rise"), (right, "wipe"), (strip, "fade")], 250)])
    return s


def s_paper(prs):
    s = new_slide(prs, "CONTENT", "Research Paper",
                  "The manuscript is written in the IEEE Transactions format and is ready to submit. The four "
                  "numbers on the right are the ones reported in the manuscript.")
    left = group(s, "Paper card")
    box(left, X0, 1.5, 7.45, 5.2, RED, alpha=6)
    icon(left, X0 + 0.3, 1.78, 0.62, RED, "grad")
    text(left, X0 + 1.1, 1.78, 6.0, 0.62, "MANUSCRIPT", 16, True, RED, anchor="m")
    text(left, X0 + 0.3, 2.6, 6.85, 1.2,
         "Sentrix: A Decoupled Multi-Camera Edge Architecture for Real-Time Vehicle Surveillance, "
         "Re-Identification, and Topological Speed Enforcement", 18, True, INK)
    text(left, X0 + 0.3, 3.95, 6.85, 0.6,
         "P. V. V. Raj, Chinthakunta Harini, Korivi Sai Rishitha, Vinayak Mukkavar and Abhishek Jha", 14)
    facts = [("Format", "IEEE Transactions journal template, 7 pages"),
             ("Status", "Manuscript complete; submission package in paper/"),
             ("Affiliation", "STME, SVKM's NMIMS University, Hyderabad")]
    for i, (label, value) in enumerate(facts):
        y = 4.7 + i * 0.42
        text(left, X0 + 0.3, y, 1.35, 0.36, label, 14, True, RED)
        text(left, X0 + 1.65, y, 5.5, 0.36, value, 14)
    text(left, X0 + 0.3, 6.08, 6.85, 0.5,
         "Keywords: edge intelligence, licence plate recognition, multi-camera tracking, re-identification",
         12, False, GREY, italic=True)
    stats = [(RED, "2,159", "vehicles observed", "campus and NH-44 trial"),
             (BLUE, "91.8%", "plate recognition accuracy", None),
             (GREEN, "39 ms", "per frame, end to end", None),
             (AMBER, "36", "camera streams at once", None)]
    cards = []
    for i, (c, n, l, note) in enumerate(stats):
        cards.append(_stat(s, 8.2 + (i % 2) * 2.4, 1.5 + (i // 2) * 2.3, 2.28, 2.1, c, n, l, note, f"Paper stat {l}"))
    for card in cards:                                   # narrower than the result stats: smaller figure
        for shape in card.shapes:
            if shape.has_text_frame and shape.text_frame.paragraphs[0].runs:
                run = shape.text_frame.paragraphs[0].runs[0]
                if run.font.size == Pt(40):
                    run.font.size = Pt(30)
                elif run.font.size == Pt(15):
                    run.font.size = Pt(14)
    note = text(s, 8.2, 6.2, 4.68, 0.4, "Figures as reported in the manuscript", 12, False, GREY, "c", italic=True)
    transition(s)
    animate(s, [("auto", [(left, "fade")], 0), ("click", [(c, "rise") for c in cards] + [(note, "fade")], 160)])
    return s


def s_pitch(prs):
    s = new_slide(prs, "CONTENT", "The Pitch",
                  "For a product or funding audience. The need, the product, the customer; then why we win and "
                  "what we are asking for.")
    top = [(RED, "warn", "The need",
            "Gates, campuses and parking sites still log vehicles by hand, or pay per camera for cloud ANPR"),
           (BLUE, "box", "The product",
            "Software that turns the cameras a site already has, plus one PC, into a plate-reading security desk"),
           (GREEN, "users", "The customers",
            "Campuses, gated communities, parking operators and logistics yards")]
    cards = [feature_card(s, COLS3[i], 1.5, CARD_W, 2.5, c, ic, h, b) for i, (c, ic, h, b) in enumerate(top)]
    why = group(s, "Why Sentrix")
    box(why, X0, 4.25, 6.06, 2.45, AMBER, alpha=6)
    icon(why, X0 + 0.3, 4.5, 0.62, AMBER, "flag")
    text(why, X0 + 1.1, 4.5, 4.6, 0.62, "Why Sentrix wins", 17, True, AMBER, anchor="m")
    text(why, X0 + 0.3, 5.3, 5.46, 1.3,
         [{"t": "Works offline; data stays on site", "bullet": True, "after": 4},
          {"t": "No per-camera cloud fee", "bullet": True, "after": 4},
          {"t": "One-click install on an ordinary PC", "bullet": True}], 14)
    ask = group(s, "Model and ask")
    box(ask, X0 + 6.37, 4.25, 6.06, 2.45, NAVY, radius=0.045)
    text(ask, X0 + 6.72, 4.5, 5.4, 0.3, "MODEL", 14, True, PINK)
    text(ask, X0 + 6.72, 4.82, 5.4, 0.6, "A licence per site with support; an optional cloud dashboard subscription",
         15, False, WHITE)
    text(ask, X0 + 6.72, 5.55, 5.4, 0.3, "THE ASK", 14, True, PINK)
    text(ask, X0 + 6.72, 5.87, 5.4, 0.6, "Pilot sites and mentorship to take v2.1 from campus trial to field use",
         15, False, WHITE)
    transition(s)
    animate(s, [("auto", [(c, "rise") for c in cards], 180), ("click", [(why, "fade"), (ask, "fade")], 250)])
    return s


def s_team(prs):
    s = new_slide(prs, "CONTENT", "Team and Mentors", "Who did what, and thanks to our mentors.")
    people = [(RED, "VR", "VEDANTH RAJ", "Performance optimization and AWS integration"),
              (BLUE, "CH", "CHINTHAKUNTA HARINI", "Project creator and lead developer"),
              (GREEN, "SR", "SAI RISHITHA", "Development contributor")]
    cards = []
    for i, (color, initials, name, role) in enumerate(people):
        x = COLS3[i]
        g = group(s, f"Member {name}")
        box(g, x, 1.5, CARD_W, 2.95, color, alpha=6)
        badge(g, x + (CARD_W - 1.0) / 2, 1.8, 1.0, color, initials, 24)
        text(g, x + 0.2, 3.02, CARD_W - 0.4, 0.4, name, 16, True, color, "c")
        text(g, x + 0.3, 3.45, CARD_W - 0.6, 0.8, role, 14, False, INK, "c")
        cards.append(g)
    mentors = group(s, "Mentors")
    box(mentors, X0, 4.7, 6.06, 2.0, PALE)
    icon(mentors, X0 + 0.3, 4.95, 0.62, GREY, "grad")
    text(mentors, X0 + 1.1, 4.95, 4.6, 0.62, "MENTORS", 16, True, INK, anchor="m")
    text(mentors, X0 + 0.3, 5.75, 5.46, 0.8, "Prof. Vinayak Mukkawar\nDr. Abhishek Jha", 16)
    status = group(s, "Status")
    box(status, X0 + 6.37, 4.7, 6.06, 2.0, NAVY, radius=0.045)
    text(status, X0 + 6.72, 4.95, 5.4, 0.3, "CURRENT STATUS", 14, True, PINK)
    text(status, X0 + 6.72, 5.3, 5.4, 0.45, "v2.1.2, tested on campus", 20, False, WHITE)
    text(status, X0 + 6.72, 5.85, 5.4, 0.6, "338 automated tests passing; one-click installer; runs with or "
         "without a GPU", 14, False, WHITE)
    transition(s)
    animate(s, [("auto", [(c, "rise") for c in cards] + [(mentors, "fade"), (status, "fade")], 180)])
    return s


def s_thanks(prs):
    s = new_slide(prs, "CLOSING", notes="Close and invite questions. The link at the bottom opens the repository.")
    title_ph, body_ph = list(s.placeholders)
    fill_text(title_ph, "Thank You", 48, True, RED, "c", "m")
    fill_text(body_ph, "SENTRIX", 24, True, INK, "c", "m")
    a = text(s, 1.5, 4.65, 10.3, 0.4, "AI-Powered Vehicle Detection & License Plate Recognition System", 18, False,
             GREY, "c")
    b = text(s, 1.5, 5.25, 10.3, 0.7,
             ["Vedanth Raj, Chinthakunta Harini, Sai Rishitha", "Mentor: Prof. Vinayak Mukkawar, Dr. Abhishek Jha"],
             15, False, INK, "c")
    c = text(s, 1.5, 6.1, 10.3, 0.35, "Questions are welcome", 15, False, GREY, "c", italic=True)
    d = text(s, 1.5, 6.55, 10.3, 0.35, [[("github.com/chinthakuntaharini/Sentrix", {"link": REPO})]], 14, True, BLUE,
             "c")
    transition(s)
    animate(s, [("auto", [(a, "fade"), (b, "fade"), (c, "fade"), (d, "rise")], 220)])
    return s
