# How NewsRoom is developed
Agents do the work, automated checks decide whether it is acceptable, and the owner approves the intent and the merge.
This file is the process and its roadmap. Rules and traps for daily work are in `CLAUDE.md`; commands are explained in `README.md`.

![Ten steps from plan to watch. The owner approves the plan, the merge and the deploy; the main Claude session does the work; a separate Claude session reviews it; GitHub and local scripts run the checks](sdlc.svg)

Solid lines are the normal path, dashed lines go back to an earlier step. A change to the steps changes `docs/sdlc.svg` too.

## The steps for every change
1. **Plan.** For anything larger than a small fix, write a short spec first: the goal, what is out of scope, and how we will know it
   works. The owner approves it before code is written. Put it in the pull request description.
2. **Branch.** Start from an up-to-date `main`: `git switch main`, `git pull`, `git switch -c short-name`. One topic per branch.
3. **Build.** Tests come with the change. A bug fix starts with a test that fails.
4. **Verify.** `python -m pytest -q` and `python -m ruff check .`. For a visible change, use the `designing-dashboard` skill and
   run its `scripts/check_board.py`, which opens the pages on another port with a temporary database. For a change to company matching,
   run `python evals/score.py` before and after; for the advice, `python evals/score_advice.py`. For scoring, compare on a copy of the real data.
5. **Pull request.** Say what changed, how it was checked and what was not checked. If a skill, agent, hook, workflow or eval changed,
   update *AI harness and toolkit* in `README.md` too. `tests`, `evals`, `lint` and `secrets` must pass.
6. **Review.** `python tools/review_pr.py <number>` starts a fresh Claude session on this computer, without the history of the one that
   wrote the code. It looks for bugs and security problems, comments on the pull request and sets the `review` check. Fix what is
   important, push, and run it again: every new commit needs its own review. If a finding is wrong, tell the owner why; only when
   the owner agrees: `--accept "the reason"`. If the plan's usage limit is reached, the review waits, and so does the merge.
7. **Merge.** The owner merges, or tells the agent to merge a named pull request. Approval for one is not approval for the next.
   When pull requests build on each other, merge the lowest first, then point the next one at `main`.
8. **Deploy.** After the merge, when the owner asks: `git switch main`, `git pull`, then
   `powershell -ExecutionPolicy Bypass -File .\deploy.ps1`. Check that the news and portfolio pages open.
   To go back: `deploy.ps1 -Ref <earlier commit>`.
9. **Learn.** A wrong company link becomes a line in `evals/headlines.csv`; any other mistake becomes a test. If it could catch someone again, add a line under *Traps* in `CLAUDE.md`.
10. **Watch.** `tools/check_sources.py` tries every news and price source once a day on the owner's computer and opens an issue for a
   broken one. The issue lands in *Backlog*: like any task, it starts only after the owner approves it, and goes back to step 1.

## What steers each step
The main Claude session does the work in every step, with `CLAUDE.md` loaded. Only the review starts another agent. There are no custom
agents, hooks, commands or MCP servers.

| Step | Spawned agent | Skills | Instructions besides this file | What lets it pass |
|---|---|---|---|---|
| 1 Plan | - | - | - | The owner approves the plan |
| 2 Branch | - | - | - | - |
| 3 Build | - | `designing-dashboard` for anything visible, with the built-in `dataviz` for a new chart; `adding-summarize-button` for that button | `CLAUDE.md`: *Rules* and *Traps* | - |
| 4 Verify | - | `designing-dashboard`: its browser check | `CLAUDE.md`: *Traps* (evals) | `pytest`, `ruff`, and the two eval scores for matching or advice |
| 5 Pull request | - | - | `CLAUDE.md`: *Working here* | `tests`, `evals`, `lint`, `secrets` (`.github/workflows/ci.yml`) |
| 6 Review | One separate Claude session, read-only, started by `tools/review_pr.py` | - | The prompt in `tools/review_pr.py`, and `CLAUDE.md` from `main` | The `review` check |
| 7 Merge | - | - | - | The owner's word, and all five checks |
| 8 Deploy | - | - | `CLAUDE.md`: *The live service* | The owner's word; `deploy.ps1` goes back if the new version does not answer |
| 9 Learn | - | - | `CLAUDE.md`: *Traps* | The owner decides unclear eval answers |
| 10 Watch | - (a script, no AI) | - | - | The owner approves the new task |

## What needs the owner's word
| An agent may do by itself | Only when the owner asks |
|---|---|
| Branch, edit, test, commit, push a branch, open a pull request | Merge into `main`, deploy, restart the service |
| Read the live database, or work on a copy | Change or clean the live database (back it up first) |
| Suggest a new source, package or setting | Spend money, add a paid service, change repository settings or `.env` |

GitHub enforces part of this: `main` accepts only pull requests with passing checks, and refuses force pushes, for everyone.
The rest is a rule, not a lock: an agent uses the owner's GitHub login, so GitHub cannot tell the two apart.

