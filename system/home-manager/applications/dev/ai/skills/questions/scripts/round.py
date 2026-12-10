#!/usr/bin/env python3
"""Ask the user a round of questions on a local web page, and wait for the answers.

Usage:
  round.py new
  round.py open [--text | --no-browser] <session> <draft.json | ->
  round.py wait [--timeout <seconds>] <session>
  round.py record <session> <answer text>

new     creates a session folder in the temp directory and prints its path.
        Use one session for the whole conversation, so IDs keep counting.

open    checks the draft (a file, or - for stdin) and exits 1 with every
        problem listed when it breaks a rule. Otherwise it numbers the
        draft's questions and decisions after the ones in earlier rounds,
        saves it as round-<n>.json in the session, and shows it: it starts
        the session's page server when it is not running, then opens the
        page in the browser, or leaves it to a tab that is already open,
        which loads the new round by itself. stdout is the short version of
        the round as Markdown: put it in your reply as it is. stderr is notes
        for you, each starting with "note:". Where no browser can open (no
        display, or --text), stdout is the whole round as Markdown instead,
        and the user answers in the terminal. With --no-browser, the page
        starts but no browser opens; the link is in the output.

wait    blocks until the open round is answered, by Submit on the page or by
        `record`, then prints the answers. Run it in the background when your
        agent can be woken when a command exits; otherwise in the foreground
        with --timeout below your tool's time limit, and again on exit 124.

record  saves an answer the user typed in the terminal as the answer to the
        open round. A running `wait` then exits with it, and the page shows
        the round as answered.

Draft shape (`decisions` and `previews` are optional). A draft with no
questions shows only its decisions: `open` prints them, opens no page, and
there is nothing to wait for.

  {
    "decisions": ["Rounds are saved in a temporary folder."],
    "questions": [
      {
        "title": "How do we tell rounds apart?",
        "eli5": "Each round starts again at Q1. So one ID can mean two questions.",
        "details": "Full sentences that explain the choice and what depends on it.",
        "options": [
          {"label": "Numbers keep counting", "description": "What it means, why pick it, what it costs.",
           "previews": [{"kind": "cli", "command": "acme ask", "output": "Q4 B"}]},
          {"label": "Round inside the ID", "description": "..."}
        ],
        "recommend": "A",
        "why": "Replies stay short and IDs never clash."
      }
    ]
  }

A question may also carry a "document": Markdown the user must read to answer
it, such as a requirement or a plan to approve. The page shows it in full,
between the explanation and the options.

Option letters (A, B, C) follow the order of `options`. IDs (Q4, D8) are given
by the script. Preview kinds and their keys (`caption` is optional for all):

  ui     html, alt                 an HTML fragment in a white frame with no padding; no scripts run
  image  path, alt                 png, jpg, gif, webp or svg; relative to the draft
  http   method, path              + headers, body, status, response_headers, response
  cli    command                   + output; command is one command line, or a list of
                                   whole command lines shown one per line (not argv)
  code   code                      + lang; a function call, a config file, a data shape
  diff   file, diff                unified diff lines starting with +, - or a space
  text   text                      a message the user reads: an error, an email, a log line
"""

import argparse
import base64
import html
import http
import json
import mimetypes
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

MAX_QUESTIONS = 5
LETTERS = "ABC"
ELI5_SENTENCES = 2
ELI5_WORDS = 25
SENTENCE_WORDS = 30
TITLE_CHARS = 90
LABEL_CHARS = 70
IDLE_EXIT_SECONDS = 3600
TAB_FRESH_SECONDS = 5
SERVER_START_SECONDS = 5

PREVIEW_KEYS = {
    "ui": ({"html", "alt"}, set()),
    "image": ({"path", "alt"}, set()),
    "http": ({"method", "path"}, {"headers", "body", "status", "response_headers", "response"}),
    "cli": ({"command"}, {"output"}),
    "code": ({"code"}, {"lang"}),
    "diff": ({"file", "diff"}, set()),
    "text": ({"text"}, set()),
}
CAPTIONS = {
    "ui": "Rendered UI",
    "image": "Image",
    "http": "REST call",
    "cli": "Command",
    "code": "Code",
    "diff": "Change",
    "text": "Message",
}
IMAGE_TYPES = {".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg"}


class Problem(Exception):
    """A mistake in how the script was called; the message says how to fix it."""


# ---------------------------------------------------------------- session files


def load_session(session):
    """Return the session's metadata, or raise Problem when it is not a session."""
    try:
        with open(os.path.join(session, "session.json")) as f:
            return json.load(f)
    except FileNotFoundError:
        raise Problem(f"{session} is not a session folder; create one with `round.py new`.") from None


def save_json(path, data):
    """Write JSON atomically, so a reader never sees half a file."""
    tmp = f"{path}.{os.getpid()}.tmp"
    with open(tmp, "w") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
    os.replace(tmp, path)


def round_numbers(session):
    """Return the numbers of the rounds saved in the session, in order."""
    numbers = []
    for name in os.listdir(session):
        match = re.fullmatch(r"round-(\d+)\.json", name)
        if match:
            numbers.append(int(match.group(1)))
    return sorted(numbers)


def load_round(session, n):
    with open(os.path.join(session, f"round-{n}.json")) as f:
        return json.load(f)


def answer_path(session, n):
    return os.path.join(session, f"round-{n}.answer.json")


def load_answer(session, n):
    """Return the round's answer, or None while it is open."""
    try:
        with open(answer_path(session, n)) as f:
            return json.load(f)
    except FileNotFoundError:
        return None


def write_answer(session, n, data):
    """Save the round's answer unless it already has one; return whether it was saved.

    The page and `record` can race, so the file is created with a hard link,
    which fails when the answer already exists.
    """
    final = answer_path(session, n)
    tmp = f"{final}.{os.getpid()}.{threading.get_ident()}.tmp"
    with open(tmp, "w") as f:
        json.dump(data, f, indent=2, ensure_ascii=False)
    try:
        os.link(tmp, final)
        return True
    except FileExistsError:
        return False
    finally:
        os.unlink(tmp)


def current_round(session):
    numbers = round_numbers(session)
    return numbers[-1] if numbers else None


# ---------------------------------------------------------------- draft checks


def sentences(text):
    """Split prose into sentences; code in backticks counts as one word."""
    plain = re.sub(r"`[^`]*`", "code", text.strip())
    return [s for s in re.split(r"(?<=[.!?])\s+", plain) if s]


def check_prose(problems, where, text, max_sentences=None, max_words=SENTENCE_WORDS):
    """Check that text is full, short sentences, the way a non-native reader needs it."""
    if not isinstance(text, str) or not text.strip():
        problems.append(f"{where}: missing; write it as full sentences.")
        return
    if not re.search(r"[.!?)\"'”]$", text.strip()):
        problems.append(f"{where}: end it with a full stop; write full sentences, not notes.")
    parts = sentences(text)
    if max_sentences and len(parts) > max_sentences:
        problems.append(f"{where}: {len(parts)} sentences; use at most {max_sentences}.")
    for sentence in parts:
        words = len(sentence.split())
        if words > max_words:
            problems.append(
                f'{where}: a sentence has {words} words (limit {max_words}); split it: "{sentence[:60]}..."'
            )


