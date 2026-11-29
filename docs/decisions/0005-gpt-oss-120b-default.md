# 0005. GPT-OSS-120B as the default model

- **Status:** accepted; the quality reference is amended by
  [0023](0023-opus-as-label-reference.md) (Claude Opus 4.5, not Haiku 4.5)
- **Date:** 2026-11-28

## Context

Claude Haiku 5.5 was the first choice on price and quality, but it is not enabled on the
project's Bedrock account. A probe on 2026-11-28 confirmed which models are available:
GPT-OSS 120B and 20B, Kimi K2.5 and K2 Thinking, Claude Haiku 4.5, Nova, Qwen3, Gemma 3,
Mistral Large 3.

## Decision

Use `openai.gpt-oss-120b-1:0` (about $0.15 / $0.60 per million tokens) as the default,
chosen by the project owner. Keep the model a per-run flag. Use Claude Haiku 4.5 (about
$1 / $5) as the quality reference.

## Consequences

- A two-day synthetic run costs about $0.03. The $10 cap allows hundreds of development runs.
- GPT-OSS paraphrases its quotes slightly, which led to ADR 0009.
- Its reasoning tokens make up most of the output tokens. They are billed, but stay cheap at
  this price.
- Bedrock auth uses a project-specific API key injected by the session proxy
  (`AWS_BEARER_TOKEN_BEDROCK=proxy-injected` locally).
