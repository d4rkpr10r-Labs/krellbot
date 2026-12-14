# 1181. Animate the visible trace border

## Observation

The workstation shell animates all four border colors on buttons. A
virtual trace row draws just its left edge. In the Chromium trace for
the 30 warm selections on e8dd7090, all 401 transition starts belonged
to trace buttons. Each edge started 62 transitions. That leaves 186
transitions on zero-width edges. A standalone row outside the shell
does not get the shared button motion.

## Decision

In Research, limit the row's transition properties to transform,
background color, left border color and text color, in the same order
as the shell. Keep the shell's durations, easing, press feedback and
keyboard focus styling. Apply the list only when the user allows motion.
The shell continues to turn transitions off for reduced motion.

Disabling all row motion would remove visible feedback. Changing every
button would affect controls that draw all four borders.

## Verification and reversal

Use Chromium with the shell and Research styles to check which properties
actually transition on hover, along with press, focus and reduced motion.
Compare the warm history benchmark separately. A count of transitions
cannot establish a change in latency. Remove the property override if
the row starts drawing more borders.
