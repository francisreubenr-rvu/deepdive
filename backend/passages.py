"""Choose what a model reads from a long page: its opening, then the sentences most likely to hold an answer.

Every passage is copied from the page unchanged. MARK stands where text was left out."""

import re

import factcheck

MARK = ' [...] '
OPENING = 1000
UNIT = 400
FIGURE = re.compile(r'(?i)\d|\b(?:dozens?|hundreds?|thousands?|million|billion|crore|lakh)\b')
_COMMON = set(
    """about after also been being company companies competitor competitors could does each from have into itself
market more most only other over please report research should some such than that their them then there these they
this those through using very want were what when where which while will with would your""".split()
)
# What each kind of report has to find. True marks a subject that is only useful with a figure beside it.
SUBJECTS = {
    'competitor': [(words, field != 'founder_bio') for field, words in factcheck.SUBJECT.items()]
    + [(r'competitors?|rivals?|alternatives?|versus|vs|unlike|compared|competes?|market leaders?', False)],
    'verification': [(r'correct(?:ed|ion)|restat\w*|den(?:y|ies|ied)|disput\w*|revis\w*|updated|withdr\w*', False)],
    'market_sizing': [
        (r'market|spend\w*|tam|sam|cagr|industry|segment', True),
        (r'customers?|users?|businesses|households|units?|shipments?', True),
        (r'pric\w*|per (?:year|month|user|seat|unit)|average', True),
    ],
    'technical': [
        (r'architecture|components?|pipeline|protocol|dependenc\w*|runtime|storage', False),
        (r'version|release\w*|licen[cs]e\w*|supports?|requires?', False),
        (r'benchmark\w*|latency|throughput|accuracy|memory|performance|limit\w*', True),
    ],
    'lead_magnets': [
        (r'guide|template|checklist|calculator|toolkit|e-?book|whitepaper|webinar|course|playbook', False),
        (r'download|free|learn how|includes?|chapters?|steps?', False),
    ],
}


def focus(*texts):
    """The person's own subject words, as one topic. None when there are none."""
    words = dict.fromkeys(w for t in texts for w in re.findall(r'[^\W_][\w-]{2,}', str(t or '').lower()))
    words = [re.escape(w) for w in words if w not in _COMMON and (len(w) > 3 or w.isdigit())][:60]
    return ('|'.join(words), False) if words else None


def _units(text):
    out = []
    for sentence in re.split(r'(?<=[.!?])\s+(?=[^a-z\s])|(?<=[。！？])', text):
        while len(sentence) > UNIT:
            cut = sentence.rfind(' ', UNIT // 2, UNIT)
            cut = cut if cut > 0 else UNIT
            out.append(sentence[:cut])
            sentence = sentence[cut:].lstrip()
        if sentence:
            out.append(sentence)
    return out


def select(text, budget, topics):
    """At most budget bytes of text."""
    size = lambda s: len(s.encode())
    if size(text) <= budget:
        return text
    units = _units(text)
    chosen, used = set(), 0

    def take(i):
        nonlocal used
        cost = size(units[i]) + size(MARK)
        if i in chosen or used + cost > budget:
            return False
        chosen.add(i)
        used += cost
        return True

    opening = 0
    for i, unit in enumerate(units):
        opening += len(unit)
        if opening > min(OPENING, budget // 3) and i:
            break
        take(i)
    numbers = {i for i, unit in enumerate(units) if FIGURE.search(unit)}
    ranked = []
    for words, figures in topics:
        pattern = re.compile(r'(?i)(?<!\w)(?:' + words + r')(?!\w)')
        scores = []
        for i in sorted(numbers) if figures else range(len(units)):
            hits = len({m.lower() for m in pattern.findall(units[i])})
            if hits:
                scores.append((-min(hits, 4) - (i in numbers), i))
        ranked.append([i for _, i in sorted(scores)])
    seen = {units[i] for i in chosen}
    # One passage per subject at a time, so a page full of prices cannot crowd out its founding date.
    for turn in range(max(map(len, ranked), default=0)):
        for order in ranked:
            if turn < len(order) and units[order[turn]] not in seen and take(order[turn]):
                seen.add(units[order[turn]])
                if order[turn]:
                    take(order[turn] - 1)  # the sentence before usually says who "it" is
    for i in range(len(units)):
        if used >= budget * 0.95:
            break
        take(i)
    out, last = '', None
    for i in sorted(chosen):
        out += (' ' if last == i - 1 else MARK) * (last is not None) + units[i]
        last = i
    return out + (MARK.rstrip() if last != len(units) - 1 else '')
