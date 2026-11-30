import os
import subprocess
import tempfile
from pathlib import Path
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timedelta
from unittest.mock import Mock,patch

from agent import daily,editorial,research
from agent.publisher import Rejected
from agent.store import Ledger, TZ, compact, fingerprint

NOW=datetime(2026,11,24,17,tzinfo=TZ)
DRAFT=dict(text='No clock in the square.\nThe loudspeakers keep time.',topic='public space',
           argument='sound as a clock',format='observation',kind='evergreen')


class Pipeline(unittest.TestCase):
    def setUp(self):
        self.store=Mock()
        self.store.pending.return_value=[]
        self.store.slot.return_value=None
        self.store.memory.return_value=[]
        self.pub=Mock()
        self.pub.send.return_value='123'
        self.gen=Mock(return_value=DRAFT)

    def run_agent(self):
        return daily.run(self.store,self.pub,self.gen,lambda:NOW,force=True)

    def test_acknowledged(self):
        self.assertEqual(self.run_agent(),'published')
        self.store.finish.assert_called_once_with(NOW.date(),'123')

    def test_ambiguous_send_holds_slot(self):
        self.pub.send.side_effect=TimeoutError
        with self.assertRaises(TimeoutError):
            self.run_agent()
        self.store.failure.assert_not_called()
        self.store.pending.return_value=[{'day':str(NOW.date()),'draft':DRAFT}]
        self.store.slot.return_value={'state':'sending'}
        self.pub.reconcile.return_value=None
        self.assertEqual(self.run_agent(),'sending')
        self.pub.reconcile.return_value='123'
        self.run_agent()
        self.store.finish.assert_called_once()
        self.pub.send.assert_called_once()

    def test_active_worker_or_already_published(self):
        self.store.claim.return_value=False
        self.assertEqual(self.run_agent(),'occupied')
        self.store.slot.return_value={'state':'published'}
        self.assertEqual(self.run_agent(),'published')
        self.gen.assert_not_called()
        self.pub.send.assert_not_called()

    def test_x_rejection_reports_only_the_status(self):
        from agent.publisher import Publisher
        pub = Publisher.__new__(Publisher)
        pub.base = 'https://api.x.com/2/'
        pub.session = Mock()
        pub.session.post.return_value = Mock(status_code=403, text='private response body')
        with patch('builtins.print') as output, self.assertRaisesRegex(Rejected, 'x_rejected_403'):
            pub.send('private draft')
        output.assert_called_once_with('X rejected the publish request: HTTP 403', flush=True)

    def test_explicit_rejection(self):
        self.pub.send.side_effect=Rejected('x_rejected_429')
        with self.assertRaises(Rejected):
            self.run_agent()
        self.assertEqual(self.store.failure.call_args.args[-1],'sending')

    def test_lost_lease_and_db_down(self):
        self.store.intent.return_value=False
        self.assertEqual(self.run_agent(),'lost_lease')
        self.store.intent.side_effect=RuntimeError('ledger_unavailable')
        with self.assertRaises(RuntimeError):
            self.run_agent()
        self.pub.send.assert_not_called()

    def test_midnight(self):
        with self.assertRaises(ValueError):
            daily.run(self.store,self.pub,self.gen,Mock(side_effect=[NOW,NOW+timedelta(days=1)]),True)
        self.pub.send.assert_not_called()

    def test_no_approval_or_publication_in_shadow(self):
        with patch('sys.argv',['bot.py','--dry-run']),patch.object(daily,'draft',return_value={'quality':15,'text':'ok'}),patch.object(daily,'Ledger') as ledger,patch('agent.publisher.Publisher') as publisher:
            daily.main()
            ledger.assert_not_called()
            publisher.assert_not_called()


