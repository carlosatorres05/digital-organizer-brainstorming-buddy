"""La voz de the owner en sus borradores; la referencia de estilo no acredita hechos.

Referencia: captura que the owner compartió en «Revisar publicación LinkedIn».
Solo se reproducen fragmentos visibles de su publicación, sin consultar LinkedIn.
"""
from __future__ import annotations

import json


LINKEDIN_REFERENCE = {
    "es": (
        "Hoy terminé la certificación Industrial Networking Essentials de Cisco Networking Academy, "
        "en colaboración con Rockwell Automation.\n\n"
        "Fue una certificación que sí me retó y que me ayudó a entender mejor cómo se conectan las redes industriales "
        "con la automatización, la segmentación de red, VLANs, direccionamiento IP y varios fundamentos importantes de IT/OT."
    ),
    "en": (
        "Today I completed the Industrial Networking Essentials certification from Cisco Networking Academy, "
        "in collaboration with Rockwell Automation.\n\n"
        "This certification really challenged me and helped me better understand how industrial networking connects "
        "with automation, network segmentation, VLANs, IP addressing, and key IT/OT fundamentals."
    ),
}


def draft_voice(kind):
    """Return writing instructions, never a source of professional achievements."""
    if kind != "linkedin_post":
        return (
            "Language: English only. Keep a natural, clear, modest professional voice, with specific facts rather than "
            "corporate slogans or inflated claims. Follow the requested format: a cover letter remains a letter and CV "
            "points remain concise bullets. Do not add a Spanish translation to these formats."
        )
    return (
        "Language and order: write the COMPLETE post in English first, then its COMPLETE Spanish version, separated "
        "by a blank line. Both versions must communicate the same facts, team attribution, uncertainty and tone. "
        "Use natural Spanish as {{owner}} writes it, and natural English rather than a stiff word-for-word translation. "
        "Do not return a single language only or alternate languages sentence by sentence.\n"
        "Voice: first person, approachable, thoughtful and modest. Use short connected paragraphs, not a CV opening, "
        "a technical inventory, a long bullet list or bureaucratic parenthetical disclaimers. Start with the selected "
        "project or experience; explain what happened, a few relevant technical details, what {{owner}} learned and why "
        "it mattered to him. Mention learning or feelings only when supported by the profile; do not invent them to "
        "fill this structure. A brief thank-you or closing is optional. Do not copy a catchphrase into every post. "
        "Keep ordinary technical terms without drowning the reader in acronyms.\n"
        "Relevance and evidence: focus on the chosen project, not every degree, qualification and project in the profile. "
        "Only introduce education if it helps this post. Preserve team credit with 'trabajamos'/'we' where appropriate. "
        "If {{owner}}'s exact individual contribution is unknown, describe the verified team work and omit the personal "
        "claim; do not invent a sentence about his individual responsibilities just to insert a placeholder. Any "
        "essential missing fact still requires the existing [confirm: ...] marker. Never remove uncertainty to sound "
        "more polished.\n"
        "Connections and time: use at most one documented learning transfer from an earlier project if it makes this "
        "story clearer. Never infer causality from shared technologies or names. When no real connection is recorded, "
        "keep the post focused as it is. Follow the supplied publication timing cue: last weekend only for the exact "
        "verified previous weekend; recently only within 14 days. For older or unknown dates use neutral wording, "
        "without 'two years ago' or an unnecessary date placeholder. A chat date or the style sample's Today/Hoy is "
        "not the event date. Preserve the same dates and uncertainty in both languages.\n"
        "Length: at most 2,800 characters for BOTH languages combined; shorten both fairly without losing key facts. "
        "Return plain draft text, without commentary, Markdown headings, bullet lists or hashtag spam.\n"
        "Style reference ONLY, not factual evidence: the following excerpts are from {{owner}}'s own post. Use their "
        "rhythm, clarity and personal tone. Do NOT transfer their institutions, certification, technologies or claims "
        "to a new post. Facts must come exclusively from the profile/project supplied for this task.\n"
        + json.dumps(LINKEDIN_REFERENCE, ensure_ascii=False)
    )
