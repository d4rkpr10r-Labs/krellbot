# 0422 Show both practice choices on the first screen

## Context
The first-run recording expects an explanation of pretend trading. A generic
welcome also gives a screen reader user no hint that two paths are available.

## Options and decision
Keep one first-level heading. When both actions are available, name the
pretend bot and prediction markets in it. Keep the existing local practice
description, separate button descriptions and initial focus. A crypto-only
heading would hide the other choice. Two headings would change navigation.

## Consequences and reversal
The heading can wrap. Test both paths on the phone and desktop viewports.
Only this string and the corresponding guide need to change if the choice
moves. The stored wizard state and all start actions stay the same.
