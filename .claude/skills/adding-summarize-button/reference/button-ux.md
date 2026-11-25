# Summarize button: what the research says

Collected when the feature was built. Each rule in SKILL.md traces to one of these.

## Contents
- Button behaviour and accessibility
- Holding a word limit
- How the skill itself is written

## Button behaviour and accessibility
| Rule | Why | Source |
|---|---|---|
| Place the trigger inline, next to the content it acts on; show it only where it applies | A distant toolbar button loses the link between button and item | [AI button UX](https://dev.to/hiyoyok/ai-button-ux-where-to-put-it-how-to-label-it-what-to-show-while-waiting-3a7m) |
| Short action label ("Summarize"), no "AI" or jargon | Users care about the outcome | same |
| React within ~100 ms, even if the model takes seconds; silence for ~3 s reads as a crash | Perceived responsiveness | same |
| Plain-language error with a retry; no raw error codes | Errors are expected, dead ends are not | same |
| Block a second click while the request runs | Prevents double submits ([Loading indicators](https://frontendchecklist.io/rules/performance/loading-indicators) says disable the button). Here it is `aria-disabled` plus a guard in the handler: a browser test showed a truly `disabled` button loses keyboard focus when the grid re-renders | same, plus our own test |
| `aria-busy` on the element being updated, and announce completion (`role="status"`, polite) | Screen readers hear one coherent result; `aria-busy` alone, with no visible or spoken state, tells nobody anything | [MDN aria-busy](https://developer.mozilla.org/docs/Web/Accessibility/ARIA/Attributes/aria-busy), [Carbon accessibility](https://carbondesignsystem.com/components/inline-loading/accessibility/) |

No authoritative guidance on the length of a generated summary turned up: 110 words is a product decision, so it is enforced in code.

## Holding a word limit
- Prompting alone does not guarantee a word count: models work in tokens, not words ([OpenAI forum thread](https://community.openai.com/t/how-can-i-guarantee-by-prompt-that-chatgpt-respects-words-limit/990006)).
- `max_tokens` is a hard cap but cuts mid-sentence, so it is a safety net and not the limit.
- What works in practice is defence in depth: prompt target below the limit, `max_tokens` backstop, a word counter on the output, retry when over ([Zero-shot strategies for length-controllable summarization](https://arxiv.org/html/2501.00233v2) covers why a single instruction misses exact lengths).
- The token/word ratio is only approximate, and worse for Hebrew, so budgets are set in words and checked after the fact.

## How the skill itself is written
From Anthropic's [skill authoring best practices](https://platform.claude.com/docs/en/agents-and-tools/agent-skills/best-practices) and the [Claude Code skills docs](https://code.claude.com/docs/en/skills):
- `name`: lowercase letters, digits and hyphens, at most 64 characters, no "anthropic" or "claude"; gerund form is preferred (`adding-summarize-button`).
- `description`: third person, says what the skill does and when to use it; at most 1,024 characters.
- Keep SKILL.md under 500 lines and concise: only add what Claude does not already know.
- Workflows are a copyable checklist; fragile steps get low freedom (an exact command), and a validate-fix-repeat loop.
- Prefer a bundled script for deterministic checks (`scripts/check_words.py`): it runs without being loaded into context, and only its output costs tokens.
- Reference files sit one level below SKILL.md and are linked from it. Forward slashes in paths.
- Project skills live in `.claude/skills/<name>/SKILL.md`; `${CLAUDE_SKILL_DIR}` points at the skill's folder.