def check_keys(problems, where, obj, required, optional=frozenset()):
    """Check an object's keys; return False when it is not an object at all."""
    if not isinstance(obj, dict):
        problems.append(f"{where}: must be an object.")
        return False
    for key in sorted(required - obj.keys()):
        problems.append(f'{where}: missing "{key}".')
    for key in sorted(obj.keys() - required - optional):
        problems.append(f'{where}: unknown key "{key}".')
    return True


def check_short(problems, where, text, limit):
    if not isinstance(text, str) or not text.strip():
        problems.append(f"{where}: missing.")
    elif len(text) > limit:
        problems.append(f"{where}: {len(text)} characters; keep it under {limit}.")


def check_preview(problems, where, preview, base):
    if not isinstance(preview, dict) or preview.get("kind") not in PREVIEW_KEYS:
        kinds = ", ".join(PREVIEW_KEYS)
        problems.append(f'{where}: needs a "kind", one of {kinds}.')
        return
    kind = preview["kind"]
    required, optional = PREVIEW_KEYS[kind]
    if not check_keys(problems, where, preview, required | {"kind"}, optional | {"caption"}):
        return
    strings = {"html", "alt", "path", "method", "output", "code", "lang", "file", "diff", "text", "caption"}
    for key in strings & preview.keys():
        if not isinstance(preview[key], str) or not preview[key].strip():
            problems.append(f'{where}: "{key}" must be a non-empty string.')
    if kind == "cli":
        command = preview.get("command")
        if not (
            isinstance(command, str)
            and command.strip()
            or isinstance(command, list)
            and command
            and all(isinstance(c, str) and c.strip() for c in command)
        ):
            problems.append(f'{where}: "command" must be a string or a list of strings.')
        elif isinstance(command, list) and len(command) > 1 and not any(" " in c.strip() for c in command):
            problems.append(
                f'{where}: "command" looks like one command split into words; '
                f'pass it as one string, like "{" ".join(command)}". A list is for several whole command lines.'
            )
    if kind == "http":
        if "status" in preview and not (isinstance(preview["status"], int) and 100 <= preview["status"] <= 599):
            problems.append(f'{where}: "status" must be an HTTP status number, like 201.')
        for key in ("headers", "response_headers"):
            headers = preview.get(key, {})
            if not isinstance(headers, dict) or not all(isinstance(v, str) for v in headers.values()):
                problems.append(f'{where}: "{key}" must map names to strings.')
    if kind == "image" and isinstance(preview.get("path"), str):
        path = os.path.join(base, os.path.expanduser(preview["path"]))
        if os.path.splitext(path)[1].lower() not in IMAGE_TYPES:
            problems.append(f"{where}: {preview['path']} is not a png, jpg, gif, webp or svg file.")
        elif not os.path.isfile(path):
            problems.append(f"{where}: {path} does not exist.")


def check_draft(draft, base):
    """Return every rule the draft breaks, so they can all be fixed in one pass."""
    problems = []
    if not check_keys(problems, "draft", draft, {"questions"}, {"decisions"}):
        return problems
    decisions = draft.get("decisions", [])
    if not isinstance(decisions, list):
        problems.append("decisions: must be a list of sentences.")
    else:
        for i, decision in enumerate(decisions, 1):
            check_prose(problems, f"decisions[{i}]", decision, max_sentences=2)
    questions = draft["questions"]
    if not isinstance(questions, list) or len(questions) > MAX_QUESTIONS:
        problems.append(f"questions: must be a list of at most {MAX_QUESTIONS}; ask the rest in the next round.")
        return problems
    if not questions and not decisions:
        problems.append("draft: has no questions and no decisions, so there is nothing to show.")
    for i, q in enumerate(questions, 1):
        where = f"questions[{i}]"
        required = {"title", "eli5", "details", "options", "recommend", "why"}
        if not check_keys(problems, where, q, required, {"document"}):
            continue
        if "document" in q and (not isinstance(q["document"], str) or not q["document"].strip()):
            problems.append(f'{where}.document: must be non-empty Markdown.')
        check_short(problems, f"{where}.title", q["title"], TITLE_CHARS)
        if isinstance(q["title"], str) and not q["title"].rstrip().endswith("?"):
            problems.append(f"{where}.title: ask it as a question, ending with ?.")
        check_prose(problems, f"{where}.eli5", q["eli5"], max_sentences=ELI5_SENTENCES, max_words=ELI5_WORDS)
        check_prose(problems, f"{where}.details", q["details"])
        check_prose(problems, f"{where}.why", q["why"])
        options = q["options"] if isinstance(q["options"], list) else []
        if not 2 <= len(options) <= len(LETTERS):
            problems.append(f"{where}.options: give 2 or 3 options, best first.")
        for j, option in enumerate(options[: len(LETTERS)]):
            owhere = f"{where}.options[{LETTERS[j]}]"
            if not check_keys(problems, owhere, option, {"label", "description"}, {"previews"}):
                continue
            check_short(problems, f"{owhere}.label", option["label"], LABEL_CHARS)
            check_prose(problems, f"{owhere}.description", option["description"])
            previews = option.get("previews", [])
            if not isinstance(previews, list):
                problems.append(f"{owhere}.previews: must be a list.")
                continue
            for k, preview in enumerate(previews, 1):
                check_preview(problems, f"{owhere}.previews[{k}]", preview, base)
        if options and q["recommend"] not in LETTERS[: len(options)]:
            problems.append(f'{where}.recommend: must be the letter of one option, like "A".')
    return problems


def build_round(session, draft, base, n, mode):
    """Give the draft its round number and IDs, and copy its images into the session."""
    q_count = d_count = 0
    for m in round_numbers(session):
        earlier = load_round(session, m)
        q_count += len(earlier["questions"])
        d_count += len(earlier["decisions"])
    assets = os.path.join(session, "assets")
    questions = []
    for i, q in enumerate(draft["questions"]):
        qid = f"Q{q_count + i + 1}"
        options = []
        for j, option in enumerate(q["options"]):
            previews = []
            for k, preview in enumerate(option.get("previews", [])):
                preview = dict(preview)
                if preview["kind"] == "image":
                    source = os.path.join(base, os.path.expanduser(preview["path"]))
                    os.makedirs(assets, exist_ok=True)
                    name = f"{qid}-{LETTERS[j]}-{k + 1}{os.path.splitext(source)[1].lower()}"
                    shutil.copyfile(source, os.path.join(assets, name))
                    preview["asset"] = name
                previews.append(preview)
            options.append({**option, "letter": LETTERS[j], "previews": previews})
        questions.append({**q, "id": qid, "options": options})
    decisions = [{"id": f"D{d_count + i + 1}", "text": text} for i, text in enumerate(draft.get("decisions", []))]
    return {"round": n, "mode": mode, "decisions": decisions, "questions": questions}


# ---------------------------------------------------------------- Markdown


def recommended(q):
    return next(o for o in q["options"] if o["letter"] == q["recommend"])


def reply_hint(rnd):
    if not rnd["questions"]:
        return f'Reply like "{rnd["decisions"][0]["id"]}: <your change>" to change one.'
    first = rnd["questions"][0]
    example = f"{first['id']} {first['recommend']}"
    if rnd["decisions"]:
        example += f", {rnd['decisions'][0]['id']}: <your change>"
    return f'Reply like "{example}". "ok" accepts every recommendation and decision.'


