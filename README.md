# Personal daily X agent

The agent aims to publish at most one standalone post for @AtheXTheist per Asia/Kolkata calendar day. It compares current affairs with evergreen ideas. Timely posts require supporting reporting and a background passage. If no eligible draft passes review, the day can end without a post.

[The reviewer](agent/editorial.py) requires at least 4/5 for voice, insight and originality for a strict pass. With `ALLOW_FALLBACK` enabled in the source, a fallback still needs 4/5 for voice and at least 3/5 for both other scores. Safety and factual checks apply to both paths.

## Local preview

Use Python 3.12 and a Git checkout. From the repository root, run

```sh
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
```

Set `GEMINI_API_KEY` privately in your environment. [The launcher](run_local.sh) also sources a local `.env` as shell code, so use only a trusted file. Run `./run_local.sh dry-run` to review a draft in the terminal. It can use network services and model quota. It does not publish to X or write draft history.

Without a state key or X API secret, preview uses the bundled history. With either configured, it reads the encrypted ledger from the Git remote named `origin`. Local live mode requires an explicit `AGENT_ENABLED=true` in the process environment. The [scheduled workflow](.github/workflows/post.yml) has its own enablement rules below.

## Architecture

- GitHub Actions checks the daily slot twice an hour. An encrypted file on the account’s Git state branch reserves the date. The local runner uses the same reservation.
- Before drafting, the agent checks nine recent-news and section feeds from five publishers, including India, world, business, technology, science and culture. Optional X trend names from India and worldwide aid discovery. Timely plans cite two publishers, quote supporting summary or feed-body passages and identify an exact passage for context. The reviewer checks independence, contested interpretations and whether the draft reflects the author’s own stated views. Duplicated reporting, insufficient context or weak fit can disqualify a popular story. Coverage is limited to the supplied feed material and model assessments can be wrong.
- Gemini proposes topics, writes up to three drafts per selected topic, then evaluates factual support, argument novelty, voice and specificity. Bounded retries use the configured model order. The author's voice lives in voice/profile.md (who he is, what makes him post, how he writes, guardrails) and voice/examples.json (real posts used as style examples for the writer and reviewer). agent/profile.py loads both on every run, so editing those files changes the next post. The local copy check compares drafts with these examples, bundled historic bot posts and any supplied prior post text. It catches reused short lines and longer passages across changes to punctuation, casing and spacing. The reviewer checks translated or reworded punchlines. Engagement cannot change the voice files.
- Live draft history is encrypted alongside the posting slot. Actions logs contain counts and decision labels. The publisher uses user-context OAuth and verifies the X user ID. Optional public-domain illustrations can be enabled with AGENT_COMMONS_IMAGES=true. The legacy card renderer and collection remain available separately.
- The ledger commits a SHA-256 fingerprint of the intended text and its topic before the only X write. After a timeout the next run searches the account timeline for the same text. An inconclusive lookup leaves that slot held. A crash between persisting intent and sending can therefore cost a post. There is no backfill after midnight.
- The current snapshot holds one posting slot and up to ten recent topic labels. The publisher uses the Kolkata date to retire yesterday’s slot. Topic labels help the next draft avoid repetition. It also holds up to 24 preferences explicitly saved by the author. The last 30 live attempts with candidates include draft text, review results and the delivery outcome. Local edits and engagement metrics stay out of the snapshot.
- data/history.json is an import of historic bot posts. data/report.md and data/weights.json describe the legacy system. The runtime stores state on the same repository’s agent-state-<account ID> branch. The historical handoff describes the preceding deployment.

## Inspect drafts without generating or posting

From a checkout with Git access, a configured Python environment in `.venv` and the same state encryption secret as the publisher, use either command.

```sh
./run_local.sh history       # Five most recent live attempts with drafts
./run_local.sh history 30    # All retained attempts
```

The local view shows text, word count, weighted length, line format, selection and delivery status. Reviewed candidates also show scores for voice, insight and originality, plus the reviewer's reason. A draft filtered before review has a decision label instead. The archive keeps up to 1,000 characters per candidate and 400 characters of reviewer feedback. Anyone with the encryption key and repository access can read it. Keep private terminal output out of public logs.

A live attempt saves history when recording send intent or a pre-send failure. A crash before that write can lose drafts. Dry runs and interactive reviews do not write draft history. Old fingerprints cannot reconstruct earlier text. Confirmed posts in the retained history feed the local copy check. The archive is excluded from the model prompt. A pending send remains unconfirmed until a receipt or timeline match, and an unresolved send is marked `unconfirmed` at the next date change.

## X billing failures

If account verification or posting returns HTTP 402, the ledger blocks further live attempts across restarts and date changes. This prevents repeated generation while billing is unresolved. After checking X billing, run `./run_local.sh clear-billing-block` with the same state key and Git write access. This only removes the billing hold. It leaves the schedule, existing cooldown and daily limit unchanged. Both local commands refuse to run inside GitHub Actions. A disabled workflow stays disabled.

