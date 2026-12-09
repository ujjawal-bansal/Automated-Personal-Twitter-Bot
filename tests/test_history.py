"""Exercise the live control flow with a fake model, fake X and isolated Git remotes."""
from contextlib import redirect_stdout
from datetime import datetime, timedelta
from io import StringIO
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import Mock, patch

from agent import daily, editorial, history
from agent.publisher import Publisher, Rejected
from agent.store import Ledger, TZ, compact

NOW = datetime(2026, 12, 9, 17, tzinfo=TZ)
TEXT = 'The museum guard keeps a folding stool.\nNo one else may sit in the gallery.'
OTHER = 'A spare receipt inside a library book.\nSomeone bought twelve identical spoons.'
PLAN = {'ideas': [dict(topic='museum', argument='small contradictions', kind='evergreen',
                       format='observation', fit=5, insight=5, freshness=4, source_ids=[])]}
GOOD = dict(index=0, voice=5, insight=5, originality=4, verified=True,
            personal_supported=True, distinct=True, policy_ok=True, reason='private verdict')


class HistoryFlow(unittest.TestCase):
    def setUp(self):
        self.state = dict(slot=None, topics=[])
        self.store = Ledger.__new__(Ledger)
        self.store.load = lambda: (None, self.state)
        self.store.update = lambda fn: fn(self.state)
        self.publisher = Mock()
        self.publisher.send.return_value = '1234'
        self.model = Mock()
        self.model.ask.side_effect = [PLAN, {'texts': [TEXT]}, {'reviews': [GOOD]}]
        self.output = StringIO()
        self.enterContext(redirect_stdout(self.output))
        self.enterContext(patch.object(daily, 'trend_signals', return_value=[]))
        self.enterContext(patch.object(daily, 'discover', return_value=[]))
        self.enterContext(patch.object(daily, 'Model', return_value=self.model))
        self.time = self.enterContext(patch('agent.store.datetime', wraps=datetime))
        self.time.now.return_value = NOW

    def live(self):
        return daily.run(self.store, self.publisher, now=lambda: self.time.now.return_value, force=True)

    def tomorrow(self):
        self.time.now.return_value += timedelta(days=1)
        self.state = compact(self.state, str(self.time.now.return_value.date()))

    def test_selected_draft_and_failed_checks_are_private(self):
        self.model.ask.side_effect = [
            PLAN, {'texts': ['Single line only.', OTHER, TEXT]},
            {'reviews': [dict(GOOD, distinct=False), dict(GOOD, index=1)]}]
        self.assertEqual(self.live(), 'published')
        batch, = self.state['history']
        self.assertEqual(batch['tweet_id'], '1234')
        self.assertEqual([i['decision'] for i in batch['candidates']],
                         ['needs_multiline', 'failed_checks', 'strict'])
        self.assertEqual(history.published_texts(self.state), [TEXT])
        self.assertIn('"count": 3', self.output.getvalue())
        for private in ('The museum guard', 'private verdict', 'museum', 'Single line only.'):
            self.assertNotIn(private, self.output.getvalue())
        history.show(self.state)
        for detail in ('3 drafts, 1 selected (1 multiline), 1 published', 'weighted characters',
                       'The museum guard', 'private verdict', 'distinct', '14/15',
                       'https://x.com/i/status/1234', '[selected]'):
            self.assertIn(detail, self.output.getvalue())

    def test_newly_published_text_blocks_copies_without_entering_prompts(self):
        self.live()
        self.tomorrow()
        self.model.reset_mock()
        self.model.ask.side_effect = [PLAN, {'texts': [TEXT.upper(), OTHER]}, {'reviews': [GOOD]}]
        self.assertEqual(self.live(), 'published')
        self.assertEqual(self.state['history'][-1]['candidates'][0]['decision'], 'copy')
        self.assertEqual(self.model.ask.call_args.args[1]['texts'], [OTHER])
        for call in self.model.ask.call_args_list:
            self.assertNotIn('The museum guard', str(call.args[1]))
            self.assertNotIn('private verdict', str(call.args[1]))

    def test_all_rejected_and_review_outage_are_recorded(self):
        self.model.ask.side_effect = [PLAN, {'texts': [TEXT]}, {'reviews': [dict(GOOD, voice=2)]}]
        with self.assertRaisesRegex(ValueError, 'quality_threshold'):
            self.live()
        self.assertEqual(self.state['history'][0]['outcome'], 'quality_threshold')
        self.assertEqual(self.state['history'][0]['candidates'][0]['decision'], 'low_scores')
        self.tomorrow()
        self.model.ask.side_effect = [PLAN, {'texts': [TEXT]}, editorial.ModelTemporarilyUnavailable()]
        self.assertEqual(self.live(), 'generation_deferred')
        self.assertEqual(self.state['history'][-1]['candidates'][0]['decision'], 'unreviewed')
        self.assertEqual(history.published_texts(self.state), [])
        self.publisher.send.assert_not_called()

    def test_billing_rejection_survives_rollover_and_clears_without_sending(self):
        self.publisher.send.side_effect = Rejected('x_rejected_402')
        with self.assertRaises(Rejected):
            self.live()
        self.tomorrow()
        self.assertEqual(self.live(), 'billing_blocked')
        self.assertEqual(self.model.ask.call_count, 3)
        self.publisher.verify.assert_called_once()
        self.assertEqual(self.state['history'][0]['outcome'], 'x_rejected_402')
        self.assertEqual(history.published_texts(self.state), [])
        self.assertTrue(self.store.clear_billing_block())
        self.assertFalse(self.store.clear_billing_block())
        self.publisher.send.assert_called_once()
        self.publisher.send.side_effect = None
        self.model.ask.side_effect = [PLAN, {'texts': [TEXT]}, {'reviews': [GOOD]}]
        self.assertEqual(self.live(), 'published')

    def test_billing_rejection_on_verification_prevents_generation(self):
        self.publisher = Publisher.__new__(Publisher)
        self.publisher.base = 'https://api.x.com/2/'
        self.publisher.session = Mock()
        self.publisher.session.get.return_value = Mock(status_code=402, text='secret response')
        with self.assertRaises(Rejected):
            self.live()
        self.assertEqual(self.live(), 'billing_blocked')
        self.model.ask.assert_not_called()
        self.publisher.session.get.assert_called_once()
        self.assertNotIn('secret response', self.output.getvalue())

    def test_timeout_then_reconciliation_updates_one_record(self):
        self.publisher.send.side_effect = TimeoutError()
        with self.assertRaises(TimeoutError):
            self.live()
        self.assertEqual(self.state['history'][0]['outcome'], 'sending')
        self.publisher.reconcile.return_value = '222'
        self.assertEqual(self.live(), 'published')
        batch, = self.state['history']
        self.assertEqual((batch['outcome'], batch['tweet_id']), ('published', '222'))
        self.publisher.send.assert_called_once()

    def test_ambiguous_send_at_rollover_is_never_counted_as_published(self):
        self.publisher.send.side_effect = TimeoutError()
        with self.assertRaises(TimeoutError):
            self.live()
        self.tomorrow()
        self.assertEqual(self.state['history'][0]['outcome'], 'unconfirmed')
        self.assertEqual(self.store.pending(), [])
        self.assertEqual(history.published_texts(self.state), [])

    def test_429_does_not_trigger_billing_hold(self):
        self.publisher.send.side_effect = Rejected('x_rejected_429')
        with self.assertRaises(Rejected):
            self.live()
        self.assertEqual(self.live(), 'occupied')
        self.assertNotIn('billing_blocked', self.state)
        self.assertEqual(self.state['history'][0]['outcome'], 'x_rejected_429')

    def test_duplicate_or_incomplete_reviews_fail_closed(self):
        for reviews, reason in (([GOOD, dict(GOOD, verified=False)], 'duplicate_review'),
                                ([], 'missing_review'), ([dict(GOOD, voice=True)], 'invalid_scores')):
            candidates = []
            self.model.ask.side_effect = [PLAN, {'texts': [TEXT, TEXT.upper()]}, {'reviews': reviews}]
            with self.assertRaisesRegex(ValueError, 'quality_threshold'):
                editorial.choose(self.model, [], [], [], candidates=candidates)
            self.assertEqual([i['decision'] for i in candidates], [reason, 'duplicate_candidate'])

    def test_history_and_clear_are_local_and_never_generate(self):
        with patch.object(daily, 'Ledger', return_value=self.store) as ledger, \
                patch.object(daily, 'run') as run, patch.dict(os.environ, {'DRY_RUN': 'true'}, clear=True):
            for option in ('--history', '--clear-billing-block'):
                with patch('sys.argv', ['bot.py', option]):
                    daily.main()
                    ledger.reset_mock()
                    with patch.dict(os.environ, GITHUB_ACTIONS='true'), self.assertRaises(ValueError):
                        daily.main()
                    ledger.assert_not_called()
            run.assert_not_called()
            self.model.ask.assert_not_called()

    def test_history_is_bounded_and_local_output_escapes_control_bytes(self):
        item = dict(text='hidden\x1b[2J', topic='topic', decision='copy')
        for n in range(35):
            history.remember(self.state, str(n), NOW, [item], 'quality_threshold')
        self.tomorrow()
        self.assertEqual(len(self.state['history']), 30)
        self.assertEqual(self.state['history'][0]['owner'], '5')
        history.show(self.state, 2)
        self.assertEqual(self.output.getvalue().count('hidden'), 2)
        self.assertNotIn('\x1b', self.output.getvalue())


class EncryptedHistory(unittest.TestCase):
    def test_history_and_hold_survive_an_encrypted_git_restart(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, AGENT_STATE_KEY='test-key'):
            repo = Path(tmp) / 'checkout'
            remote = Path(tmp) / 'origin.git'
            subprocess.run(['git', 'init', '--bare', '-q', remote], check=True)
            subprocess.run(['git', 'init', '-q', repo], check=True)
            subprocess.run(['git', '-C', repo, 'remote', 'add', 'origin', remote], check=True)
            store = Ledger('42', repo)
            day = datetime.now(TZ).date()
            self.assertTrue(store.claim(day, 'owner'))
            item = dict(text=TEXT, topic='museum', decision='strict', selected=True)
            self.assertTrue(store.intent(day, 'owner', item, candidates=[item]))
            store.failure(day, 'owner', 'x_rejected_402', 'sending')
            head, state = Ledger('42', repo).load()
            self.assertTrue(state['billing_blocked'])
            self.assertEqual(state['history'][0]['candidates'][0], item)
            self.assertNotIn(b'The museum guard', store.git('show', head + ':ledger.enc').stdout)
            self.assertTrue(store.clear_billing_block())
            self.assertEqual(store.load()[1]['history'], state['history'])