def decisions_markdown(rnd):
    if not rnd["decisions"]:
        return []
    lines = ["**Decisions I made**", ""]
    lines += [f"- **{d['id']}.** {d['text']}" for d in rnd["decisions"]]
    return lines + [""]


def short_markdown(rnd, url):
    """The round as the user sees it in the terminal next to the page."""
    lines = [f"**Round {rnd['round']}.** The full round, with previews, is open at {url}", ""]
    lines += decisions_markdown(rnd)
    for q in rnd["questions"]:
        lines.append(f"**{q['id']}. {q['title']}** {q['eli5']}")
        if q.get("document"):
            lines.append("_The document to read is on the page._")
        for o in q["options"]:
            mark = " *(recommended)*" if o["letter"] == q["recommend"] else ""
            lines.append(f"- **{o['letter']}.** {o['label']}{mark}")
        lines.append("")
    lines.append(f"Answer on the page, or here. {reply_hint(rnd)}")
    return "\n".join(lines)


def fence(lang, body):
    ticks = "````" if "```" in body else "```"
    return f"{ticks}{lang}\n{body.rstrip()}\n{ticks}"


def as_text(value):
    return value if isinstance(value, str) else json.dumps(value, indent=2, ensure_ascii=False)


def status_line(status):
    try:
        return f"{status} {http.HTTPStatus(status).phrase}"
    except ValueError:
        return str(status)


def preview_markdown(p):
    caption = p.get("caption") or (f"Change to {p['file']}" if p["kind"] == "diff" else CAPTIONS[p["kind"]])
    kind = p["kind"]
    if kind == "ui":
        return f"_{caption}: {p['alt']} (shown on the page only)_"
    if kind == "image":
        return f"_{caption}: {p['alt']} ({p['path']})_"
    if kind == "http":
        request = [f"{p['method'].upper()} {p['path']}"]
        request += [f"{k}: {v}" for k, v in p.get("headers", {}).items()]
        if "body" in p:
            request += ["", as_text(p["body"])]
        if {"status", "response_headers", "response"} & p.keys():
            request += [""]
            if "status" in p:
                request.append(f"→ {status_line(p['status'])}")
            request += [f"{k}: {v}" for k, v in p.get("response_headers", {}).items()]
            if "response" in p:
                request.append(as_text(p["response"]))
        return f"{caption}:\n{fence('http', chr(10).join(request))}"
    if kind == "cli":
        commands = p["command"] if isinstance(p["command"], list) else [p["command"]]
        body = "\n".join(f"$ {c}" for c in commands)
        if p.get("output"):
            body += "\n" + p["output"]
        return f"{caption}:\n{fence('console', body)}"
    if kind == "code":
        return f"{caption}:\n{fence(p.get('lang', ''), p['code'])}"
    if kind == "diff":
        return f"{caption}:\n{fence('diff', p['diff'])}"
    quoted = "\n".join(f"> {line}" if line else ">" for line in p["text"].splitlines())
    return f"{caption}:\n{quoted}"


def full_markdown(rnd):
    """The whole round, for a terminal with no browser to open."""
    lines = [f"**Round {rnd['round']}**", ""]
    lines += decisions_markdown(rnd)
    for q in rnd["questions"]:
        lines += [f"### {q['id']}. {q['title']}", "", f"**In short:** {q['eli5']}", ""]
        lines += [f"**More detail:** {q['details']}", ""]
        if q.get("document"):
            lines += ["---", "", q["document"].strip(), "", "---", ""]
        for o in q["options"]:
            mark = " (recommended)" if o["letter"] == q["recommend"] else ""
            lines += [f"**{o['letter']}. {o['label']}{mark}**", o["description"], ""]
            for p in o["previews"]:
                lines += [preview_markdown(p), ""]
        lines += [f"➡️ I recommend **{q['recommend']}**. {q['why']}", ""]
    lines.append(reply_hint(rnd))
    return "\n".join(lines)


def answer_text(rnd, answer):
    """The answer as the agent reads it from `wait`."""
    n = rnd["round"]
    if answer["source"] == "terminal":
        return f"Round {n} was answered in the terminal:\n{answer['text']}"
    if answer["source"] == "closed":
        return f"Round {n} was closed without an answer."
    if answer["source"] == "none":
        return f"Round {n} had only decisions, so there was nothing to answer."
    lines = [f"Round {n} was answered on the page."]
    for q in rnd["questions"]:
        given = answer["answers"][q["id"]]
        if "text" in given:
            lines.append(f'{q["id"]} ({q["title"]}): in their own words: "{given["text"]}"')
        else:
            option = next(o for o in q["options"] if o["letter"] == given["choice"])
            mark = "your recommendation" if given["choice"] == q["recommend"] else "not your recommendation"
            lines.append(f"{q['id']} ({q['title']}): {option['letter']}. {option['label']} ({mark})")
    changes = answer.get("decisions", {})
    for d in rnd["decisions"]:
        if d["id"] in changes:
            lines.append(f'{d["id"]} changed: "{changes[d["id"]]}"')
    if rnd["decisions"] and len(changes) < len(rnd["decisions"]):
        lines.append("Every other decision: accepted." if changes else "Every decision: accepted.")
    if answer.get("note"):
        lines.append(f'Also said: "{answer["note"]}"')
    return "\n".join(lines)


# ---------------------------------------------------------------- page


