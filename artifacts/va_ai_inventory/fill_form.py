# /// script
# requires-python = ">=3.13"
# dependencies = ["python-docx>=1.2.0"]
# ///
# ruff: noqa: E501  # Form response prose is intentionally kept as continuous text.
"""Fill the VA 2026 AI Use Case Intake Form for Recovery Navigator.

The script makes localized edits to the supplied template: response prompts are
replaced with drafted answers, selected list items are marked, and later
sections remain blank because the selected lifecycle stage is pre-deployment.
"""

from __future__ import annotations

import argparse
from copy import deepcopy
from pathlib import Path

from docx import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Inches, Pt, RGBColor
from docx.text.paragraph import Paragraph

DEFAULT_OUTPUT = (
    Path(__file__).resolve().parent
    / "2026 VA AI Use Case Intake Form_Recovery Navigator_DRAFT.docx"
)

NAVY = RGBColor(0x00, 0x4B, 0x76)
ACCENT = RGBColor(0x00, 0x71, 0xBC)
REVIEW = RGBColor(0x9C, 0x2F, 0x00)
RESPONSE_FILL = "EAF3F8"
REVIEW_FILL = "FFF2CC"


def find_paragraph(document: Document, starts_with: str) -> Paragraph:
    matches = [p for p in document.paragraphs if p.text.strip().startswith(starts_with)]
    if len(matches) != 1:
        raise RuntimeError(
            f"Expected one paragraph starting with {starts_with!r}, found {len(matches)}"
        )
    return matches[0]


def paragraph_index(document: Document, target: Paragraph) -> int:
    return next(i for i, paragraph in enumerate(document.paragraphs) if paragraph._p is target._p)


def find_after(
    document: Document,
    anchor: Paragraph,
    *,
    starts_with: str | None = None,
    exact_text: str | None = None,
) -> Paragraph:
    if (starts_with is None) == (exact_text is None):
        raise ValueError("Provide exactly one of starts_with or exact_text")
    for paragraph in document.paragraphs[paragraph_index(document, anchor) + 1 :]:
        text = paragraph.text.strip()
        if starts_with is not None and text.startswith(starts_with):
            return paragraph
        if exact_text is not None and text == exact_text:
            return paragraph
    sought = starts_with if starts_with is not None else exact_text
    raise RuntimeError(f"Could not find {sought!r} after {anchor.text[:40]!r}")


def clear_content(paragraph: Paragraph) -> None:
    for child in list(paragraph._p):
        if child.tag != qn("w:pPr"):
            paragraph._p.remove(child)


def shade_paragraph(paragraph: Paragraph, fill: str) -> None:
    p_pr = paragraph._p.get_or_add_pPr()
    shading = p_pr.find(qn("w:shd"))
    if shading is None:
        shading = OxmlElement("w:shd")
        p_pr.append(shading)
    shading.set(qn("w:fill"), fill)

    borders = p_pr.find(qn("w:pBdr"))
    if borders is None:
        borders = OxmlElement("w:pBdr")
        p_pr.append(borders)
    left = borders.find(qn("w:left"))
    if left is None:
        left = OxmlElement("w:left")
        borders.append(left)
    left.set(qn("w:val"), "single")
    left.set(qn("w:sz"), "16")
    left.set(qn("w:space"), "8")
    left.set(qn("w:color"), "0071BC")


def set_response(
    paragraph: Paragraph,
    value: str,
    *,
    label: str = "Draft response: ",
    needs_review: bool = False,
) -> None:
    clear_content(paragraph)
    paragraph.style = "Normal"
    paragraph.alignment = WD_ALIGN_PARAGRAPH.LEFT
    fmt = paragraph.paragraph_format
    fmt.left_indent = Inches(0.35)
    fmt.right_indent = Inches(0.10)
    fmt.space_before = Pt(3)
    fmt.space_after = Pt(8)
    fmt.line_spacing = 1.08
    shade_paragraph(paragraph, REVIEW_FILL if needs_review else RESPONSE_FILL)

    label_run = paragraph.add_run(label)
    label_run.bold = True
    label_run.font.name = "Arial"
    label_run.font.size = Pt(10)
    label_run.font.color.rgb = REVIEW if needs_review else NAVY

    value_run = paragraph.add_run(value)
    value_run.font.name = "Arial"
    value_run.font.size = Pt(10)
    value_run.font.color.rgb = RGBColor(0x11, 0x11, 0x11)


