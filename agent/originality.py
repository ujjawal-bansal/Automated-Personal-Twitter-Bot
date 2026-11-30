"""Compare wording without changing the text the author will see."""
import unicodedata
from difflib import SequenceMatcher


def comparison_text(text):
    # Keep combining marks: vowel signs and nukta carry meaning in Hindi.
    folded = unicodedata.normalize('NFKC', text).casefold()
    chars = []
    for char in folded:
        if char in "'’\u200c\u200d\ufe0e\ufe0f":
            continue
        chars.append(char if unicodedata.category(char)[0] in 'LMN' else ' ')
    return ' '.join(''.join(chars).split())


def echoes(candidate, original):
    """Candidate is normalized once. Preserve line boundaries in the reference."""
    reference = comparison_text(original)
    if not candidate or not reference:
        return False

    matcher = SequenceMatcher(None, candidate, reference, autojunk=False)
    if matcher.ratio() > .77:
        return True

    # Catch a complete short one-liner or verse line inside a much longer draft.
    # Use whole words so "love" inside "loveless" cannot complete a copied line.
    padded = ' ' + candidate + ' '
    for line in original.splitlines():
        words = comparison_text(line)
        if len(words.split()) >= 3 and len(words.replace(' ', '')) >= 9:
            if ' ' + words + ' ' in padded:
                return True

    match = matcher.find_longest_match()
    if match.size >= 28 and match.size >= .6 * min(len(candidate), len(reference)):
        return True

    # Padding both sides of a lifted passage can defeat the length ratio above.
    draft_words = candidate.split()
    passage = SequenceMatcher(None, draft_words, reference.split(), autojunk=False).find_longest_match()
    return passage.size >= 6 and len(' '.join(draft_words[passage.a:passage.a + passage.size])) >= 28
