---
name: requirement
description: Turn a fuzzy, half-formed requirement into a sharp, scoped requirement document by asking the user questions in rounds. Only use when the user explicitly runs the /requirement command; never trigger on your own.
disable-model-invocation: true
---

# Requirement

This skill is requirement analysis. The user arrives with a fuzzy requirement — half a sentence, a feeling, a "we should probably…" — and the skill walks it back and forth with them until it is a sharp requirement with a clear scope, then documents it.

Three rules hold the whole skill up. Everything below is detail.

1. **Ask about the requirement, never about implementation.** The user decides what it must do. How to build it is asked later, in `/implement`.
2. **Every question passes the `questions` skill.** It owns the dumbness score, decisions, rounds, the shape of one question, and previews. This skill adds only what is requirement-specific.
3. **One decision per question.** A round may hold several questions, but never two decisions in one question.

## Requirement or implementation?

The test for every question:

> Would this answer still matter if we threw away every line of code and rebuilt it with different tools?

Yes → requirement, ask it. No → implementation, which `/implement` asks; leave it out of this session.

| Question                                                                   | Verdict        |
| -------------------------------------------------------------------------- | -------------- |
| "How does the user start a recording — hotkey, command, or tray icon?"     | Requirement    |
| "OBS or ffmpeg?"                                                           | Implementation |
| "If the app crashes mid-recording, should the half-finished file survive?" | Requirement    |
| "SQLite or a JSON file for settings?"                                      | Implementation |
| "Where do recordings get saved, and can the user change it?"               | Requirement    |

When a tool choice leaks into the user's world, rewrite it as the consequence they feel. Not "ffmpeg or OBS?" but "Is it OK if the user has to install another program first, or must this work on its own?"

## Running the session

1. **Restate the fuzzy requirement** in one or two sentences and ask whether the restatement is right, as an approval question in the first round (see the `questions` skill's Approving a document). If it is too fuzzy to even restate, the restatement attempt _is_ the first question.
2. **Grill breadth-first.** Sweep the whole space before going deep on any corner; depth on a corner that later gets cut is wasted. Cover at least: who uses it, what "done" looks like and how anyone would observe it, what it must do, what it must never do, what happens on failure, and what is explicitly out of scope.
3. **Track the answers visibly.** After each answer, briefly note what is now decided and what has been ruled out.
4. **Stop when nothing is left that only the user can answer.**

## Documenting the requirement

When the requirement is clear, first **summarize it back in full** — every section of the document below, as it will be written — and ask the user to approve it on the page, following the `questions` skill's Approving a document: one question, "Is this requirement right?", with the full summary as its `document`. Do not print the summary in the terminal.

When the user asks for changes or asks questions, update the summary, answer them, and ask any new questions in the next round, with the updated summary as a new approval question in that round. Write nothing down until the user picks "Yes" with nothing else written.

Then write it to `.ship/<goal>/requirement/requirement.md` under the repo root, where `<goal>` is a short kebab-case description of what we are trying to achieve (e.g. `record-screen-demos`). This is the only place the requirement lives; never ask where to keep it, and never put it in a ticket. `.ship/` is local working state, never committed: before writing anything under it, create `.ship/.gitignore` containing `*` if it is missing, so git ignores the directory in every checkout.

```markdown
# <Title>

## Goal

<What "done" looks like, in one or two lines.>

## Requirements

- <requirement in the user's own words, one per line>

## Acceptance criteria

- <observable outcome that proves a requirement is met — something a person or a check can see or run, not an intention. At least one per requirement.>

## Out of scope

- <thing the user ruled out> — <why>

## Constraints

<non-negotiables the user stated: platforms, compatibility, deadlines. "None" if none.>

## Open questions

<only unknowns that depend on something outside this session — a third party, a future event, a decision the user explicitly deferred. "None" if none.>
```

## Handing off to the next step

When `/ship` is driving this skill, skip this section — `/ship` moves on by itself.

Once the requirement document is saved, the workflow's next step is `/implement <goal>`, where `<goal>` is the goal's directory name.

1. **Tell the user** the next step: run `/implement <goal>`.
2. **Copy the command to the clipboard** so the user can paste it: run `printf '%s' '/implement <goal>' | wl-copy` (Wayland; fall back to `xclip -selection clipboard` or `xsel --clipboard` when wl-copy is unavailable).
3. **Confirm the copy worked** — say the command is on the clipboard.

## Never

- Never run unless the user explicitly invoked this skill or `/ship`.
- Never ask an implementation question.
- Never ask a question that scores 3 or more on the `questions` skill's dumbness score.
- Never bundle multiple decisions into one question's options — each option must answer the question as asked, not add extra scope rulings on top.
- Never break a `questions` skill rule — the dumbness score, decisions, rounds, the option cap, or previews.
- Never document before the user has approved the full summary on the page.
- Never leave an open question in the document that could have been asked and answered during the session.