CSS = """
:root {
  --bg: #e8ecf1; --panel: #ffffff; --sunk: #f3f5f8; --ink: #18222e; --muted: #566475;
  --line: #cdd5df; --accent: #2b48c9; --accent-soft: #e6eafb; --on-accent: #ffffff;
  --rec: #8a5800; --rec-bg: #fff0d1; --good: #1e7a4c; --bad: #b4372f;
  --term-bg: #1b2430; --term-ink: #d8e0ea; --prompt: #7fd1a8;
  --bar-bg: #18222e; --bar-ink: #f2f5f9;
  color-scheme: light;
}
@media (prefers-color-scheme: dark) {
  :root {
    --bg: #10151c; --panel: #18202a; --sunk: #131a23; --ink: #dde4ec; --muted: #93a1b1;
    --line: #2a3542; --accent: #8ea2ff; --accent-soft: #1f2846; --on-accent: #10151c;
    --rec: #f0b94f; --rec-bg: #2e2512; --good: #5cc28f; --bad: #f08a80;
    --term-bg: #0b1017; --bar-bg: #dde4ec; --bar-ink: #10151c;
    color-scheme: dark;
  }
}
* { box-sizing: border-box; }
html { -webkit-text-size-adjust: 100%; }
body {
  margin: 0; background: var(--bg); color: var(--ink); padding-bottom: 8rem;
  font: 16px/1.55 -apple-system, BlinkMacSystemFont, "Segoe UI", "Noto Sans", Ubuntu, sans-serif;
}
h1, h2 { font-family: "Iowan Old Style", "Palatino Linotype", Palatino, "Book Antiqua", Georgia, serif; font-weight: 600; }
code, pre, .mono { font-family: ui-monospace, "SF Mono", Menlo, Consolas, monospace; }
p code, li code, summary code { font-size: .88em; background: var(--sunk); border: 1px solid var(--line); border-radius: 4px; padding: 0 4px; }
:focus-visible { outline: 3px solid var(--accent); outline-offset: 2px; }
.wrap { max-width: 1180px; margin: 0 auto; padding: 0 16px; }
header { padding: 28px 0 8px; }
header h1 { margin: 0; font-size: 2.4rem; line-height: 1.1; }

.id {
  display: inline-flex; align-items: center; justify-content: center; min-width: 3.2em;
  padding: 1px 8px; border-radius: 6px; border: 1.5px solid currentColor;
  font-weight: 700; font-size: .85rem; font-variant-numeric: tabular-nums;
}

.decisions { margin: 20px 0 28px; background: var(--panel); border: 1px solid var(--line); border-radius: 14px; padding: 18px 20px 8px; }
.decisions h2 { margin: 0 0 8px; font-size: 1.2rem; }
.dec { display: grid; grid-template-columns: auto 1fr auto; gap: 4px 14px; align-items: start; padding: 10px 0; border-top: 1px solid var(--line); }
.dec .id { color: var(--muted); margin-top: 2px; }
.dec p { margin: 0; max-width: 72ch; }
.dec .changed { grid-column: 2 / 4; color: var(--accent); }
.dec button { font: inherit; font-size: .9rem; color: var(--accent); background: none; border: 0; cursor: pointer; padding: 2px 4px; }
.dec input { grid-column: 2 / 4; }
input[type="text"], textarea {
  font: inherit; width: 100%; padding: 8px 10px; border-radius: 8px;
  border: 1px solid var(--line); background: var(--sunk); color: var(--ink);
}
textarea { min-height: 4.5em; resize: vertical; }

.q { background: var(--panel); border: 1px solid var(--line); border-radius: 14px; padding: 22px 20px 20px; margin-bottom: 24px; }
.q-head { display: flex; gap: 12px; align-items: baseline; }
.q-head .id { color: var(--accent); }
.q-head h2 { margin: 0; font-size: 1.6rem; line-height: 1.2; }
.short { font-size: 1.15rem; margin: 12px 0 6px; max-width: 70ch; }
details.more { max-width: 72ch; }
details.more summary { cursor: pointer; color: var(--muted); font-size: .95rem; }
details.more p { margin: 8px 0 0; }
.doc { margin-top: 18px; padding: 6px 22px 10px; border: 1px solid var(--line); border-radius: 12px; background: var(--sunk); max-width: 80ch; }
.doc h3, .doc h4, .doc h5, .doc h6 { font-family: "Iowan Old Style", Palatino, Georgia, serif; margin: 18px 0 6px; }
.doc h3 { font-size: 1.4rem; }
.doc h4 { font-size: 1.15rem; }
.doc p, .doc ul { margin: 6px 0; }
.doc ul { padding-left: 1.3em; }
.doc li { margin: 3px 0; }

.opts { display: grid; grid-template-columns: repeat(auto-fit, minmax(300px, 1fr)); gap: 14px; margin-top: 18px; }
.opt {
  position: relative; display: flex; flex-direction: column; gap: 10px; min-width: 0;
  border: 1.5px solid var(--line); border-radius: 12px; padding: 14px 14px 16px; background: var(--panel);
}
label.opt { cursor: pointer; }
.opt input { position: absolute; opacity: 0; pointer-events: none; }
.opt:has(input:checked), .opt.picked {
  border-color: var(--accent); box-shadow: inset 4px 0 0 var(--accent);
  background: linear-gradient(var(--accent-soft), var(--panel) 90px);
}
.opt:has(input:focus-visible) { outline: 3px solid var(--accent); outline-offset: 2px; }
.q.own-words .opt:has(input:checked) { border-color: var(--line); box-shadow: none; background: var(--panel); }
.opt-head { display: flex; gap: 10px; align-items: baseline; flex-wrap: wrap; }
.letter { font-weight: 800; font-size: 1.05rem; color: var(--accent); }
.tag { font-size: .78rem; font-weight: 600; color: var(--rec); background: var(--rec-bg); border-radius: 999px; padding: 1px 9px; }
.opt > p { margin: 0; font-size: .95rem; }
.why { margin: 14px 0 0; padding: 10px 14px; border-radius: 10px; background: var(--rec-bg); max-width: 80ch; }
.own { margin-top: 14px; max-width: 640px; }
.own label, .note label { display: block; font-size: .9rem; color: var(--muted); margin-bottom: 4px; }
.given { margin: 14px 0 0; padding: 8px 12px; border-radius: 8px; background: var(--accent-soft); max-width: 80ch; }
.note { background: var(--panel); border: 1px solid var(--line); border-radius: 14px; padding: 18px 20px; max-width: 760px; }

.pv-kind { font-size: .8rem; color: var(--muted); margin: 0 0 4px; }
pre { margin: 0; overflow-x: auto; font-size: .82rem; line-height: 1.5; white-space: pre; }
.term { background: var(--term-bg); color: var(--term-ink); border-radius: 9px; padding: 10px 12px; }
.term .p { color: var(--prompt); }
.box { border: 1px solid var(--line); border-radius: 9px; background: var(--sunk); padding: 9px 12px; }
.http { border: 1px solid var(--line); border-radius: 9px; overflow: hidden; background: var(--sunk); }
.http pre { padding: 9px 12px; }
.http pre + pre { border-top: 1px dashed var(--line); }
.verb { font-weight: 700; color: var(--accent); }
.st { font-weight: 700; color: var(--good); }
.st.err { color: var(--bad); }
.diff { padding: 8px 0; }
.diff span { display: block; padding: 0 12px; }
.diff .add { background: color-mix(in srgb, var(--good) 18%, transparent); }
.diff .del { background: color-mix(in srgb, var(--bad) 18%, transparent); }
.msg { margin: 0; border-left: 4px solid var(--line); background: var(--sunk); padding: 10px 14px; border-radius: 0 9px 9px 0; white-space: pre-wrap; }
iframe { display: block; width: 100%; height: 160px; border: 1px solid var(--line); border-radius: 9px; background: #fff; }
figure { margin: 0; }
figure img { display: block; max-width: 100%; height: auto; border-radius: 9px; border: 1px solid var(--line); }

.past { background: var(--panel); border: 1px solid var(--line); border-radius: 14px; margin-bottom: 14px; }
.past > summary { cursor: pointer; padding: 14px 20px; font-size: 1.05rem; }
.past > summary strong { font-family: "Iowan Old Style", Palatino, Georgia, serif; font-size: 1.2rem; }
.past > div { padding: 0 20px 6px; }
.past .q, .past .decisions { border-color: var(--line); background: var(--sunk); }
.earlier { margin-top: 44px; }
.earlier > h2 { font-size: 1.3rem; margin: 0 0 12px; }

.bar { position: fixed; left: 0; right: 0; bottom: 0; background: var(--bar-bg); color: var(--bar-ink); padding: 12px 0; box-shadow: 0 -6px 24px rgba(10, 20, 40, .18); }
.bar .wrap { display: flex; gap: 14px; align-items: center; justify-content: space-between; }
.bar .lbl { font-size: .85rem; opacity: .75; }
.bar .reply { font-size: 1.1rem; font-weight: 600; word-break: break-word; }
.bar button {
  font: inherit; font-weight: 700; border: 0; border-radius: 9px; padding: 10px 18px; cursor: pointer;
  background: var(--accent); color: var(--on-accent); white-space: nowrap;
}
.status { display: flex; gap: 14px; align-items: center; margin: 14px 0 20px; padding: 14px 18px; border-radius: 12px; border: 1px solid var(--line); background: var(--panel); }
.status p { margin: 2px 0 0; color: var(--muted); }
.status.sent { border-color: var(--good); background: color-mix(in srgb, var(--good) 12%, var(--panel)); }
.check { display: inline-flex; align-items: center; justify-content: center; width: 1.6em; height: 1.6em; border-radius: 50%; background: var(--good); color: var(--panel); font-weight: 800; flex: none; }
.status .check { font-size: 1.2rem; }
.bar .lbl.done { opacity: 1; font-size: 1.1rem; font-weight: 700; display: flex; gap: 8px; align-items: center; }
.bar .lbl.done + .reply { font-size: .9rem; font-weight: 400; opacity: .8; }
#current.answered .opt:not(.picked) { opacity: .55; }
.tag.mine { color: var(--good); background: color-mix(in srgb, var(--good) 15%, transparent); }
.bar button:disabled { opacity: .6; cursor: progress; }
[hidden] { display: none !important; }
@media (max-width: 640px) {
  header h1 { font-size: 1.9rem; }
  .q-head h2 { font-size: 1.3rem; }
  .opts { grid-template-columns: 1fr; }
  .bar .wrap { flex-direction: column; align-items: stretch; }
}
@media (prefers-reduced-motion: no-preference) { .opt { transition: border-color .12s, box-shadow .12s; } }
"""