class Editorial(unittest.TestCase):
    def test_sources_and_freshness(self):
        body=b'<rss><channel><item><title>City study</title><link>https://bbc.com/a</link><pubDate>Tue, 24 Nov 2026 03:00:00 GMT</pubDate></item></channel></rss>'
        self.assertEqual(len(research.parse_feed(body,'BBC','bbc.co.uk',NOW)),1)
        self.assertFalse(research.parse_feed(body,'BBC','bbc.co.uk',NOW+timedelta(days=6)))
        self.assertFalse(research.parse_feed(body.replace(b'bbc.com',b'evilbbc.com'),'BBC','bbc.co.uk',NOW))

    def test_relevance_and_verification(self):
        i=dict(topic='air',argument='why measurement matters',format='question',kind='timely',
               source_ids=[0,1],fit=5,insight=4,freshness=4,evidence=['air measurements']*2)
        context = 'The city has published air measurements since 2019.'
        i['context_excerpt'] = context
        s=[dict(source=k,headline='air measurements',summary=context + (' Officials released the figures.' if k == 'A' else ' Residents are reviewing the findings.')) for k in ['A','B']]
        self.assertEqual(len(editorial.ranked_topics({'ideas':[i]},s)),1)
        for refs in ([s[0],s[0]], [dict(r, summary='') for r in s], [dict(r, summary=context) for r in s]):
            self.assertFalse(editorial.ranked_topics({'ideas':[i]},refs))
        i['evidence'][0]='fabricated quote'
        self.assertFalse(editorial.ranked_topics({'ideas':[i]},s))

    def test_semantic_veto_and_quality(self):
        model=Mock()
        idea={**DRAFT,'fit':5,'insight':5,'freshness':2,'source_ids':[]}
        review=dict(index=0,voice=5,insight=5,originality=5,verified=True,personal_supported=True,
                    distinct=False,policy_ok=True)
        def attempt():
            model.ask.side_effect=[{'ideas':[idea]},{'texts':[DRAFT['text']]},{'reviews':[review]}]
            return editorial.choose(model,[],[],[],[{'subject':'music', 'note':'more lyrics'}])
        with self.assertRaises(ValueError):
            attempt()
        review['distinct']=True
        self.assertEqual(attempt()['quality'],15)
        for call in model.ask.call_args_list[-3:]:
            self.assertEqual(call.args[1]['author_feedback'][0]['subject'], 'music')
        self.assertFalse(editorial.acceptable_text(DRAFT['text'],[DRAFT]))

    def test_missing_trends_still_plans_from_news(self):
        model = Mock()
        model.ask.return_value = {'ideas': []}
        sources = [dict(source='Example', summary='A report')]
        with self.assertRaisesRegex(ValueError, 'quality_threshold'):
            editorial.choose(model, sources, [], [])
        self.assertEqual(model.ask.call_args_list[0].args[1]['articles'], sources)

    def test_review_can_reject_without_saving_either_draft_or_reason(self):
        from agent.feedback import review
        store = Mock()
        with patch('builtins.input', side_effect=['r', '']), patch('builtins.print'):
            review(store, DRAFT)
        store.set_feedback.assert_not_called()
        with patch('builtins.input', side_effect=['r', 'Skip CEO gossip', 'Technology']), patch('builtins.print'):
            review(store, DRAFT)
        store.set_feedback.assert_called_once_with('Technology', 'rejected', 'Skip CEO gossip')

    def test_schedule(self):
        t=daily.target(NOW.date(),'seed')
        self.assertEqual(t,daily.target(NOW.date(),'seed'))
        self.assertTrue(12<=t.hour<16)
        self.assertEqual(t.utcoffset(),timedelta(hours=5,minutes=30))


