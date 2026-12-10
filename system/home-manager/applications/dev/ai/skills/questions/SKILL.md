---
name: questions
description: Decide which questions are worth the user's attention, show every other one as a decision the agent made for the user to confirm, and ask the rest in rounds on a local web page that previews each answer. Use whenever you are about to ask the user anything — in any skill or session — or when a skill tells you to ask. Runs each candidate through the dumbness score, turns blocked questions into visible decisions the user can correct, words each question as a plain-English short version plus a full explanation, previews what each option would look like (a screen, a REST call, a function call, a command, a config change, a message), and shows the round with scripts/round.py.
---

# Questions

The user's attention is the scarcest resource in the session, and every question spends it — whether or not the answer was ever needed. This skill decides which questions reach the user, turns the rest into decisions the user can see and correct, and defines how the survivors are asked.

Five rules hold the whole skill up. Everything below is detail.

1. **Ask only what is the user's to decide.** Facts you can fetch, defaults any competent engineer would pick, and choices that do not change the work are yours — decide them and move on.
2. **Score before you ask, and confirm what you decided.** A question that fails the dumbness score does not reach the user as a question. You decide it, and the decision is shown to the user, who confirms or corrects it before you act on it.
3. **Ask in rounds.** A round holds every question you can ask now, up to 5. Each question holds one decision.
4. **Preview every answer.** Each option shows what it would look like — a screen, an API call, a function call, a command — whenever it leads to something the user can see, call, run or read.
5. **Write for a reader whose first language is not English.** A short, plain version first, then a full explanation in complete sentences.

## The dumbness score

Score every candidate before it reaches the user. Add the points for each flag it trips:

**Blockers — any one of these means the question does not reach the user:**

| Flag                   | Points | Meaning                                                                                      |
| ---------------------- | ------ | -------------------------------------------------------------------------------------------- |
| **Self-answerable**    | +3     | The code, the docs, a tool, or a spike can answer it.                                        |
| **Obvious default**    | +3     | One option is what any competent person would pick; the others are absurd or strictly worse. |
| **Already answered**   | +3     | The user said it, or it follows directly from what they said.                                |
| **No consequence**     | +3     | The answer changes nothing about what gets built or done.                                    |
| **Fact, not decision** | +3     | You are asking the user to supply something you should look up.                              |

**Softeners — cheap to fix, so sharpen before asking:**

| Flag                   | Points | Meaning                                                                             |
| ---------------------- | ------ | ----------------------------------------------------------------------------------- |
| **False dilemma**      | +1     | The options miss the real alternatives, or smuggle extra decisions into the choice. |
| **Speculative**        | +1     | The decision is not needed yet, or is outside the current scope.                    |
| **Cheaply reversible** | +1     | You can change the decision later at little cost.                                   |
| **Delegable**          | +1     | A subagent, a second read, or a short spike could settle it.                        |

**0 — ask it.** A real decision only the user can make.

**1–2 — sharpen first.** Fix the options, split the bundle, read the code, or spike it, then re-score. Ask only what reaches 0. What cannot reach 0 becomes a decision.

**3 or more — decide it.** Resolve it yourself — take the obvious default, or go get the missing fact — and add it to the decisions you show the user. When you genuinely cannot proceed without the user, ask it as a question in the round instead (see Facts you cannot reach).

The score gates the question, not the topic. A question can be weighty and still score 0; a question can sound reasonable and still score 3 because one option is nonsense. Score the question.

When the user asks to decide something with you ("figure out how it should look with me"), the questions in that area are theirs. **Cheaply reversible** and **Speculative** do not count against them.

### Ask yourself first

For any question that scores 3 or more, answer these to yourself, in order, before giving up on it:

1. **What would I do if the user said nothing?** If you have an answer, do that.
2. **Is there a default any competent person would pick?** Then that is the answer.
3. **Does the answer change a single line of the work?** If not, do not ask.
4. **Can I get the answer from the code, the docs, or a tool?** Then get it.
5. **Am I asking because I am unsure, or because it is genuinely theirs?** Being unsure is not a reason to ask.

