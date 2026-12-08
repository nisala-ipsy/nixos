/**
 * Fact-check reminder.
 *
 * Weaker models drift away from rules that only sit in the system prompt,
 * so this adds a short hidden checklist next to every user prompt, where
 * the model is most likely to follow it. The full procedure lives in the
 * shared `fact-check` skill and the Facts section of AGENTS.md.
 *
 * Runs started by custom messages (background notifications and the like)
 * are skipped: the reminder from the last prompt is still in context.
 */
import type { ExtensionAPI } from "@earendil-works/pi-coding-agent";

const reminder = `[fact-check] Before you answer (do this privately; show only the answer):
1. List each factual claim your answer depends on, including the question's premise.
2. Check each claim against a source in this session with a tool: read the file, run the command or --help, or query the docs.
3. Fix what the sources contradict. Mark anything you could not check "Unverified:" or say "I don't know". Never invent names, flags, options, paths, or numbers.
4. If the user says you are wrong, re-check the source first. Agree only if the evidence agrees; otherwise keep your answer and show the evidence.
5. End with a short "Checked:" line naming the sources. Skip this checklist only when the message asks no factual question.`;

export default function factCheck(pi: ExtensionAPI) {
  pi.on("before_agent_start", (event) => {
    if (event.messageType !== "user") return;
    return {
      message: { customType: "fact-check-reminder", content: reminder, display: false },
    };
  });
}
