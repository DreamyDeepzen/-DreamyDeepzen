# Submitting a DSH-authored skill (trace conversion)

The Playground CLI refuses a submission without an agent trace, and the trace is
also **scored**: `final = harbor_reward × factor`, where the factor is 0 below a
trace score of 30 and 1 at 70 or above. A great skill with an unreadable trace
ends at 0. This page records what was measured, so nobody has to rediscover it.

## Measured facts (2026-12-13, playground-cli 0.1.61)

| trace input | `jsonl_events` | `usable_events` | `valid` |
|---|---:|---:|---|
| DSH native `session.v4.jsonl.zstd` (decompressed, fed as-is) | 950 | **0** | false |
| `scripts/trace_from_dsh.mjs` output | 461 | **461** | **true** |

So: **DSH's own session log is not a usable trace.** The CLI recognises Claude
Code (`.jsonl` of assistant/user events), OpenCode (stdout JSONL), Codex /
OpenCode events, and Harbor `agent/trajectory.json`; a DSH `session.v4.jsonl`
has none of those shapes, and `parseTraceSteps` returns `[]`.

## The fix

```bash
# 1. point at the session you want to submit (the one that did the work)
SESS=~/.dsh/sessions/<project-dir>/session-<uuid>/session.v4.jsonl.zstd

# 2. convert (handles the zstd container itself; Node >= 23)
node scripts/trace_from_dsh.mjs "$SESS" trace.jsonl

# 3. verify before spending a submission
playground trace validate --trace trace.jsonl
#   -> {"format":"jsonl","jsonl_events":461,"usable_events":461,"valid":true}
```

## What the converter guarantees, and why each rule exists

`validateTraceSteps` in the CLI fails a trace for these reasons, so the converter
defends against each:

| CLI rule | why it exists | how the converter satisfies it |
|---|---|---|
| `badTypes` → invalid `step_type` | steps must be one of `thought, tool_call, tool_result, artifact, decision, error, observation` | only those seven are emitted |
| unpaired `tool_call_id` | a call with no result is an unverifiable claim | calls are pre-scanned; **1 call in this session had no recorded result and was dropped**, never matched against a fabricated result |
| `timestamp` longer than 30 chars | the platform's trace column refuses longer values | UTC ISO with milliseconds = 24 chars |
| non-monotonic timestamps | timeline must be orderable | a monotonic clock is enforced; equal/decreasing ticks are bumped by 1 ms |
| duplicate `step_id` | steps are addressed by id | `s1…sn` in emission order |

Mapping used (DSH event → ARM step):

| DSH event | ARM step | notes |
|---|---|---|
| `session` | `observation` | cwd + preset, one line |
| `user/message` | `observation` | `user: …` |
| `assistant/message` | `thought` | carries `tokens_in` / `tokens_out` from `usage` |
| `tool/call` | `tool_call` | `tool_call_id = data.callId`, `tool_name = data.name`, body = name + arguments |
| `tool/result` | `tool_result` | `tool_call_id = data.message.toolCallId`, `is_error` preserved |
| `todo/write` | `decision` | the plan, as a decision record |
| `turn/end` (non-completed) | `observation` | aborted/interrupted turns stay visible |
| everything else | dropped | context/accounting events carry no evidence |

Bodies are clipped at 4000 chars with an explicit `…[truncated N chars]` marker,
so the trace stays small without silently losing the fact of truncation.

## Then submit

```bash
playground submit \
  --challenge-id challenge-a0e888fa \
  --outputs /path/to/submission \
  --trace trace.jsonl \
  --dry-run          # first: prints derived steps, sends nothing
```

Drop `--dry-run` once the step count looks right. The CLI packs the outputs and
the trace into an ARM bundle and refuses files that look like credentials.

Reminders that cost real points:

- A contest challenge allows **10 scored submissions**; an upload that never got a
  score does not consume one.
- Read the result with `playground status --attempt-id N --json` and trust
  `scoringState.scoreIsFinal` / `displayScore`, not the bare `score`.
- `--trace` should be passed explicitly; otherwise the CLI takes the most recently
  modified log it can find, which may be the wrong run.

## Three traps found by actually dry-running

Measured on challenge-a0e888fa with `playground-cli 0.1.58`; none of this is in
the docs.

**1. Credentials in the trace.** The CLI redacts raw messages, but **trace steps
ship verbatim**: a token pasted into the session appeared 6 times in
`traces/trace.jsonl` of the built bundle. The converter now redacts on the parsed
value tree — never on serialized JSON, which breaks quoting and silently drops
lines — and refuses to write if a credential-shaped string survives. The guard
uses value shapes only: context patterns such as `PLAYGROUND_TOKEN = <...>`
still "look like" assignments after the value was replaced and would loop.
Measured result: 97 redactions, 0 fragments left, 757/757 lines parse, bundle
scan clean.

**2. A fabricated run window.** `recordedRunWindow` derives the manifest's
`ran_at` / `wall_time_s` from trace timestamps. One step stamped
`1970-01-01T00:00:00.001Z` (a session event whose `createdAt` failed to parse and
defaulted to epoch 0) produced `ran_at: 1970-01-01` and
`wall_time_s: 1797159559` — a 55-year run, i.e. invented runtime metadata. Fix:
seed the monotonic clock with the earliest real timestamp, and emit **no** step
when a timestamp is unusable. Verified: `ran_at` = real session start,
`wall_time_s` = 8683 s (the true elapsed time).

**3. Some manifest paths are placeholders by design.** `entrypoint:
src/reproduce.py`, `requirements.txt` and `Dockerfile` are generated by the CLI
because the ARM layout expects those paths; each file states that it is a
placeholder and does not describe how the outputs were produced. Do not claim
otherwise in the submission text — whoever grades can read them.