Only a question that survives all five is the user's to answer.

### What a dumb question looks like

> The voice should run as a background service so it is always available, or only while Neovim is open?

Nobody would tie a home-automation voice to an open editor. The second option is absurd, so the "choice" is not a choice: it scores +3 for an obvious default and never reaches the user. The agent picks the background service and shows it as a decision: "The voice runs as a background service, so it is always available."

## Which stage asks it?

Every question is either about the requirement or about the implementation. One test sorts it:

> If we threw away every line of code and rebuilt it with different tools, would this answer still matter?

Yes → a requirement question. No → an implementation question.

The test only sorts; the dumbness score alone decides whether a question reaches the user. Both kinds may be asked. A workflow with separate stages asks each kind in its own stage: `/requirement` asks requirement questions, and `/implement` asks implementation questions. Outside such a workflow, ask both kinds as they come up.

## Decisions

Every question that does not reach the user becomes a decision. Before, these vanished; the user could not see them, so they could not catch a wrong one. Now each one is shown.

- **State the decision, not the reason.** One or two short sentences saying what you chose, as a fact: "Rounds are saved in a temporary folder." Not why you chose it, and not which flag it tripped; the user asks if they want the reason. What the user will notice is part of the decision, not a reason: "The app moves through pages with a cursor, so it cannot jump straight to page 7."
- **A looked-up fact is a decision too.** Say what you found and where: "The API is served under `/api/v1` (from `routes.ts`)." You may have misread it.
- **So is your reading of an unclear answer.** When the user's words could mean two things and you picked one, show the one you picked.
- **A decision that depends on an open question waits.** If it only matters for one answer, leave it for a later round, or put it in that option's description.
- **Wait for a confirmation.** Decisions are part of the round, and the user confirms or changes them before you act on them. When a round has questions, its decisions go in the same round, above the questions. When there are no questions, still show the decisions as a round with `round.py open`, using a draft whose `questions` list is empty, and wait for it like any other round.
- **Leave out the trivial.** Implementation details nobody would ever have asked about — a variable name, a loop — are not decisions. A decision is something you would otherwise have asked.

### Facts you cannot reach

**Self-answerable** and **Fact, not decision** count only for facts you can reach. Some facts that change the work are out of reach: how another team's service behaves, what the user's logs show, a system you have no access to. For those:

- **A safe assumption exists** → make it a decision, and say it is an assumption and why you cannot check it: "I assume the payments service accepts an `Idempotency-Key` header. Its docs are not in this repo."
- **No safe assumption exists** → ask it as a question in the round. Give the likely answers as options, such as "Yes", "No" and "I don't know", and say in each option's description what you will do in that case.
- **Access or data only the user has** — a token, a list of devices, a URL → ask it as a question whose options are the ways forward, such as "I'll give you read access" and "Build it with sample rooms for now". The user can type a list in the own-words box. Never ask for a secret on the page; ask the user to put it in an environment variable or a file, and to tell you where.

## Rounds

A round is every question you can ask now, shown together, plus the decisions you made since the last round.

- **Ask the frontier.** The frontier is every open question whose answer does not depend on another open question. Ask it all in one round. A question that depends on an answer you have not heard yet waits for a later round.
- **At most 5 questions.** More than that and the user skims. The rest wait for the next round, most important first.
- **IDs never repeat.** Questions are Q1, Q2… and decisions D1, D2…, counting on across the whole session, so "Q4" means one thing for good. `round.py` gives them in draft order, continuing from the last round, so you know them before you run it and can use them in the round's own text.
- **Approving a document is a round too.** When the user must approve something you wrote — a requirement, a plan, a restatement — ask it as one question with the text in `document` (see Approving a document).

## The shape of one question

Each question in the draft has these parts. The page shows them in this order.