def insert_after(paragraph: Paragraph, text: str) -> Paragraph:
    new_element = deepcopy(paragraph._p)
    for child in list(new_element):
        if child.tag != qn("w:pPr"):
            new_element.remove(child)
    paragraph._p.addnext(new_element)
    new_paragraph = Paragraph(new_element, paragraph._parent)
    set_response(new_paragraph, text)
    return new_paragraph


def mark_selected(document: Document, exact_text: str) -> None:
    matches = [p for p in document.paragraphs if p.text.strip() == exact_text]
    if len(matches) != 1:
        raise RuntimeError(f"Expected one option {exact_text!r}, found {len(matches)}")
    run = matches[0].add_run("  [SELECTED]")
    run.bold = True
    run.font.name = "Arial"
    run.font.size = Pt(9)
    run.font.color.rgb = ACCENT


def mark_selected_after(document: Document, anchor: Paragraph, exact_text: str) -> None:
    paragraph = find_after(document, anchor, exact_text=exact_text)
    run = paragraph.add_run("  [SELECTED]")
    run.bold = True
    run.font.name = "Arial"
    run.font.size = Pt(9)
    run.font.color.rgb = ACCENT


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="Path to the blank VA intake form DOCX")
    parser.add_argument(
        "--output",
        type=Path,
        default=DEFAULT_OUTPUT,
        help=f"Output DOCX path (default: {DEFAULT_OUTPUT})",
    )
    return parser.parse_args()