JS = """
(function () {
  var S = JSON.parse(document.getElementById("state").textContent);
  var reply = document.getElementById("reply");
  var lbl = document.getElementById("lbl");
  var submit = document.getElementById("submit");

  // A frame inside a closed earlier round measures 0, so fit it again when the round opens.
  function fit(f) {
    try {
      // scrollHeight never drops below the frame's own height; the box height does.
      var h = Math.ceil(f.contentDocument.documentElement.getBoundingClientRect().height);
      if (h > 0) f.style.height = (h + 2) + "px";
    } catch (e) {}
  }
  document.querySelectorAll("iframe").forEach(function (f) {
    f.addEventListener("load", function () { fit(f); });
    fit(f);
  });
  document.querySelectorAll("details").forEach(function (d) {
    d.addEventListener("toggle", function () { d.querySelectorAll("iframe").forEach(fit); });
  });
  var resizing;
  window.addEventListener("resize", function () {
    clearTimeout(resizing);
    resizing = setTimeout(function () { document.querySelectorAll("iframe").forEach(fit); }, 150);
  });

  function collect() {
    var answers = {}, decisions = {}, parts = [], same = true;
    document.querySelectorAll("#current .q").forEach(function (q) {
      var id = q.dataset.id;
      var own = q.querySelector("[data-own]").value.trim();
      var picked = q.querySelector("input[type=radio]:checked").value;
      q.classList.toggle("own-words", !!own);
      if (own) { answers[id] = { text: own }; parts.push(id + ": " + own); same = false; }
      else { answers[id] = { choice: picked }; parts.push(id + " " + picked); if (picked !== q.dataset.rec) same = false; }
    });
    document.querySelectorAll("#current .dec").forEach(function (d) {
      var v = d.querySelector("input").value.trim();
      if (v) { decisions[d.dataset.id] = v; parts.push(d.dataset.id + ": " + v); same = false; }
    });
    var note = document.getElementById("note-text").value.trim();
    if (note) { parts.push(note); same = false; }
    return { payload: { token: S.token, round: S.round, answers: answers, decisions: decisions, note: note },
             text: same ? "ok" : parts.join(", "), same: same };
  }

  function update() {
    if (!S.open) return;
    var c = collect();
    reply.textContent = c.same ? "Accept every recommendation and decision" : c.text;
  }

  if (S.open) {
    document.querySelectorAll(".chg").forEach(function (b) {
      b.addEventListener("click", function () {
        var input = b.parentElement.querySelector("input");
        input.hidden = !input.hidden;
        b.textContent = input.hidden ? "Change" : "Keep";
        if (input.hidden) input.value = ""; else input.focus();
        update();
      });
    });
    document.addEventListener("input", update);
    document.addEventListener("change", update);
    update();

    submit.addEventListener("click", function () {
      var c = collect();
      submit.disabled = true;
      submit.textContent = "Sending";
      fetch("/answer", { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(c.payload) })
        .then(function (r) { return r.json().then(function (body) { return { ok: r.ok, body: body }; }); })
        .then(function (r) {
          if (r.ok) { location.reload(); return; }
          fail(r.body.error || "The agent did not take the answers.", c.text);
        })
        .catch(function () { fail("The agent cannot be reached.", c.text); });
    });
  }

  function fail(why, text) {
    submit.disabled = false;
    submit.textContent = "Submit answers";
    lbl.textContent = why + " Reply in the terminal with:";
    reply.textContent = text;
  }

  var misses = 0;
  function poll() {
    fetch("/state?tab=1", { cache: "no-store" })
      .then(function (r) { return r.json(); })
      .then(function (s) {
        misses = 0;
        if (s.round !== S.round || s.answered === S.open) location.reload();
      })
      .catch(function () {
        misses += 1;
        if (misses === 4 && !S.open) {
          lbl.textContent = "This session's page has stopped.";
          reply.textContent = "Ask the agent in the terminal to open the next round.";
        }
      });
  }
  setInterval(poll, 1500);
})();
"""

UI_FRAME = (
    '<!doctype html><html><head><meta charset="utf-8"><style>html,body{margin:0}'
    "body{font:15px/1.5 -apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif;"
    "color:#1d2733;background:#fff;display:flow-root}</style></head><body>{html}</body></html>"
)


def esc(text):
    return html.escape(str(text), quote=True)


def prose(text):
    """Escape text and turn `code` spans into <code>."""
    return re.sub(r"`([^`]+)`", r"<code>\1</code>", esc(text))


def paragraphs(text):
    return "".join(f"<p>{prose(p)}</p>" for p in re.split(r"\n\s*\n", text.strip()))


def inline_md(text):
    """Escape text and render `code` and **bold**."""
    return re.sub(r"\*\*([^*]+)\*\*", r"<strong>\1</strong>", prose(text))


def document_html(text):
    """Render the small Markdown a document uses: headings, lists, paragraphs and fenced code."""
    out, para, items, code = [], [], [], None

    def flush():
        if para:
            out.append(f"<p>{inline_md(' '.join(para))}</p>")
            para.clear()
        if items:
            out.append("<ul>" + "".join(f"<li>{inline_md(i)}</li>" for i in items) + "</ul>")
            items.clear()

    for line in text.strip().splitlines():
        if code is not None:
            if line.strip().startswith("```"):
                out.append(f'<pre class="box">{esc(chr(10).join(code))}</pre>')
                code = None
            else:
                code.append(line)
            continue
        stripped = line.strip()
        heading = re.match(r"(#{1,6})\s+(.*)", stripped)
        bullet = re.match(r"[-*]\s+(.*)", stripped)
        if stripped.startswith("```"):
            flush()
            code = []
        elif heading:
            flush()
            level = min(len(heading.group(1)) + 2, 6)
            out.append(f"<h{level}>{inline_md(heading.group(2))}</h{level}>")
        elif bullet:
            if para:
                flush()
            items.append(bullet.group(1))
        elif not stripped:
            flush()
        elif items:
            items[-1] += " " + stripped
        else:
            para.append(stripped)
    if code is not None:
        out.append(f'<pre class="box">{esc(chr(10).join(code))}</pre>')
    flush()
    return f'<div class="doc">{"".join(out)}</div>'