class GitLedger(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.repo = Path(tmp.name) / 'checkout'
        remote = Path(tmp.name) / 'origin.git'
        subprocess.run(['git', 'init', '--bare', '-q', remote], check=True)
        subprocess.run(['git', 'init', '-q', self.repo], check=True)
        subprocess.run(['git', '-C', self.repo, 'remote', 'add', 'origin', remote], check=True)
        key = patch.dict(os.environ, AGENT_STATE_KEY='integration-test-key')
        key.start()
        self.addCleanup(key.stop)
        self.store = Ledger('42', self.repo)

    def test_concurrent_lease_and_recovery(self):
        store = self.store
        day=datetime.now(TZ).date()
        owners=[str(i) for i in range(8)]
        with ThreadPoolExecutor(8) as pool:
            wins=list(pool.map(lambda o:store.claim(day,o),owners))
        self.assertEqual(sum(wins),1)
        owner=owners[wins.index(True)]
        self.assertFalse(store.intent(day,'other',DRAFT))
        self.assertTrue(store.intent(day,owner,DRAFT))
        restart=Ledger('42', self.repo)
        self.assertEqual(restart.pending()[0]['digest'], fingerprint(DRAFT['text']))
        self.assertNotIn('draft', restart.pending()[0])
        restart.finish(day,'1234')
        self.assertEqual(restart.memory()[0], dict(topic=DRAFT['topic']))
        self.assertLessEqual(len(restart.memory()), 10)
        count = restart.git('rev-list', '--count', restart.ref.replace('refs/heads/', 'refs/remotes/origin/')).stdout
        self.assertEqual(count.strip(), b'1')
        self.assertFalse(restart.claim(day,'new'))
        self.assertEqual(restart.slot(day)['tweet_id'],'1234')


    def test_feedback_replaces_and_forgets_across_restarts(self):
        self.store.set_feedback('Work', 'approved', 'Prefer concrete observations.')
        self.store.set_feedback('work', 'edited', 'More questions about everyday work.')
        again = Ledger('42', self.repo)
        notes = again.feedback()
        self.assertEqual(len(notes), 1)
        self.assertEqual(notes[0]['decision'], 'edited')
        self.assertTrue(again.forget_feedback('Work'))
        self.assertEqual(self.store.feedback(), [])

    def test_wrong_key_fails_closed(self):
        day = datetime.now(TZ).date()
        self.assertTrue(self.store.claim(day, 'owner'))
        self.assertTrue(self.store.intent(day, 'owner', DRAFT))
        raw = self.store.git('show', self.store.ref.replace('refs/heads/', 'refs/remotes/origin/') + ':ledger.enc').stdout
        self.assertNotIn(DRAFT['text'].encode(), raw)
        from cryptography.fernet import InvalidToken
        with patch.dict(os.environ, AGENT_STATE_KEY='wrong-key'), self.assertRaises(InvalidToken):
            Ledger('42', self.repo).claim(day, 'new')


class Transport(unittest.TestCase):
    def test_reconciliation_paginates_and_requires_an_exact_match(self):
        from agent.publisher import Publisher
        pub=Publisher.__new__(Publisher)
        pub.account='123'
        pub.read=Mock(side_effect=[{'data':[{'text':'different','id':'1'}],'meta':{'next_token':'next'}},
                                  {'data':[{'text':DRAFT['text'],'id':'2'}]}])
        self.assertEqual(pub.reconcile({'intent_at':NOW.isoformat(),'digest':fingerprint(DRAFT['text'])}),'2')
        self.assertEqual(pub.read.call_args.args[1]['pagination_token'],'next')

    def test_mismatched_identity(self):
        from agent.publisher import Publisher
        pub=Publisher.__new__(Publisher)
        pub.account='123'
        pub.read=Mock(return_value={'data':{'id':'456'}})
        with self.assertRaisesRegex(ValueError,'identity_mismatch'):
            pub.verify()

    def test_legacy_migration_and_daily_rollover(self):
        day = str(NOW.date())
        posts = [dict(topic=str(i), id=str(i), time=NOW.isoformat()) for i in range(15)]
        slot = dict(day=day, state='sending', draft=DRAFT, intent_at=NOW.isoformat())
        old = dict(slots={day: slot}, posts=posts, events=['private review'])
        result = compact(old, day)
        self.assertEqual(result['topics'], [str(i) for i in range(5, 15)])
        self.assertEqual(result['slot']['digest'], fingerprint(DRAFT['text']))
        self.assertNotIn('draft', result['slot'])
        self.assertEqual(compact(result, '2026-11-25'), dict(slot=None, topics=result['topics']))


class VoiceFiles(unittest.TestCase):
    def test_profile_and_examples_reach_the_prompt(self):
        from agent import profile
        self.assertIn('What makes him post', editorial.SYSTEM)
        self.assertTrue(profile.EXAMPLES)
        self.assertIn(profile.EXAMPLES[0].splitlines()[0], editorial.SYSTEM)

    def test_copied_style_anchor_is_rejected(self):
        from agent import profile
        self.assertFalse(editorial.acceptable_text(profile.EXAMPLES[0], []))
        self.assertTrue(editorial.acceptable_text('Ghaziabad mei AQI 400 aur log morning walk pr nikle h😭', []))


class FakeModel:
    """Returns queued responses for successive editorial.Model.ask calls."""
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = 0

    def ask(self, instruction, data, schema, temperature=.45):
        reply = self.responses[self.calls]
        self.calls += 1
        return reply


def _evergreen_plan():
    return {'ideas': [{'topic': 'morning eggs', 'argument': 'routine as comedy',
                       'kind': 'evergreen', 'format': 'one_liner', 'fit': 5, 'insight': 5,
                       'freshness': 4, 'source_ids': [], 'evidence': [], 'context_excerpt': ''}]}


def _review(voice, insight, originality, **flags):
    r = {'index': 0, 'voice': voice, 'insight': insight, 'originality': originality,
         'verified': True, 'personal_supported': True, 'distinct': True, 'policy_ok': True,
         'reason': 'test'}
    r.update(flags)
    return {'reviews': [r]}


class QualityGate(unittest.TestCase):
    DRAFT_TEXT = 'Ande ubal rahe h..\nAbhi hi saare sawaal aane the'

    def _run(self, review):
        model = FakeModel([_evergreen_plan(), {'texts': [self.DRAFT_TEXT]}, review])
        return editorial.choose(model, [], [], [])

    def test_strict_pass_posts(self):
        post = self._run(_review(5, 4, 4))
        self.assertEqual(post['text'], self.DRAFT_TEXT)
        self.assertEqual(post['quality'], 13)

    def test_weak_but_on_voice_falls_back(self):
        post = self._run(_review(4, 3, 3))
        self.assertEqual(post['text'], self.DRAFT_TEXT)

    def test_off_voice_is_rejected(self):
        with self.assertRaisesRegex(ValueError, 'quality_threshold'):
            self._run(_review(2, 2, 2))

    def test_safety_flag_never_relaxed(self):
        with self.assertRaisesRegex(ValueError, 'quality_threshold'):
            self._run(_review(5, 5, 5, policy_ok=False))

    def test_fallback_can_be_disabled(self):
        with patch.object(editorial, 'ALLOW_FALLBACK', False):
            with self.assertRaisesRegex(ValueError, 'quality_threshold'):
                self._run(_review(4, 3, 3))


    def test_reviewed_fallback_survives_outage_on_second_idea(self):
        plan = _evergreen_plan()
        plan['ideas'].append(dict(plan['ideas'][0], topic='library notices'))
        model = Mock()
        model.ask.side_effect = [plan, {'texts': [self.DRAFT_TEXT]}, _review(4, 3, 3),
                                 editorial.ModelTemporarilyUnavailable()]
        self.assertEqual(editorial.choose(model, [], [], [])['text'], self.DRAFT_TEXT)


class Layout(unittest.TestCase):
    def test_only_intentional_lines_reach_review_on_multiline_slots(self):
        import bot
        single = 'Ek aur notice board khaali hai.'
        multi = 'Station ki ghadi bandh hai.\nफिर भी सब उसी को देख रहे हैं।'
        model = Mock()
        model.ask.side_effect = [_evergreen_plan(), {'texts': [single, single + '\n..', multi]},
                                 _review(4, 3, 3)]
        post = editorial.choose(model, [], [], [])
        self.assertEqual(model.ask.call_args_list[-1].args[1]['texts'], [multi])
        self.assertEqual(post['text'], multi)
        self.assertFalse(bot.is_multiline(single + '\n   \n'))

    def test_newlines_count_toward_weighted_limit(self):
        at_limit = '界' * 100 + '\n' + 'a' * 79
        self.assertTrue(editorial.acceptable_text(at_limit, []))
        self.assertFalse(editorial.acceptable_text(at_limit + 'b', []))

    def test_format_rotation_counts_only_confirmed_posts(self):
        state = {'topics': [], 'slot': None}
        store = Ledger.__new__(Ledger)
        store.load = lambda: (None, state)
        store.update = lambda change: change(state)
        multi = 'Ghadi dekhi.\nPlatform pe waqt kuch aur hai.'
        single = 'Platform pe waqt kuch aur hai.'
        for i in range(6):
            day = NOW.date() + timedelta(days=i)
            state = compact(state, str(day))
            expected = single if i == 4 else multi
            model = FakeModel([_evergreen_plan(), {'texts': [single, multi]}, _review(5, 5, 5)])
            with patch.object(daily, 'Model', return_value=model), patch.object(daily, 'discover', return_value=[]), patch.object(daily, 'trend_signals', return_value=[]):
                post = daily.draft(store, day, [])
            self.assertEqual(post['text'], expected)
            with patch('agent.store.datetime', wraps=datetime) as state_time:
                state_time.now.return_value = NOW + timedelta(days=i)
                self.assertTrue(store.claim(day, 'worker'))
                self.assertTrue(store.intent(day, 'worker', post))
            count = state.get('multiline_streak', 0)
            self.assertEqual(count, i if i < 5 else 0)
            store.finish(day, str(i))
            store.finish(day, str(i))  # A repeated acknowledgement counts once.


class AntiCopy(unittest.TestCase):
    def test_only_the_new_candidate_reaches_review_and_fallback(self):
        new = 'Agla station..\nMetro ka announcement bhi beech mein saans leta h'
        copied = 'Today I learned..\nGrief is just love. Something to think about.'
        model = Mock()
        model.ask.side_effect = [_evergreen_plan(), {'texts': [copied, new]}, _review(4, 3, 3)]
        post = editorial.choose(model, [], [], [])
        self.assertEqual(model.ask.call_args_list[-1].args[1]['texts'], [new])
        self.assertEqual(post['text'], new)

    def test_all_short_style_examples_resist_padding(self):
        for text in editorial.EXAMPLES:
            if len(text.split()) <= 12:
                with self.subTest(text=text):
                    self.assertFalse(editorial.acceptable_text(
                        'Reading this between lectures today.. ' + text + ' ..remember this one?', []))

    def test_copying_survives_cosmetic_changes_in_three_scripts(self):
        for line in ('GRIEF, is.. just LOVE!', 'KAASH BC itna.. passionately pdhai krli hoti!',
                     'प्रेम तभी जीवित रहता है जब उसमें स्वतंत्रता हो',
                     'लैट्रिन is a very sophisticated WORD', 'अप्प दीपो भव'):
            with self.subTest(line=line):
                self.assertFalse(editorial.acceptable_text(
                    'Found this in an old notebook.. ' + line + ' ..on the back cover', []))

    def test_shared_words_do_not_block_a_new_observation(self):
        for draft in ('Grief makes the calendar surprisingly specific.',
                      'Jagjit Singh ke gaane shuffle pe sunna bhi thoda disrespectful lagta h',
                      'प्रेम और स्वतंत्रता पर बहस करते करते आखिरी मेट्रो छूट गई'):
            self.assertTrue(editorial.acceptable_text(draft, []), draft)

    def test_historical_bot_text_is_checked_without_incoming_memory(self):
        with patch.object(editorial, 'historical_texts', return_value=('Kal metro mein ghazal baj rahi thi',)):
            self.assertFalse(editorial.acceptable_text(
                'A line from years ago. Kal metro mein ghazal baj rahi thi. Funny how that works.', []))

    def test_padded_clause_is_caught_at_word_boundaries(self):
        old = 'Flowers in a thermos. Someone left the spare key under the harmonium. Three receipts for tea.'
        new = 'Notice from the music room. The spare key under the harmonium has vanished again.'
        self.assertFalse(editorial.acceptable_text(new, [{'text': old}]))
        from agent.originality import comparison_text, echoes
        self.assertFalse(echoes(comparison_text('An unrelated sentence about whether grief is just lovelessness after a while'), 'Grief is just love'))

    def test_clause_lifted_from_a_long_example_is_rejected(self):
        from agent import profile
        multiline = next(e for e in profile.EXAMPLES if 'give them a name' in e)
        clause = 'Some things become smaller the moment you try to give them a name.'
        self.assertIn('give them a name', multiline)
        self.assertFalse(editorial.acceptable_text(clause, []))

    def test_a_genuinely_new_line_passes(self):
        self.assertTrue(editorial.acceptable_text(
            'AQI 400 me bhi log morning walk pr nikle h, dhuan hi cardio samajh ke', []))
