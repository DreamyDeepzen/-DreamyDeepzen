# Replay playbook — the same flow for the next challenge

Written after one full end-to-end run on `challenge-a0e888fa` (attempt 159801).
Everything below was measured on Windows + `playground-cli 0.1.58`, not copied
from the docs.

**Budget discipline first: a project allows 5 scored submissions.** One attempt
is a real cost. The rule this playbook is built around:

> Dry-run and verify *everything* locally; spend an attempt only when the
> remaining defect is one you can name.

Never resubmit "to see if the number moves". If the score is low, read the
scorecard / zero reason first and name the defect before spending attempt #2.

## Prerequisites (check once, reuse forever)

| need | check |
|---|---|
| Node ≥ 20 | `node -v` |
| Playground CLI | `playground --help` |
| auth | `playground auth status` → `authenticated: true` |
| a token for trace redaction | set `PLAYGROUND_TOKEN` in the shell (the converter uses the literal value) |
| git ≥ 2.40 | `git --version` |
| GitHub: **openssl** TLS backend | `git -c http.sslBackend=openssl ls-remote <repo>` must not fail |

Two environment traps that cost time and are not your fault:

- Windows schannel is unusable in a sandboxed shell (`SEC_E_NO_CREDENTIALS`).
  Node is fine (own TLS stack); git needs `-c http.sslBackend=openssl`.
- A GUI credential helper (`manager`) cannot prompt non-interactively. Push from
  a normal terminal, or accept that git auth has to be done by a human.

## The seven steps

```bash
# 1. what is on the platform (also shows scoring.expected_artifacts)
playground task download --challenge-id CHALLENGE_ID --out ./case-real
#    datasets: [] means the graded cases are hidden — plan for generalisation

# 2. read the statement and the runtime contract yourself
#    case-real/task.md, case-real/challenge.json -> scoring.contract_status
#    If expected_artifacts is null, the runtime /input/case.json IS the contract.

# 3. build/adjust the skill, then prove it locally
python3 scripts/clean.py --self-test          # mechanism, ~10 s
python3 scripts/stress_test.py                # adversarial inputs, must not crash

# 4. convert the agent session into a trace and validate it
node scripts/trace_from_dsh.mjs <session.v4.jsonl.zstd> trace.jsonl
playground trace validate --trace trace.jsonl   # requires usable_events > 0

# 5. dry-run the bundle (sends nothing, costs nothing)
playground submit --challenge-id CHALLENGE_ID --outputs ./submission \
  --trace ./trace.jsonl --harness dsh --model <model> --dry-run

# 6. inspect the built bundle before spending an attempt (see checklist below)

# 7. submit, then read the *right* fields
playground submit --challenge-id CHALLENGE_ID --outputs ./submission \
  --trace ./trace.jsonl --harness dsh --model <model>
playground status --attempt-id N --json
#    trust scoringState.scoreIsFinal + displayScore; ignore the bare `score`
#    queued -> position in scoringQueue.queuePosition; scoring is async and can
#    take tens of minutes at queue ~200
```

## Bundle checklist (run this on `playground-arm.zip` before step 7)

```python
import json, re, zipfile
d = json.load(open('dryrun.json', encoding='utf-16'))   # PS redirect writes UTF-16
z = zipfile.ZipFile(d['bundle'])
print('bytes', d['bundle_bytes'], 'files', len(z.namelist()))
print('credential-shaped', [n for n in z.namelist()
                            if re.search(rb'asp_[0-9a-fA-F]{8,}', z.read(n))])
print('BOM files', [n for n in z.namelist() if z.read(n)[:3] == b'\xef\xbb\xbf'])
print(json.dumps(d['manifest']['execution'], default=str)[:400])
```

Pass conditions:

- **no credential-shaped text anywhere** — the CLI redacts raw messages but ships
  trace steps verbatim; a pasted token really does end up in `traces/trace.jsonl`
- **no BOM** — a BOM on line 1 of `GITHUB_URL.txt` makes the link unparseable, and
  a BOM in `.gitignore` kills its first pattern
- **`ran_at` / `wall_time_s` are real** — a step stamped 1970 produces a 55-year
  wall time; seed the converter's clock from the earliest real event
- **the `outputs/` list matches what you meant to ship** (count it, don't assume)

## Gotchas that each cost a round trip

| gotcha | what happens | fix |
|---|---|---|
| DSH session log fed to `--trace` as-is | `usable_events: 0`, submission refused | `scripts/trace_from_dsh.mjs` |
| redacting serialized JSON | quoting breaks, lines silently vanish (5 lost in one run) | redact the parsed value tree |
| context patterns used as leak detectors | `PLAYGROUND_TOKEN = "[REDACTED]"` still matches, guard loops forever | detect on value shapes only |
| `"$obj.Prop"` in PowerShell | expands the object, appends the literal `.Prop` | `"$($obj.Prop)"` |
| `>` redirect in PowerShell 5.1 | writes UTF-16, breaks `json.load` | read with `encoding='utf-16'` or write with UTF8Encoding(false) |
| no `--harness` / `--model` | attempt records `harness: opencode`, `modelTag: unknown` | pass both flags |
| reading `score` directly | shows `0` while queued | read `scoringState` |

## Calibration observed on 2026-12-14 (attempt 159801)

| fact | value |
|---|---|
| score | **72.3333** / 100, `outcome: partial`, `trace_factor: 1` |
| granularity | `harbor_reward 0.72333333` → **217 / 300** checks; best on the board 73.6667 = 221/300 |
| distance to the top | **4 checks** (1.33 points) |
| population | 368 attempts, every one inside 71.3–73.7 |
| rank | ~21st → top ~6% |
| what could not be seen | the scoring log (server grants it to the challenge owner only), so the 4 missing checks cannot be named |

Three consequences for the next project:

1. **This is a narrow-band task.** A 2.4-point spread across 368 attempts means most
   of the score is a fixed component and only a handful of checks move. Do not
   read "72.3" as "the code is bad", and do not expect a rewrite to jump to 90.
2. **Without the verifier log, retrying is blind.** We could not name the 4
   missing checks, so spending attempt #2 would have been guessing. With a
   5-attempt budget, stop when the remaining gap cannot be named.
3. **Two independent `dsh` runs landed on exactly 72.3333** (ours and 158919),
   and the whole board clusters by harness/model. The agent-side run appears to
   dominate the check count more than the skill text does — worth testing on the
   next challenge: same skill, two harnesses, compare.

## Reusing this for another challenge

Only two things change: `--challenge-id`, and the domain logic in the skill.
The engine, rules file, self-test, stress test, trace converter, bundle checklist
and this playbook are challenge-independent.

For a different track (e.g. scientific illustration, statistics), copy
`submission/` to a new directory, rewrite `SKILL.md`'s trigger description for the
new task, and keep `traces`/`clean.py` hygiene as-is. Do **not** fork the
verification logic — the point is that every project ships the same evidence:
`selfcheck.json` green, no credential in the bundle, real run window.