| Field       | Shown as     | What it holds                                                                                                                   |
| ----------- | ------------ | ------------------------------------------------------------------------------------------------------------------------------- |
| `title`     | The heading  | The question itself, one decision, ending with "?".                                                                             |
| `eli5`      | In short     | At most 2 short sentences: what the problem is, explained to a smart 10-year-old. No jargon.                                    |
| `details`   | More detail  | Full sentences: why it matters, what depends on the answer, how the options differ.                                             |
| `options`   | Option cards | 2 or 3, best first. Each has a `label`, a `description` (what it means in practice, why you would pick it, what it costs), and `previews`. |
| `recommend` | Recommended  | The letter of the option you would pick.                                                                                        |
| `why`       | Why A        | One or two sentences on why that option.                                                                                        |
| `document`  | The document | Optional. Markdown the user must read to answer, such as a requirement to approve. Shown in full, between More detail and the options. |

Think of every reasonable answer, then keep only the top 3. Never offer an option you already know is absurd; if one option is absurd, the question scores 3 and becomes a decision. Each option answers the question as asked; it never smuggles in a second decision. The page always lets the user answer in their own words, so never add a "none of these" option.

## Approving a document

Never print a summary in the terminal and ask "is this right?". Put the whole text in the question's `document`, so the user reads it on the page and answers like any other question.

- **Two options.** A is "Yes, use it as written". B is "No, change it", and its description tells the user to write what to change in their own words or in the note. Recommend A.
- **The title says what is approved**: "Is this requirement right?".
- **Only A with nothing else written is an approval.** An own-words answer, a note, or a question back means the user wants changes or has questions. Apply the changes, answer the questions, and ask anything you still need in the next round. When the text changed, show the new version in a new approval question in that round. Repeat until the user approves.

## Plain English

The user reads English as a second language. Unclear writing costs them more than it costs you to fix it.

- **Full sentences.** Each one has a subject and a verb and ends with a full stop. No note-style fragments, and no arrows or slashes standing in for words.
- **Short sentences.** At most 25 words in `eli5`, at most 30 elsewhere. `round.py` rejects longer ones.
- **Everyday words.** No idioms, no slang, and no phrasal verbs with a hidden meaning ("roll out", "spin up", "bake in"). Say "release", "start", "include".
- **Explain each technical term** the first time, in a few words, unless the user used it first.
- **Name things the way the user sees them**: "the settings page", not `SettingsController`, unless the code itself is the subject.

| Bad                                      | Good                                                                                       |
| ---------------------------------------- | ------------------------------------------------------------------------------------------ |
| "Retry cfg — code vs yaml vs admin UI?"  | "Calls to the orders API sometimes fail. We retry them, and the limit must live somewhere." |
| "Perf hit on cold start, meh DX."        | "The app starts about 2 seconds slower. Developers also have to restart it after each change." |

## Previews

A preview shows what the user gets with each option, so they compare results, not descriptions.

- **When.** Give each option a preview whenever it leads to something the user can see, call, run or read. Skip previews only when no option has anything like that, as in "Which task first?".
- **Same kind across options**, so the cards compare side by side: three screens, or three API calls.
- **Real names.** Use the project's real endpoints, function names, paths, fields and sample data. Read the code first. A preview with invented names misleads.
- **Can't see the real thing?** When the real screen or data is out of reach, a plain sketch with sample values is still better than nothing. Say so in the caption: "Sketch with sample rooms; the real sensors are not readable from here."
- **Don't answer one question in another's preview.** When another open question decides some content, use neutral placeholders there, such as grey bars.
- **Only the part that changes.** The call and its result, the changed lines of the config — not the whole file. Aim for 15 lines or fewer.
- **Several per option is fine** when the answer shows up in two places, such as a screen and the API call behind it.