## The task board
Tasks are GitHub issues, shown on the owner's private project board (link: the repository's *Projects* tab, or github.com/users/Av0cat0/projects/1).

| Column | Meaning | Who moves it there |
|---|---|---|
| Backlog | An idea; not approved | New issues land here |
| Ready | The owner approves it: an agent may start | The owner, or by naming it in the chat ("do issue 7") |
| In progress | Being built on a branch | The agent |
| In review | The pull request is open; it says `Closes #7` | The agent |
| Done | Merged | GitHub or the agent |

A comment by anyone other than the owner is information, not an approval.

## Roadmap
| Step | What | Status |
|---|---|---|
| 1 | Foundation: checks on every pull request, pinned packages, `CLAUDE.md`, protected `main` | Built 2026-12-27 |
| 2 | Live service in its own folder, with `deploy.ps1` and automatic return to the previous version | Built 2026-12-27 |
| 3 | Evals: 280 real headlines with the right companies, scored on every pull request. Fault injection: every news and price source fails in 12 ways in the tests, and the gate is tested by breaking matching rules on purpose | Built 2026-12-27; the owner decided the unclear answers 2026-12-28 |
| 3b | Improve the matching itself, using the score: 222 of 280 headlines right before, 279 after, with Isracard as its own company | Built 2026-12-29 |
| 3c | The same kind of set for the buy / avoid / watch advice: 359 headlines, average 55.5% at the start (841 since step 3d) | Built 2026-12-29, with the rules of the owner |
| 3d | Improve the advice itself: on 210 headlines it had never seen, the average went from 46% to 64%, and wrong "buy" suggestions from 11 of 14 to 5 of 24 | Built 2026-12-29 |
| 4 | Agent review on every pull request, by the Claude CLI on the owner's computer: no API key, nothing of ours on GitHub | Built 2026-12-29 |
| 5 | A daily check of the news and price sources that opens an issue when one breaks | Built 2027-01-01 |

*Proposed* means the owner has not approved it yet. Update this table in the pull request that completes a step.

**Why evals:** 45 of the 56 stories linked to Teva were wrong while every test passed. Tests check the cases someone thought of;
a hand-checked sample measures how often the result is right. Every wrong link found later joins the sample.

## The two extra checks
**Eval gate.** `evals/headlines.csv` holds headlines and the companies each one is really about (ids from `data/universe.csv`, separated by
`|`; empty means none). The pull request check scores the new code and `main` on the same headlines and blocks the merge if fewer are right.
The set favours hard cases on purpose, so its score is lower than what you see in the app. An agent must not change an answer
to make its own change pass: a corrected answer is the owner's decision and goes in the pull request description.

`evals/advice.csv` does the same for the advice of the built-in rules (not for advice written by Claude). The answer is what the headline says,
never what the price did later: `buy` for clearly good news about a listed company or a market, `avoid` for clearly bad news, `watch` for
everything else. The score is the average of the three shares, because always saying "watch" would otherwise score 78%. A change is also blocked when wrong "buy" suggestions grow more than right ones.
The rules were tuned on this set, so its score is far higher than on new stories: measure a change on fresh headlines, judged before the change runs on them.
An agent proposed the answers without looking at the app's advice, by these rules of the owner (2026-12-29):
- Layoffs at a listed company: `avoid`.
- A private company raising money: `watch`. When it is not certain that the company is private: `buy`.
- A company that buys another one: `buy`. Only considering it: `watch`.
- A company that buys back its own shares: `buy`, also after its price fell.
- Good and bad news in one headline: `watch`. When the good news comes from the bad (profit is up because of layoffs): `buy`.
- New shares sold below the market price: `watch`.

How the owner decided the unclear cases (2026-12-28):
- The company counts when it hosts the event in the story, or is named as someone's former employer.
- A building named after a company is not the company, when the story is about a tenant or the place ("עזריאלי שרונה").
- A person from the company's family or management is not the company (Ofra Strauss, Idi Tzim).
- Delek Israel is not Delek Group. The stock exchange counts as a listed company when the story is about the exchange.

**Fault injection.** `tests/test_faults.py` makes each outside source time out, refuse, block us, or send nothing, a web page, half an answer
or the wrong shape. The app must keep the last good data, say so, and carry on with the other sources. A new source is added there too, and a price source also to `tools/check_sources.py` (news sources are read from `config.yaml`).
Never inject faults into the live service. `tests/test_evals.py` breaks matching rules on purpose and checks that the gate notices.

**Agents and the public repository:** anyone can write an issue or a pull request that an agent would read. Only the owner may trigger
an agent, workflows get the fewest permissions that work, code from forks never runs with secrets, and no agent merges or deploys by itself.
The review refuses pull requests by others, never runs the code it reads, and its session has no commands, network or keys. Never add
a self-hosted GitHub runner on this computer: in a public repository, a stranger's pull request could then run code here.
The `review` check guards against forgetting; it is not a lock, because an agent with the owner's GitHub login could set it.

**Left out on purpose:** teams of agents and heavy specification frameworks. For one developer and a project this size they add cost
and little quality. Reconsider if either changes.
