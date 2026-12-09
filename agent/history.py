"""Private draft history inside the encrypted ledger. No network or model calls."""
from collections import Counter
from textwrap import indent
import unicodedata

from bot import is_multiline, x_length

MAX_BATCHES = 30


def remember(state, owner, at, candidates, outcome):
    if not candidates:
        return
    batch = dict(owner=owner, at=at.isoformat(timespec='seconds'),
                 candidates=candidates, outcome=outcome)
    state['history'] = [*state.get('history', []), batch][-MAX_BATCHES:]


def mark_outcome(state, owner, outcome, tweet_id=None):
    for batch in reversed(state.get('history', [])):
        if batch['owner'] == owner:
            batch['outcome'] = outcome
            if tweet_id is not None:
                batch['tweet_id'] = str(tweet_id)
            return


def published_texts(state):
    """Only confirmed posts count as copies. Keep the texts out of model prompts."""
    return [item['text'] for batch in state.get('history', [])
            if batch['outcome'] == 'published'
            for item in batch['candidates'] if item.get('selected')]


def _display(value):
    # Drafts and model feedback are untrusted, even in the local terminal.
    return ''.join(ch for ch in value if ch == '\n' or unicodedata.category(ch) != 'Cc')


def show(state, limit=5):
    if state.get('billing_blocked'):
        print('X returned HTTP 402. Check billing before running ./run_local.sh clear-billing-block')
    batches = state.get('history', [])[-limit:]
    if not batches:
        print('No saved live drafts yet.')
        return
    selected = [item for batch in batches for item in batch['candidates'] if item.get('selected')]
    published = sum(batch['outcome'] == 'published' for batch in batches)
    total = sum(len(batch['candidates']) for batch in batches)
    multiline = sum(is_multiline(item['text']) for item in selected)
    print(f"{total} drafts, {len(selected)} selected ({multiline} multiline), {published} published")
    for batch in reversed(batches):
        items = batch['candidates']
        outcome = 'awaiting confirmation' if batch['outcome'] == 'sending' else batch['outcome']
        print(f"\n{batch['at']}  {outcome}")
        if batch.get('tweet_id'):
            print(f"https://x.com/i/status/{batch['tweet_id']}")
        for n, item in enumerate(items, 1):
            selected = ' [selected]' if item.get('selected') else ''
            print(f"  {n}. {_display(item['topic'])}  {item['decision']}{selected}")
            if 'scores' in item:
                scores = item['scores']
                print('     ' + '  '.join(f'{k} {v}/5' for k, v in scores.items())
                      + f"  total {sum(scores.values())}/15")
            text = item['text']
            layout = 'multiline' if is_multiline(text) else 'single line'
            print(f"     {len(text.split())} words, {x_length(text)}/280 weighted characters, {layout}")
            print(indent(_display(text), '     '))
            if item.get('reason'):
                print(indent(_display(item['reason']), '     '))


def summary(candidates):
    """Only controlled decision labels and counts may reach Actions."""
    return dict(Counter(item['decision'] for item in candidates))