def preview_html(p, session):
    kind = p["kind"]
    caption = p.get("caption") or (f"Change to {p['file']}" if kind == "diff" else CAPTIONS[kind])
    head = f'<div class="pv"><p class="pv-kind">{esc(caption)}</p>'
    if kind == "ui":
        frame = UI_FRAME.replace("{html}", p["html"])
        return (
            f'{head}<iframe sandbox="allow-same-origin" title="{esc(p["alt"])}" srcdoc="{esc(frame)}"></iframe></div>'
        )
    if kind == "image":
        path = os.path.join(session, "assets", p.get("asset", ""))
        try:
            with open(path, "rb") as f:
                data = base64.b64encode(f.read()).decode()
        except OSError:
            return f'{head}<p class="msg">The image {esc(p["path"])} is missing.</p></div>'
        mime = mimetypes.guess_type(path)[0] or "image/png"
        if path.endswith(".svg"):
            mime = "image/svg+xml"
        return f'{head}<figure><img src="data:{mime};base64,{data}" alt="{esc(p["alt"])}"></figure></div>'
    if kind == "http":
        request = f'<span class="verb">{esc(p["method"].upper())}</span> {esc(p["path"])}'
        for name, value in p.get("headers", {}).items():
            request += f"\n{esc(name)}: {esc(value)}"
        if "body" in p:
            request += "\n\n" + esc(as_text(p["body"]))
        out = f'{head}<div class="http"><pre>{request}</pre>'
        if {"status", "response_headers", "response"} & p.keys():
            lines = []
            if "status" in p:
                err = " err" if p["status"] >= 400 else ""
                lines.append(f'<span class="st{err}">{esc(status_line(p["status"]))}</span>')
            lines += [f"{esc(k)}: {esc(v)}" for k, v in p.get("response_headers", {}).items()]
            if "response" in p:
                lines.append(esc(as_text(p["response"])))
            out += f"<pre>{chr(10).join(lines)}</pre>"
        return out + "</div></div>"
    if kind == "cli":
        commands = p["command"] if isinstance(p["command"], list) else [p["command"]]
        body = "\n".join(f'<span class="p">$</span> {esc(c)}' for c in commands)
        if p.get("output"):
            body += "\n" + esc(p["output"].rstrip())
        return f'{head}<pre class="term">{body}</pre></div>'
    if kind == "code":
        return f'{head}<pre class="box">{esc(p["code"].rstrip())}</pre></div>'
    if kind == "diff":
        spans = []
        for line in p["diff"].rstrip().splitlines():
            cls = {"+": "add", "-": "del"}.get(line[:1], "")
            spans.append(f'<span class="{cls}">{esc(line) or " "}</span>')
        return f'{head}<pre class="box diff">{"".join(spans)}</pre></div>'
    return f'{head}<p class="msg">{esc(p["text"])}</p></div>'


def decisions_html(rnd, answer, editable):
    if not rnd["decisions"]:
        return ""
    changes = (answer or {}).get("decisions", {})
    rows = []
    for d in rnd["decisions"]:
        row = f'<div class="dec" data-id="{d["id"]}"><span class="id">{d["id"]}</span><p>{prose(d["text"])}</p>'
        if editable:
            row += (
                '<button type="button" class="chg">Change</button>'
                f'<input type="text" hidden placeholder="What should it be instead?" aria-label="Change {d["id"]}">'
            )
        elif d["id"] in changes:
            row += f'<span></span><p class="changed">You changed it: {prose(changes[d["id"]])}</p>'
        rows.append(row + "</div>")
    return f'<section class="decisions"><h2>Decisions I made</h2>{"".join(rows)}</section>'


def question_html(q, session, answer, editable):
    given = ((answer or {}).get("answers") or {}).get(q["id"], {})
    opts = []
    for o in q["options"]:
        tag = '<span class="tag">Recommended</span>' if o["letter"] == q["recommend"] else ""
        inner = (
            f'<div class="opt-head"><span class="letter">{o["letter"]}</span><strong>{prose(o["label"])}</strong>{tag}</div>'
            f"<p>{prose(o['description'])}</p>" + "".join(preview_html(p, session) for p in o["previews"])
        )
        if editable:
            checked = " checked" if o["letter"] == q["recommend"] else ""
            opts.append(
                f'<label class="opt"><input type="radio" name="{q["id"]}" value="{o["letter"]}"{checked}>{inner}</label>'
            )
        else:
            picked = " picked" if given.get("choice") == o["letter"] else ""
            if picked:
                inner = inner.replace("</strong>", '</strong><span class="tag mine">Your answer</span>', 1)
            opts.append(f'<div class="opt{picked}">{inner}</div>')
    out = (
        f'<article class="q" data-id="{q["id"]}" data-rec="{q["recommend"]}">'
        f'<div class="q-head"><span class="id">{q["id"]}</span><h2>{prose(q["title"])}</h2></div>'
        f'<p class="short">{prose(q["eli5"])}</p>'
        f'<details class="more" open><summary>More detail</summary>{paragraphs(q["details"])}</details>'
        f'{document_html(q["document"]) if q.get("document") else ""}'
        f'<div class="opts" role="radiogroup" aria-label="{q["id"]} options">{"".join(opts)}</div>'
        f'<p class="why"><strong>Why {q["recommend"]}:</strong> {prose(q["why"])}</p>'
    )
    if editable:
        out += (
            f'<div class="own"><label for="own-{q["id"]}">Or answer in your own words. This replaces the option above.</label>'
            f'<input type="text" id="own-{q["id"]}" data-own="{q["id"]}"></div>'
        )
    elif "text" in given:
        out += f'<p class="given">You answered in your own words: {prose(given["text"])}</p>'
    return out + "</article>"


def answered_summary(rnd, answer):
    if answer is None:
        return "open"
    if answer["source"] == "terminal":
        return "answered in the terminal"
    if answer["source"] == "closed":
        return "closed without an answer"
    if answer["source"] == "none":
        return "decisions only"
    parts = []
    for q in rnd["questions"]:
        given = answer["answers"][q["id"]]
        parts.append(f"{q['id']} {given['choice']}" if "choice" in given else f"{q['id']} in your words")
    parts += [f"{d} changed" for d in answer.get("decisions", {})]
    return "you answered " + ", ".join(parts)


def round_body(rnd, answer, session, editable):
    body = decisions_html(rnd, answer, editable)
    body += "".join(question_html(q, session, answer, editable) for q in rnd["questions"])
    if editable:
        body += (
            '<div class="note"><label for="note-text">Anything else for the agent?</label>'
            '<textarea id="note-text"></textarea></div>'
        )
    elif answer and answer["source"] == "terminal":
        body += f'<p class="given">Your answer in the terminal: {prose(answer["text"])}</p>'
    elif answer and answer.get("note"):
        body += f'<p class="given">You also said: {prose(answer["note"])}</p>'
    return body


