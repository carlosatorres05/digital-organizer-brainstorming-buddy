"""Small, local message edits; never summarize or infer which ideas matter.

Only ASCII spaces in plain prose and a narrow introductory filler pattern are
removed. Markdown structure, literal material and ambiguous wording stay intact.
Character counts are Python string lengths, not token estimates.
"""
from __future__ import annotations

import re

MAX_CHARACTERS = 100_000
_FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})")
_STRUCTURE = re.compile(r"^ {0,3}(?:>|#{1,6}(?: |$)|[-+*] +|\d{1,9}[.)] +|(?:[-*_] *){3,}$|(?:=+|-+) *$|[<!])")
_HTML_CODE = re.compile(r"<(pre|code|script|style|textarea)\b", re.IGNORECASE)
_URL = re.compile(r"(?:https?://|ftp://|www\.|mailto:)[^\s<>\"`]+", re.IGNORECASE)
_INTRO = re.compile(r"(bueno|o +sea|pues|a +ver) *, +", re.IGNORECASE)
_QUOTES = {'"': '"', "'": "'", "“": "”", "‘": "’", "«": "»"}


def _protect(text):
    """Protect whole Markdown lines/blocks, then inline literal spans."""
    protected = [False] * len(text)

    def mark(start, end):
        protected[start:end] = [True] * (end - start)

    fence, html, blockquote, offset = None, None, False, 0
    for line in text.splitlines(keepends=True):
        body = line.rstrip("\r\n")
        if not body.strip():
            blockquote = False
        opening = _FENCE.match(body)
        if fence is not None:
            mark(offset, offset + len(line))
            if re.fullmatch(r" {0,3}" + re.escape(fence[0]) + "{" + str(fence[1]) + r",} *", body):
                fence = None
        elif html is not None:
            mark(offset, offset + len(line))
            if re.search(r"</" + html + r"\s*>", body, re.IGNORECASE):
                html = None
        elif opening:
            mark(offset, offset + len(line))
            fence = (opening[1][0], len(opening[1]))
        elif blockquote or re.match(r"^ {0,3}>", body):
            # Markdown permits paragraph continuations without another >.
            mark(offset, offset + len(line))
            blockquote = True
        elif ("\t" in body or body.startswith("    ") or
              (offset and body.startswith(" ")) or _STRUCTURE.match(body) or
              "|" in body or "[" in body or "]" in body):
            mark(offset, offset + len(line))
            tag = _HTML_CODE.search(body)
            if tag and not re.search(r"</" + tag[1] + r"\s*>", body, re.IGNORECASE):
                html = tag[1]
        offset += len(line)

    index = 0
    while index < len(text):
        if protected[index]:
            index += 1
            continue
        tag = _HTML_CODE.match(text, index)
        if tag:
            closing = re.compile(r"</" + tag[1] + r"\s*>", re.IGNORECASE).search(text, tag.end())
            stop = closing.end() if closing else len(text)
            mark(index, stop)
            index = stop
            continue
        url = _URL.match(text, index)
        if url:
            mark(index, url.end())
            index = url.end()
            continue
        char = text[index]
        if char == "`":
            end = index + 1
            while end < len(text) and text[end] == "`":
                end += 1
            closing = re.compile(r"(?<!`)`{" + str(end - index) + r"}(?!`)").search(text, end)
            stop = closing.end() if closing else len(text)
            mark(index, stop)
            index = stop
            continue
        if char in _QUOTES:
            # Apostrophes inside words are ordinary prose, not quote openers.
            if char == "'" and index and text[index - 1].isalnum():
                index += 1
                continue
            closing = index + 1
            while True:
                closing = text.find(_QUOTES[char], closing)
                if closing < 0:
                    stop = len(text)
                    break
                backslashes, previous = 0, closing - 1
                while previous >= 0 and text[previous] == "\\":
                    backslashes += 1
                    previous -= 1
                if backslashes % 2 == 0:
                    stop = closing + 1
                    break
                closing += 1
            mark(index, stop)
            index = stop
            continue
        index += 1
    return protected


def _spaces(text):
    if text and not text.strip(" "):
        return "", True, False
    protected = _protect(text)
    removed, trimmed, repeated, offset = set(), False, False, 0
    for line in text.splitlines(keepends=True):
        body = line.rstrip("\r\n")
        for run in re.finditer(r" +", body):
            start, end = offset + run.start(), offset + run.end()
            if any(protected[start:end]):
                continue
            if start == 0 or end == len(text):
                removed.update(range(start, end))
                trimmed = True
            elif run.start() == 0 or run.end() == len(body):
                # Preserve indentation, line endings and Markdown hard breaks.
                continue
            elif (body[run.start() - 1].isdigit() and body[run.end()].isdigit()) or body[run.start() - 1] == "\\":
                continue
            elif end - start > 1:
                removed.update(range(start + 1, end))
                repeated = True
        offset += len(line)
    return "".join(char for index, char in enumerate(text) if index not in removed), trimmed, repeated


def _introduction(text):
    end, phrases = 0, []
    while match := _INTRO.match(text, end):
        phrases.append(re.sub(r" +", " ", match[1].lower()))
        end = match.end()
    # A lone Bueno/Pues/O sea may express a judgement, a name or a transition.
    # Repetition may be emphasis. Both cases remain untouched.
    if (not phrases or len(phrases) != len(set(phrases)) or
            (len(phrases) == 1 and phrases[0] != "a ver")):
        return text, False
    rest = text[end:]
    if (not rest or not re.search(r"\w", rest) or rest.startswith(("\r", "\n")) or
            re.fullmatch(r"(?:bueno|o +sea|pues|a +ver)[ ,.!?…]*", rest, re.IGNORECASE) or
            _STRUCTURE.match(rest.splitlines()[0]) or _FENCE.match(rest)):
        return text, False
    return rest, True


def clean_message(task: str) -> dict:
    """Return a reviewable deletion-only edit, without model or network access.

    This does not remove digressions, repeated ideas, parentheses, qualifications
    or instructions. It deliberately leaves uncertain formatting and wording.
    """
    if not isinstance(task, str):
        raise ValueError("El mensaje debe ser texto.")
    if len(task) > MAX_CHARACTERS:
        raise ValueError("El mensaje supera el límite de 100000 caracteres.")
    cleaned, trimmed, repeated = _spaces(task)
    cleaned, introduction = _introduction(cleaned)
    reasons = []
    if trimmed:
        reasons.append("Se quitaron espacios exteriores de la prosa.")
    if repeated:
        reasons.append("Se redujeron espacios repetidos en prosa.")
    if introduction:
        reasons.append("Se quitó una introducción delimitada de muletillas.")
    return {"original": task, "cleaned": cleaned, "changed": cleaned != task,
            "reasons": reasons, "original_characters": len(task),
            "cleaned_characters": len(cleaned), "removed_characters": len(task) - len(cleaned)}
