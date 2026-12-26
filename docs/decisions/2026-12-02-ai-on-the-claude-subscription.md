---
title: Watson's AI runs on the Claude subscription
type: decision
summary: Watson calls Claude Code headless with a long-lived subscription token from claude setup-token, never an Anthropic API key.
tags: ai, claude
status: current
updated: 2026-12-02
---

# Watson's AI runs on the Claude subscription

**Decided:** 2026-12-02, by Awadesh.

## Context
Watson needs an LLM to read free text and match tasks. Claude Code headless
(`claude -p`) can authenticate with a Claude subscription or with an API key.
The Claude sign-in on the Mac Mini was going to end, and an always-on service
shouldn't depend on someone signing in again.

## Options considered
- **`ANTHROPIC_API_KEY`**: billed per token, separately from the subscription.
- **The Mac Mini's Claude sign-in**: on the subscription, but it ends.
- **`claude setup-token`**: a long-lived (about a year) subscription token.

## Decision
`CLAUDE_CODE_OAUTH_TOKEN` from `claude setup-token` in `.env`, with
`WATSON_CLAUDE_TOKEN_DATE`. Never `ANTHROPIC_API_KEY`.

## Consequences
- Usage counts against the subscription, so the cheap checks (no AI when
  nothing changed) matter.
- The token must be renewed yearly: a reminder starts 30 days before expiry,
  steps in [operations.md](../operations.md#renew-the-claude-token).