def render_page(session, token):
    numbers = round_numbers(session)
    n = numbers[-1]
    rnd = load_round(session, n)
    answer = load_answer(session, n)
    is_open = answer is None
    earlier = ""
    for m in reversed(numbers[:-1]):
        past, past_answer = load_round(session, m), load_answer(session, m)
        earlier += (
            f'<details class="past"><summary><strong>Round {m}</strong>: {esc(answered_summary(past, past_answer))}'
            f"</summary><div>{round_body(past, past_answer, session, False)}</div></details>"
        )
    if earlier:
        earlier = f'<section class="earlier"><h2>Earlier rounds</h2>{earlier}</section>'
    banner = ""
    if is_open:
        bar = '<div class="lbl" id="lbl">Your reply</div><div class="reply mono" id="reply"></div>'
        button = '<button type="button" id="submit">Submit answers</button>'
    else:
        done = {
            "page": "Your answers were sent.",
            "terminal": "You answered in the terminal.",
            "closed": "This round was closed without an answer.",
            "none": "Decisions only. Change one in the terminal.",
        }[answer["source"]]
        sent = answer["source"] in ("page", "terminal")
        mark = '<span class="check" aria-hidden="true">✓</span>' if sent else ""
        then = "The agent has them now. The next round opens here by itself." if sent else "The next round will show here."
        banner = f'<div class="status{" sent" if sent else ""}" role="status">{mark}<div><strong>{done}</strong><p>{then}</p></div></div>'
        bar = f'<div class="lbl done" id="lbl">{mark}{done}</div><div class="reply" id="reply">{then}</div>'
        button = '<button type="button" id="submit" hidden></button>'
    state = json.dumps({"round": n, "open": is_open, "token": token}).replace("<", "\\u003c")
    return (
        '<!doctype html><html lang="en"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        f'<link rel="icon" href="data:,"><title>Round {n}</title><style>{CSS}</style></head><body>'
        f'<div class="wrap"><header><h1>Round {n}</h1></header>{banner}'
        f'<main id="current"{"" if is_open else " class=answered"}>{round_body(rnd, answer, session, is_open)}</main>{earlier}</div>'
        f'<div class="bar" role="region" aria-label="Your reply"><div class="wrap"><div>{bar}</div>{button}</div></div>'
        f'<script type="application/json" id="state">{state}</script><script>{JS}</script></body></html>'
    )


def check_answer(rnd, body):
    """Return the page's answer as it is saved, or raise ValueError saying what is wrong."""
    answers, decisions, note = body.get("answers"), body.get("decisions", {}), body.get("note", "")
    if not isinstance(answers, dict) or not isinstance(decisions, dict) or not isinstance(note, str):
        raise ValueError("The answer is not in the expected shape.")
    clean = {}
    for q in rnd["questions"]:
        given = answers.get(q["id"])
        letters = [o["letter"] for o in q["options"]]
        if isinstance(given, dict) and isinstance(given.get("text"), str) and given["text"].strip():
            clean[q["id"]] = {"text": given["text"].strip()}
        elif isinstance(given, dict) and given.get("choice") in letters:
            clean[q["id"]] = {"choice": given["choice"]}
        else:
            raise ValueError(f"{q['id']} has no answer.")
    ids = {d["id"] for d in rnd["decisions"]}
    changes = {k: v.strip() for k, v in decisions.items() if k in ids and isinstance(v, str) and v.strip()}
    return {"source": "page", "answers": clean, "decisions": changes, "note": note.strip()}


# ---------------------------------------------------------------- server


class Handler(BaseHTTPRequestHandler):
    server_version = "questions"

    def log_message(self, *args):
        pass

    def send(self, code, body, ctype="application/json"):
        data = (body if isinstance(body, str) else json.dumps(body)).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; "
            "img-src data:; connect-src 'self'; base-uri 'none'; form-action 'none'",
        )
        self.end_headers()
        self.wfile.write(data)

    def host_ok(self):
        # Only the page itself may talk to the server: a web page elsewhere that
        # points a renamed host at 127.0.0.1 (DNS rebinding) fails this check.
        port = self.server.server_address[1]
        return self.headers.get("Host") in (f"127.0.0.1:{port}", f"localhost:{port}")

    def do_GET(self):
        if not self.host_ok():
            return self.send(403, {"error": "Wrong host."})
        session = self.server.session
        path, _, query = self.path.partition("?")
        if path == "/":
            if current_round(session) is None:
                return self.send(404, {"error": "No round yet."})
            return self.send(200, render_page(session, self.server.token), "text/html; charset=utf-8")
        if path == "/state":
            now = time.time()
            seen = self.server.last_tab
            if query == "tab=1":
                self.server.last_tab = now
            n = current_round(session)
            return self.send(
                200,
                {
                    "session": os.path.basename(session),
                    "round": n,
                    "answered": n is not None and load_answer(session, n) is not None,
                    "tab_seen_ago": None if seen is None else now - seen,
                },
            )
        return self.send(404, {"error": "Not found."})

    def do_POST(self):
        if not self.host_ok() or self.path != "/answer":
            return self.send(403, {"error": "Not allowed."})
        # A JSON body makes a cross-site request preflight, which this server never allows.
        if self.headers.get("Content-Type", "").split(";")[0].strip() != "application/json":
            return self.send(415, {"error": "Send JSON."})
        length = int(self.headers.get("Content-Length") or 0)
        if length > 1_000_000:
            return self.send(413, {"error": "Too large."})
        try:
            body = json.loads(self.rfile.read(length))
        except ValueError:
            return self.send(400, {"error": "Not JSON."})
        if not isinstance(body, dict) or not secrets.compare_digest(str(body.get("token", "")), self.server.token):
            return self.send(403, {"error": "This page is not from the current session. Reload it."})
        session = self.server.session
        n = current_round(session)
        if body.get("round") != n:
            return self.send(409, {"error": "A newer round is open. Reload the page."})
        try:
            answer = check_answer(load_round(session, n), body)
        except ValueError as e:
            return self.send(400, {"error": str(e)})
        if not write_answer(session, n, answer):
            return self.send(409, {"error": "This round already has an answer."})
        return self.send(200, {"ok": True})


def last_activity(session):
    """When the session last did anything: the newest round or answer file."""
    times = [os.path.getmtime(os.path.join(session, "session.json"))]
    for n in round_numbers(session):
        for path in (os.path.join(session, f"round-{n}.json"), answer_path(session, n)):
            if os.path.exists(path):
                times.append(os.path.getmtime(path))
    return max(times)


def cmd_serve(session):
    """Serve the session's page until nothing has happened for an hour.

    Nothing means no open tab polling it and no new round or answer. `wait`
    and `open` start it again when they need it.
    """
    meta = load_session(session)
    try:
        server = ThreadingHTTPServer(("127.0.0.1", meta.get("port") or 0), Handler)
    except OSError:
        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    server.daemon_threads = True
    server.session, server.token, server.last_tab = session, meta["token"], None
    started = time.time()
    meta.update(port=server.server_address[1], pid=os.getpid())
    save_json(os.path.join(session, "session.json"), meta)

    def watch():
        while True:
            time.sleep(30)
            if not os.path.isdir(session):
                break
            latest = max(started, server.last_tab or 0, last_activity(session))
            if time.time() - latest > IDLE_EXIT_SECONDS:
                break
        server.shutdown()

    threading.Thread(target=watch, daemon=True).start()
    server.serve_forever()
    return 0


