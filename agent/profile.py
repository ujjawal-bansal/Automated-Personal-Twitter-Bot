"""Loads the author's voice from voice/ so every run uses the current files.

voice/profile.md   who he is, what makes him post, how he writes, guardrails
voice/examples.json real posts used as style anchors (never to be copied)
"""
import json
from pathlib import Path

VOICE_DIR = Path(__file__).resolve().parent.parent / 'voice'


def _load():
    profile = (VOICE_DIR / 'profile.md').read_text(encoding='utf-8').strip()
    data = json.loads((VOICE_DIR / 'examples.json').read_text(encoding='utf-8'))
    examples = [e['text'].strip() for e in data.get('examples', []) if e.get('text', '').strip()]
    return profile, examples


PROFILE, EXAMPLES = _load()

STYLE_ANCHORS = ('Real posts by the author, for rhythm, language and register only. '
                 'Never copy, translate or closely paraphrase them:\n' +
                 '\n'.join('- ' + ' / '.join(e.splitlines()) for e in EXAMPLES))

# Names kept for older imports.
VOICE = PROFILE
INTERESTS = STYLE_ANCHORS
