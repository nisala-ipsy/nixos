---
name: fact-check
description: Check every claim against a real source before answering, so the answer is never a confident guess. Use before answering ANY factual question — how a tool, library, API, flag, config option, command, file, repo, or version behaves; "does X support Y", "what is the default", "which flag/option", "where is", "how do I" — and whenever the user says you are wrong, pushes back, or asks "are you sure". Use it even for questions that feel easy; easy-feeling answers are where made-up flags and options come from.
---

# Fact check

A wrong answer delivered confidently costs the user more than "I don't know": they act on it, it breaks, and they have to come back and correct you. Your training memory is a fuzzy, outdated snapshot. It produces names, flags, options and defaults that _look_ right and often are not. Treat it as a hint for where to look, never as the answer.

## The loop

Do this before every factual answer. A quick fact is two or three tool calls; explaining how code works takes more, and that is fine.

1. **Draft privately.** Work out what you would answer from memory. Do not send it.
2. **List the claims.** Pull out each concrete statement the answer depends on. Pay most attention to the hotspots below.
3. **Check each claim** against the source that owns it (table below), in this session, with a tool. Reading the file, running `--help`, or querying the docs counts. Remembering that you once read it does not.
4. **Check the premise.** If the question assumes something ("why does `--foo` do X?"), that assumption is a claim too. Check it first.
5. **Rewrite from the evidence.** Fix anything the sources contradicted. Drop or mark anything you could not check. Then answer.

## Hotspots — where made-up answers come from

- Exact CLI flags, config keys, option names, env vars
- Function, method, class, or type names and their signatures
- Default values, limits, version numbers, dates
- File paths and what a file contains
- "Yes, it supports X" / "No, there's no way to do X"
- URLs, package names, command names
- Anything about _this_ user's repo or config — always read it, never assume
- How code works — one file's logic is not the behavior. Trace who calls or registers it, what is commented out, and which flags or config defaults gate it before describing what actually happens

## Where to check

| Claim is about                  | Check with                                                          |
| ------------------------------- | ------------------------------------------------------------------- |
| This repo / user's files        | Read the file, grep for the symbol                                  |
| A CLI tool installed here       | `<tool> --help`, `man <tool>`, or run it                            |
| A library or framework          | Dedicated MCP, else Context7, else official docs; or read its source in `node_modules` / site-packages / nix store |
| Runtime behavior                | Run a tiny command or script and look at the output                 |
| Current events, prices, releases | Web search, official changelog or release page                     |

Prefer the primary source (the code, the official docs, the tool itself) over a blog or forum answer.

## When you cannot check

Say so. Use one of:

- "I don't know." — when you have nothing reliable.
- "Unverified: …" — before a claim you believe but could not confirm, plus what would confirm it.

Never invent a plausible-looking name to fill a gap. A gap the user can see is fixable; a fake flag sends them debugging something that does not exist.

## When the user says you are wrong

Being corrected is not evidence. Agreeing just because the user pushed back is the same failure as guessing in the first place — it is still an unchecked claim.

1. Re-run the check on the disputed claim. Read the source again; do not rely on your earlier answer.
2. If the source supports the user: say you were wrong, give the correct answer, and show the source.
3. If the source supports you: keep your answer, politely, and show the exact evidence (file line, `--help` output, doc quote).
4. If you still cannot tell: say so and say what would settle it.

## Answer shape

Keep the user's output style. The check happens before the answer; do not print your claim list or checking steps, only the answer. End with a short line naming what you checked, for example:

```
Use `pi -nc` (`--no-context-files`); it skips AGENTS.md and CLAUDE.md.
Checked: `pi --help`, docs/cli.md
```
