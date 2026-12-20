# OpenRouter connection checks

The connection check and Krell chat use the same OpenRouter refusal codes.
An explicit daily free-request limit on a free-model ID stops free setup.
A bare 429 means requests are limited. It says nothing about the reset time.
Check the model ID if OpenRouter cannot find it. If your data policy excludes
the available providers, choose another model or review
[OpenRouter privacy settings](https://openrouter.ai/settings/privacy).
Krellbot does not change those settings.

An upstream service failure and a model-specific throttle are separate
from an account limit. A server asking for a delay takes precedence over
an automatic attempt on another model. Provider error bodies are never
shown or saved. Chat does not switch models on a failed turn.

## Changing an existing connection

The workstation can send a model ID to
`PATCH /api/v1/ai/connections/{conn_id}`. The engine saves the new model as
unprobed, then checks it with the saved credential. A ChatGPT sign-in
near expiry may renew during the check. If the check cannot start, the
model stays unprobed. A failed check records a failed capability. Changing the model
does not activate an inactive connection. If someone changes the model
during the probe, a late response cannot replace their selection.

## Trying a free model

Choose **Try a free model with OpenRouter** on the connect wizard's first
screen. Krellbot checks up to three eligible models from the current
catalog with listed providers. It moves on only for a chat-only result,
a model-specific temporary throttle or a transient upstream failure.
A tool-capable check enables Finish. A daily limit, privacy refusal or
request to wait stops the checks. The listed companies are possible
providers, since routing can vary with each request.