def server_state(session):
    """Return the session server's /state, or None when it is not running."""
    port = load_session(session).get("port")
    if not port:
        return None
    try:
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/state", timeout=1) as r:
            state = json.load(r)
    except (OSError, ValueError):
        return None
    return state if state.get("session") == os.path.basename(session) else None


def ensure_server(session):
    """Start the session's page server unless it runs; return (url, whether a tab is open)."""
    state = server_state(session)
    if state:
        seen = state["tab_seen_ago"]
        return f"http://127.0.0.1:{load_session(session)['port']}/", seen is not None and seen < TAB_FRESH_SECONDS
    log = open(os.path.join(session, "server.log"), "a")
    subprocess.Popen(
        [sys.executable, os.path.abspath(__file__), "serve", session],
        stdin=subprocess.DEVNULL,
        stdout=log,
        stderr=log,
        start_new_session=True,
    )
    deadline = time.time() + SERVER_START_SECONDS
    while time.time() < deadline:
        time.sleep(0.1)
        if server_state(session):
            return f"http://127.0.0.1:{load_session(session)['port']}/", False
    raise Problem(f"The page server did not start; see {os.path.join(session, 'server.log')}.")


def browser_command(url):
    """Return the command that opens url in a browser, or None where none can open."""
    if sys.platform == "darwin":
        return ["open", url]
    if shutil.which("xdg-open") and (os.environ.get("DISPLAY") or os.environ.get("WAYLAND_DISPLAY")):
        return ["xdg-open", url]
    return None


def open_in_browser(url):
    """Open url in the default browser; return a note saying how it went."""
    command = browser_command(url)
    process = subprocess.Popen(
        command, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True
    )
    try:
        code = process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        return "Opened the page in the browser."
    if code != 0:
        return f"{command[0]} failed (exit {code}); give the user the link."
    return "Opened the page in the browser."


# ---------------------------------------------------------------- commands


def cmd_new():
    session = tempfile.mkdtemp(prefix="questions-")
    save_json(os.path.join(session, "session.json"), {"token": secrets.token_urlsafe(24)})
    print(session)
    return 0


def cmd_open(session, draft_path, text, no_browser):
    load_session(session)
    try:
        if draft_path == "-":
            draft = json.load(sys.stdin)
        else:
            with open(draft_path) as f:
                draft = json.load(f)
    except (OSError, ValueError) as e:
        raise Problem(f"Cannot read {draft_path}: {e}") from None
    base = os.getcwd() if draft_path == "-" else os.path.dirname(os.path.abspath(draft_path))
    problems = check_draft(draft, base)
    if problems:
        name = "The draft on stdin" if draft_path == "-" else draft_path
        print(f"{name} breaks {len(problems)} rule(s); fix them all and run open again:", file=sys.stderr)
        for problem in problems:
            print(f"- {problem}", file=sys.stderr)
        return 1
    notes = []
    last = current_round(session)
    if last is not None and write_answer(session, last, {"source": "closed"}):
        notes.append(f"Round {last} had no answer, so it is now closed. Use `record` for terminal answers.")
    n = (last or 0) + 1
    use_page = not text and browser_command("http://127.0.0.1/") is not None
    if not draft["questions"]:
        rnd = build_round(session, draft, base, n, "decisions")
        save_json(os.path.join(session, f"round-{n}.json"), rnd)
        write_answer(session, n, {"source": "none"})
        print("\n".join(decisions_markdown(rnd) + [reply_hint(rnd)]))
        notes.append("Only decisions, so there is nothing to wait for. Keep working.")
    elif not use_page:
        rnd = build_round(session, draft, base, n, "text")
        save_json(os.path.join(session, f"round-{n}.json"), rnd)
        print(full_markdown(rnd))
        notes.append(
            "No browser here, so no page. Put the round above in your reply, wait for the "
            "user's answer in the terminal, then save it with `record`."
        )
    else:
        rnd = build_round(session, draft, base, n, "page")
        save_json(os.path.join(session, f"round-{n}.json"), rnd)
        url, tab_open = ensure_server(session)
        if tab_open:
            notes.append("A page is already open; it shows this round in a moment.")
        elif not no_browser:
            notes.append(open_in_browser(url))
        print(short_markdown(rnd, url))
        notes.append(f"Put the text above in your reply, then run `wait {session}`.")
    sys.stdout.flush()
    for note in notes:
        print(f"note: {note}", file=sys.stderr)
    return 0


def cmd_wait(session, timeout):
    load_session(session)
    n = current_round(session)
    if n is None:
        raise Problem("No round is open; show one with `open` first.")
    rnd = load_round(session, n)
    deadline = time.time() + timeout if timeout else None
    checked = time.time()
    while True:
        answer = load_answer(session, n)
        if answer is not None:
            print(answer_text(rnd, answer))
            return 0
        if current_round(session) != n:
            print(f"Round {n} was replaced by round {current_round(session)}; wait for that one.")
            return 1
        # Bring the page back if its server died, so Submit keeps working.
        if rnd["mode"] == "page" and time.time() - checked > 10:
            ensure_server(session)
            checked = time.time()
        if deadline and time.time() > deadline:
            print(f"Round {n} has no answer yet. Run wait again.")
            return 124
        time.sleep(0.5)


def cmd_record(session, text):
    load_session(session)
    n = current_round(session)
    if n is None:
        raise Problem("No round is open; there is nothing to record.")
    if not text.strip():
        raise Problem("The answer is empty.")
    if not write_answer(session, n, {"source": "terminal", "text": text.strip()}):
        raise Problem(f"Round {n} already has an answer.")
    print(f"Saved as the answer to round {n}.")
    return 0


def main(argv):
    parser = argparse.ArgumentParser(
        prog="round.py",
        usage=argparse.SUPPRESS,
        description=__doc__,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("new")
    p_open = sub.add_parser("open")
    mode = p_open.add_mutually_exclusive_group()
    mode.add_argument("--text", action="store_true", help="print the whole round instead of opening a page")
    mode.add_argument("--no-browser", action="store_true", help="start the page without opening a browser")
    p_open.add_argument("session")
    p_open.add_argument("draft")
    p_wait = sub.add_parser("wait")
    p_wait.add_argument("--timeout", type=float, default=0)
    p_wait.add_argument("session")
    p_record = sub.add_parser("record")
    p_record.add_argument("session")
    p_record.add_argument("text", nargs="+")
    p_serve = sub.add_parser("serve")
    p_serve.add_argument("session")
    args = parser.parse_args(argv)
    try:
        if args.command == "new":
            return cmd_new()
        if args.command == "open":
            return cmd_open(args.session, args.draft, args.text, args.no_browser)
        if args.command == "wait":
            return cmd_wait(args.session, args.timeout)
        if args.command == "record":
            return cmd_record(args.session, " ".join(args.text))
        return cmd_serve(args.session)
    except Problem as e:
        print(e, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