## Personal review and changing interests

Run `./run_local.sh review` from a checkout with the Python environment, account encryption secret and Git access configured. It generates a private draft and displays its cited source URLs. Approve, reject or edit it in the terminal. Approval here records a review decision only when you supply a reusable note; the review command never publishes. Leave the reason blank for a one-off decision. For an edit with a reason, Gemini can suggest a concise lesson from the original and edited wording. You choose what to save under a subject such as “work” or “music”. Drafts, edits and notes used for generation or summarisation are sent to the configured Gemini API.

Run `./run_local.sh preferences` to inspect, replace or forget a current preference directly. Reusing a subject replaces its earlier note. The planner, writer and reviewer all receive the current notes alongside the archive baseline. Interest in a subject, an approval of wording or a third-party post is insufficient evidence for a personal opinion. A credential-free dry run uses the voice files and bundled topic history. A dry run with the encryption secret reads the same preferences as the scheduled publisher.

## Deployment

Use Python 3.12+ and Git. The workflow uses its built-in repository token with contents write permission. Branch rules must allow it to create and replace its dedicated state branch. The main branch needs no force-push permission. Local live runs need push access to the same origin. Each state transition is committed before continuing. Each update replaces the snapshot with one parentless commit using an explicit Git lease. If another writer changes the branch first, the bot reloads before trying again. Keep the state branch when cleaning up old branches. Losing or rolling it back can allow duplicate sends.

State is encrypted using the account’s X_API_SECRET by default. Keep this key stable. To rotate X credentials without changing the encryption key, set AGENT_STATE_KEY to the original X_API_SECRET before rotating. Alternatively set a separate random AGENT_STATE_KEY before the first live run. State commit times and sizes are visible. The state branch points to one snapshot. Git hosts and existing clones can temporarily retain unreferenced encrypted objects. Existing public history supplies up to ten initial topic labels and any same-day posting receipt. Any installation that actually used the previous SQL backend must transfer its posting history and resolve outstanding sends before enabling this version.

1. Set GitHub Actions secrets GEMINI_API_KEY, X_API_KEY, X_API_SECRET, X_ACCESS_TOKEN, X_ACCESS_TOKEN_SECRET and SCHEDULE_SEED. Configure credentials for the account ID in the workflow. Tokens need read and write access. No passwords or keys belong in source control.
2. Verify the configured Gemini model is available to the project. Override with the Actions variable GEMINI_MODELS (a comma-separated model list). The existing repository defaults are tried otherwise. The model receives private drafts and public source excerpts. Review the provider's data handling for your chosen API tier.
3. Require the test workflow to pass, including its temporary Git remote concurrency test. Use the daily workflow’s dry-run mode for private validation. Set AGENT_ENABLED=false to keep scheduled publishing paused during setup. Shadow evaluates a candidate without state writes or X posts. For a private local preview, create a venv, install requirements and run ./run_local.sh dry-run.
4. Identify any active publisher for this X account. Disable or redirect competing scheduled dispatches before enabling this one. A legacy client outside this repository ledger cannot participate in its daily limit. Start on the next Kolkata day if an older deployment may already have posted today.
5. When the daily workflow is enabled on the main branch of ujjawal-bansal/Automated-Personal-Twitter-Bot, a missing AGENT_ENABLED variable defaults to true. Set the Actions repository variable AGENT_ENABLED=false to pause it or true to resume. Other repositories need an explicit opt-in. A backup scheduler can dispatch this workflow in auto mode. Never run another independent publisher for the same account. Verify the first real receipt on a normal publishing day.
6. To pause all GitHub generation, including manual previews, disable the Daily personal post workflow and stop any in-flight run. To pause just live sends, set AGENT_ENABLED to false. Check today’s sending slot before re-enabling. Keep the state branch and its encryption key when upgrading or rolling back.

The default target window is noon to 4 pm IST. The agent can catch up until 23:55 on the same date. POST_START_HOUR and POST_END_HOUR override the window. The workflow is scheduled at minutes 17 and 47 of each hour. A live run starts research after reserving the slot. Each drafting run has a 12-call model budget. The ledger normally allows three attempts per day. A temporary model-capacity failure before sending restores that attempt and keeps a 30-minute cooldown, so the daily total can exceed 36 model calls. Provider failures can still incur costs. Set billing caps in provider consoles.

## Monitoring and validation

Use the Actions run status and the current encrypted posting slot. Check for skipped days, stale working slots and unresolved sending records. Revoked credentials, exhausted credits and prolonged GitHub outages require external action. Diagnostics omit draft bodies and credentials.

Run `.venv/bin/python -m unittest discover -s tests -v` after the local setup. The concurrency and restart tests create an isolated local Git remote. Mock tests send no posts. The dry-run and auto workflow dispatches share the same implementation as the CLI. Legacy local force-mode aliases retain the daily cap.
