# 1190 · Keep grades off the next task screen

**Context** Both study protocols use the same timer. A single terminal
buffer retained the preceding yes/no grades just above the next prompt.
That could reveal assessment feedback during a first-time task.

**Options** Ask moderators to clear terminal history, create another
application for the examiner, or isolate private input in the timer.

**Decision** Stop the monotonic timer at the first answer as before.
On an interactive terminal, wait for the moderator to turn the screen
away before grading. For xterm-compatible terminal sessions, isolate
grade entry in the alternate buffer and wipe it before returning to
the task screen, including on interruption. Always conceal grade entries,
including with output redirected or the alternate buffer disabled. Refuse an echoing fallback.
Preserve scripted input and the original v1 records and scores.

**Consequences** Ordinary compatible terminals retain prompts without
the preceding grades. Unsupported or misconfigured terminals, terminal
recording and screen sharing can defeat privacy. Moderators must check
the display before recruitment and keep grading input private. No
application telemetry or study data is added.

**Reversal** The public tasks, clock boundaries and records are unchanged.
If a terminal needs another presentation method, use a separate private
moderator display and the same wording and timing.
