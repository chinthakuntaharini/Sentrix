"""Build the Sentrix capstone deck from the NMIMS template.

usage: python build_deck.py OUTPUT.pptx
"""
import os
import sys

from pptx import Presentation

import slides1 as a
import slides2 as b
from deck_lib import GREY, HERE, PALE, box, drop_all_slides, fill_text, link_to_slide

out = sys.argv[1] if len(sys.argv) > 1 else os.path.join(HERE, "Sentrix_Capstone_Presentation.pptx")
prs = Presentation(os.path.join(HERE, "template.pptx"))
drop_all_slides(prs)

title = a.s_title(prs)
agenda, agenda_cards = a.s_agenda(prs)
problem = a.s_problem(prs)
overview = a.s_overview(prs)
architecture = a.s_architecture(prs)
pipeline = a.s_pipeline(prs)
capabilities = a.s_capabilities(prs)
results = b.s_results(prs)
engineering = b.s_engineering(prs)
conclusion = b.s_conclusion(prs)
future = b.s_future(prs)
github = b.s_github(prs)
paper = b.s_paper(prs)
pitch = b.s_pitch(prs)
team = b.s_team(prs)
thanks = b.s_thanks(prs)

# Agenda cards jump to the first slide of their section.
for card, target in zip(agenda_cards, [problem, overview, pipeline, results, future, github]):
    link_to_slide(card, target)

# Every content slide gets a small button back to the agenda.
for slide in (problem, overview, architecture, pipeline, capabilities, results, engineering, conclusion, future,
              github, paper, pitch, team):
    pill = box(slide, 11.68, 6.9, 1.2, 0.3, PALE, radius=0.5, name="Back to agenda")
    fill_text(pill, "Agenda", 11, True, GREY, "c", "m")
    link_to_slide(pill, agenda)

prs.core_properties.title = "Sentrix: AI-Powered Vehicle Detection and License Plate Recognition"
prs.core_properties.author = "Vedanth Raj, Chinthakunta Harini, Sai Rishitha"
prs.save(out)
print("saved", out, "slides:", len(prs.slides))
