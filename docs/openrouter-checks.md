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