def main() -> None:
    args = parse_args()
    document = Document(args.source)

    # Section 2: Use Case Identifiers
    q1 = find_paragraph(document, "Select the appropriate VA Administration")
    set_response(
        find_after(document, q1, starts_with="Response Options"),
        "VHA: Veterans Health Administration. Assumed from the VA Palo Alto clinician use case; confirm before submission.",
        needs_review=True,
    )
    mark_selected(document, "VHA: Veterans Health Administration")

    q2 = find_paragraph(document, "Within VHA, please select the VISN")
    set_response(
        find_after(document, q2, starts_with="Response Options"),
        "VISN 21. Assumed because the project is designed for the VA Palo Alto catchment; confirm before submission.",
        needs_review=True,
    )
    mark_selected(document, "VISN 21")

    q3 = find_paragraph(document, "Provide a name for your AI Use Case")
    set_response(find_after(document, q3, starts_with="Response Options"), "Recovery Navigator")

    q4 = find_paragraph(document, "Who is the primary contact")
    q4_response = find_after(document, q4, starts_with="Response Options")
    set_response(
        q4_response,
        "OWNER INPUT REQUIRED - enter the VA email address of the person accountable for the use case and its risks.",
        label="Required owner input: ",
        needs_review=True,
    )

    q5 = find_paragraph(document, "Are there additional contacts")
    set_response(
        find_after(document, q5, starts_with="Response Options"),
        "None identified in the project materials; add any program, clinical, privacy, security, or technical contacts who should receive inventory communications.",
        needs_review=True,
    )

    q6 = find_paragraph(document, "Should this AI Use Case be withheld")
    response_options = find_after(document, q6, starts_with="Response Options")
    set_response(
        response_options,
        "No. The current design uses public county resource data and is suitable for public description.",
    )
    mark_selected_after(document, q6, "No")

    q7 = find_paragraph(document, "Select the most appropriate current stage")
    q7_response = find_after(document, q7, starts_with="Response Options")
    set_response(
        q7_response,
        "Pre-deployment - the repository contains a working development build, but no production deployment configuration or authorization evidence.",
        needs_review=True,
    )

    # Section 3: Use Case Summary
    q8_note = find_paragraph(document, "For detailed examples to inform your selection")
    insert_after(q8_note, "Health & Medical")
    mark_selected(document, "Health & Medical")

    free_text_responses = {
        "What problem is the AI intended to solve?": (
            "Clinicians and social workers coordinating addiction care for Veterans in Santa Clara County must consult separate public provider-directory and capacity sources whose dates and meanings differ. Current admission acceptance, intake hours, and VA Community Care participation are often unknown, and reported capacity can be mistaken for guaranteed availability. Recovery Navigator ingests and normalizes the County's public sources into an attributed, dated resource index and adds natural-language, tool-based search that clearly surfaces evidence, staleness, conflicts, and unknown facts."
        ),
        "What are the expected benefits and positive outcomes": (
            "Expected benefits are faster identification of relevant substance-use treatment resources; clearer visibility into source dates, reported capacity, and unresolved operational facts; less manual cross-checking; and more consistent referral coordination. The design should reduce the risk of overclaiming availability by preserving source attribution and displaying explicit caveats. It may support more timely connections to care, but it does not itself determine treatment, eligibility, or admission."
        ),
        "Describe the outputs of the AI system": (
            "The AI produces concise natural-language responses to clinician resource queries and invokes structured tools to search the imported resource index or retrieve an evidence timeline. The interface presents matching resource cards with names, service types, locations, contact details, source dates and links, Drug Medi-Cal panel status, reported capacity, verification state, and explicit unknown/conflicting fields. When requested, it can record a clinician note or flag resources for a future verification queue; it does not perform outreach."
        ),
        "Describe how the output of the AI system(s)": (
            "Outputs are advisory decision support. Clinicians and social workers use them to identify candidate resources and decide what to verify or contact next. A human reviews the dated evidence and remains responsible for referral, treatment, eligibility, and admission decisions. The system does not diagnose, recommend patient-specific treatment, rank Veterans, approve benefits, guarantee capacity, or autonomously contact providers. Veterans and providers may be indirectly affected through the subsequent human-led referral workflow."
        ),
    }
    for question_start, answer in free_text_responses.items():
        question = find_paragraph(document, question_start)
        response = find_after(document, question, starts_with="Response Options")
        set_response(response, answer)

    q13 = find_paragraph(document, "Do you own or manage a commercial off-the-shelf")
    q13_response = find_after(document, q13, starts_with="Response Options")
    set_response(
        q13_response,
        "No - Recovery Navigator is a custom-developed application. It calls a commercial OpenAI API, but the use case is not an off-the-shelf end-user product such as Copilot.",
        needs_review=True,
    )
    # This is the second plain "No" option in the form; identify it by local range.
    q13_no = find_after(document, q13, exact_text="No")
    for run in q13_no.runs:
        run.text = run.text.rstrip()
    selected = q13_no.add_run("  [SELECTED]")
    selected.bold = True
    selected.font.name = "Arial"
    selected.font.size = Pt(9)
    selected.font.color.rgb = ACCENT

    q14 = find_paragraph(document, "Select the AI Use Case type")
    q14_response = find_after(document, q14, starts_with="Response Options")
    set_response(
        q14_response,
        "Not applicable - Q13 is No, so the form directs the respondent to Question 17.",
    )

    q15 = find_paragraph(document, "Specify the Commercial-Off-the-Shelf")
    set_response(
        find_after(document, q15, starts_with="Response Options"), "Not applicable - Q13 is No."
    )

    q16 = find_paragraph(document, "Provide an estimate of the number of licenses")
    set_response(
        find_after(document, q16, starts_with="Response Options"), "Not applicable - Q13 is No."
    )

    q17 = find_paragraph(document, "Select the classification of AI technology")
    set_response(
        find_after(document, q17, starts_with="Response Options"),
        "Generative AI - the system uses a large language model to generate grounded text responses and select structured resource-search tools.",
    )
    mark_selected(
        document,
        "Generative AI: AI that generates new or synthetic content (e.g., images, videos, audio, text, code).",
    )

    q18 = find_paragraph(document, "Other: Use this category only")
    set_response(
        find_after(document, q18, starts_with="Response Options"),
        "Not applicable - Generative AI was selected for Question 17.",
    )

    stop_note = find_paragraph(document, "(IF PRE-DEPLOYMENT, STOP HERE")
    insert_after(
        stop_note,
        "Sections 4 and 5 are intentionally left uncompleted in accordance with the form's instruction for pre-deployment use cases.",
    )

    properties = document.core_properties
    properties.title = "2026 VA AI Use Case Intake Form - Recovery Navigator (Draft)"
    properties.subject = "Draft inventory submission based on the Recovery Navigator repository"
    properties.comments = "Drafted from repository evidence. Yellow response blocks require owner confirmation or input."

    args.output.parent.mkdir(parents=True, exist_ok=True)
    document.save(args.output)
    print(args.output)


if __name__ == "__main__":
    main()