| Kind    | Use it for                                                       | Keys                                                     |
| ------- | ---------------------------------------------------------------- | -------------------------------------------------------- |
| `ui`    | A screen or a component, drawn as real HTML in a white frame with no padding | `html` (inline styles, its own padding and background; no scripts), `alt` |
| `image` | A screenshot or diagram that already exists as a file            | `path` (png, jpg, gif, webp, svg), `alt`                 |
| `http`  | A REST call and its response                                     | `method`, `path`, and `headers`, `body`, `status`, `response_headers`, `response` |
| `cli`   | A command and what it prints                                     | `command` (one command line, or a list of whole command lines — not argv words), `output` |
| `code`  | A function call and what it returns, a config file, a data shape | `code`, `lang`                                           |
| `diff`  | A change to an existing file                                     | `file`, `diff` (lines starting with `+`, `-` or a space) |
| `text`  | A message the user reads: an error, an email, a notification, a log line | `text`                                           |

Every kind also takes a `caption`, which replaces the default label above the preview ("REST call", "Command"). Use it to say what the preview is: "Function call", "SMS the user gets", "Change to `config/http.yaml`".

## Asking a round

Every round goes through `scripts/round.py` in this skill's directory (`~/.agents/skills/questions/scripts/round.py`; it needs `python3`). It checks the round against the rules above, gives the IDs, and shows the round the same way whichever agent wrote it. Its full usage and the draft's JSON shape are at the top of the file.

1. **Start a session** on the first round of the conversation: `round.py new` prints a folder. Keep using it for every later round, so the IDs keep counting.
2. **Write the round as JSON**, in any file you can write, or pass it on stdin with `-` as the draft path. An image path in a preview is relative to the draft file, or to the current folder for stdin.
3. **Show it**: `round.py open <session> <draft.json>`. When it lists problems, fix them all and run it again. It opens the page in the user's browser; if a page from this session is already open, that page loads the new round by itself.
4. **Put its stdout in your reply exactly as printed.** It is the short version of the round, with the page link. The lines on stderr start with `note:` and are for you only; leave them out. Anything else you need to tell the user goes before the round, in a sentence or two.
5. **Wait for the answer**: `round.py wait <session>`. If your agent can run a command in the background and be woken when it exits, run it that way and end your turn. Otherwise run it in the foreground with `--timeout` below your tool's time limit, and run it again whenever it exits with 124.

The user can answer on the page or in the terminal. When they reply in the terminal, save the reply with `round.py record <session> "<their reply>"`: the page then shows the round as answered, and a running `wait` exits with it.

Where no browser can open, `open` prints the whole round instead of the short version. Put that in your reply, wait for the user's answer in the terminal, and save it with `record`.

Never open a new round while one is unanswered; `open` closes the unanswered round without an answer.

## After the answers

`wait` prints each answer next to its question. Handle each one:

- **An option** — act on it.
- **Their own words** — use their words. If they change earlier answers, say so.
- **A changed decision** — apply the change, and redo any work that was built on the old decision.
- **"ok", Submit or Confirm with nothing changed** — every recommendation and decision stands.
- **A question back at you** — answer it. If it shows the question missed the mark, rework the question and ask it again in the next round.
- **"You decide"** — take your recommendation and list it as a decision in the next round.
- **Anything else they wrote** (`Also said`) — treat it as a message from the user.

## Never

- Never ask a question that scores 3 or more on the dumbness score. Decide it and show the decision.
- Never decide in place of a question without showing the decision.
- Never act on a decision before the user confirms its round.
- Never ask for a fact you can look up.
- Never ask anything outside a round, not even a yes-or-no check of a summary. A question in plain text next to the round is one the page cannot answer.
- Never ask a question whose answer does not change the work.
- Never bundle several decisions into one question.
- Never put two questions in one round when one answer depends on the other.
- Never present more than 3 options, or an option you already know is absurd.
- Never invent names in a preview when you can read the real ones.
- Never write a round by hand. Always show it with `round.py`, and put its output in your reply as printed.
