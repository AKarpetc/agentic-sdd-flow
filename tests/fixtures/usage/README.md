# Usage fixtures

- `subagent-transcript.jsonl` — assistant lines of a real Claude Code subagent transcript (Claude Code 2.x, December 2026), reduced to `type`, `message.id`, `message.model` and the token fields of `message.usage`; ids are shortened, text removed.
- `subagent-stop.json` — a SubagentStop payload built from the fields the hook already reads; `agent_transcript_path` is the expected field name, not yet recorded from a live hook.

What the transcript confirms:

- `message.usage` carries `input_tokens`, `cache_read_input_tokens`, `cache_creation_input_tokens`, `output_tokens` and the split `cache_creation.ephemeral_5m_input_tokens` / `ephemeral_1h_input_tokens`.
- One model message is written as several lines with the same `message.id` and the same usage; count each id once.
- A `"model": "<synthetic>"` line (a message Claude Code writes itself) carries all-zero usage; the fixture has one, and it adds no row.
- Subagent transcripts live at `<dir of transcript_path>/<session_id>/subagents/agent-<agent_id>.jsonl`. Use this rule when the payload has no `agent_transcript_path`.
