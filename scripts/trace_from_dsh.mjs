#!/usr/bin/env node
/**
 * trace_from_dsh.mjs — convert a DeepSeek Harness session log into an ARM trace
 * that `playground trace validate` / `playground submit --trace` accept.
 *
 * DSH writes `session.v4.jsonl.zstd` (zstd-compressed JSONL). The Playground CLI
 * only recognises Claude Code / OpenCode / Codex / Harbor shapes, so a native DSH
 * log reports `usable_events: 0` and submission is refused. This script maps the
 * DSH event stream onto the ARM step types
 * (thought | tool_call | tool_result | artifact | decision | error | observation).
 *
 * Usage:
 *   node trace_from_dsh.mjs <session.jsonl | session.v4.jsonl.zstd> <out.jsonl>
 *
 * Guarantees, because `trace validate` fails otherwise:
 *   - every tool_call keeps its id and has a matching tool_result (calls without
 *     a recorded result are dropped, never paired with a fabricated one)
 *   - timestamps are UTC ISO-8601 with milliseconds (24 chars, under the 30-char
 *     platform limit) and strictly non-decreasing
 *   - step_order is 1..n and step_id is unique
 */
import fs from 'node:fs';
import zlib from 'node:zlib';

const ZSTD_MAGIC = 0xfd2fb528; // 28 B5 2F FD read little-endian
const MAX_BODY = 4000;

// A trace is uploaded to the platform, so anything that looks like a credential
// must be removed before it leaves the machine. The Playground CLI redacts raw
// messages, but trace steps are shipped as-is — measured: a real API token
// appeared 6 times in traces/trace.jsonl of the built bundle.
const SECRET_PATTERNS = [
  [/asp_[A-Za-z0-9]{8,}/g, 'asp_[REDACTED]'],
  [/sk-[A-Za-z0-9_-]{8,}/g, 'sk-[REDACTED]'],
  [/gh[pousr]_[A-Za-z0-9]{8,}/g, 'gh*_[REDACTED]'],
  [/(PLAYGROUND_(?:TOKEN|PASSWORD)\s*[=:]\s*["']?)[^\s"';,\[\]]+/gi, '$1[REDACTED]'],
  [/(Authorization:\s*Bearer\s+)[A-Za-z0-9._-]+/gi, '$1[REDACTED]'],
  [/(BOHR(?:IUM)?_(?:TOKEN|API_KEY)\s*[=:]\s*["']?)[^\s"';,]+/gi, '$1[REDACTED]'],
];
let redactionCount = 0;

// Detectors answer "is a credential still in here?" — value shapes only.
// Redactors also include context patterns such as `PLAYGROUND_TOKEN = <...>`,
// which of course still look like assignments after the value was replaced, so
// they must never be used as leak detectors.
const DETECTORS = [
  /asp_[A-Za-z0-9]{8,}/g,
  /sk-[A-Za-z0-9_-]{8,}/g,
  /gh[pousr]_[A-Za-z0-9]{8,}/g,
];

// Exact values from the environment are the most reliable signal: shapes vary,
// and a literal "this exact string must not leave the machine" never lies.
for (const name of ['PLAYGROUND_TOKEN', 'PLAYGROUND_PASSWORD', 'BOHRIUM_TOKEN', 'BOHRIUM_API_KEY']) {
  const v = process.env[name];
  if (v && v.length >= 12) {
    const literal = new RegExp(v.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'), 'g');
    SECRET_PATTERNS.unshift([literal, `[REDACTED:${name}]`]);
    DETECTORS.unshift(literal);
  }
}

function redact(s) {
  let out = String(s ?? '');
  for (const [re, rep] of SECRET_PATTERNS) {
    out = out.replace(re, (m, ...rest) => {
      redactionCount += 1;
      return typeof rest[0] === 'string' && rep.includes('$1')
        ? rep.replace('$1', rest[0])
        : rep;
    });
  }
  return out;
}

function load(file) {
  const buf = fs.readFileSync(file);
  const magic = buf.length >= 4 ? buf.readUInt32LE(0) : 0;
  if (magic === ZSTD_MAGIC) {
    if (typeof zlib.zstdDecompressSync !== 'function') {
      throw new Error('this Node build has no zstd support; run with Node >= 23');
    }
    return zlib.zstdDecompressSync(buf).toString('utf8');
  }
  return buf.toString('utf8');
}

function text(v) {
  if (v == null) return '';
  if (typeof v === 'string') return v;
  if (Array.isArray(v)) return v.map(text).join('\n');
  if (typeof v === 'object') {
    if (typeof v.text === 'string') return v.text;
    if (typeof v.content !== 'undefined') return text(v.content);
    try { return JSON.stringify(v); } catch { return String(v); }
  }
  return String(v);
}

function clip(s) {
  const raw = String(s ?? '');
  const clean = redact(raw);
  return clean.length > MAX_BODY
    ? `${clean.slice(0, MAX_BODY)}\n…[truncated ${clean.length - MAX_BODY} chars]`
    : clean;
}

function deepRedact(value) {
  if (typeof value === 'string') return redact(value);
  if (Array.isArray(value)) return value.map(deepRedact);
  if (value && typeof value === 'object') {
    const out = {};
    for (const [k, v] of Object.entries(value)) out[k] = deepRedact(v);
    return out;
  }
  return value;
}

function iso(ms) {
  const n = Number(ms);
  if (!Number.isFinite(n) || n <= 0) return null;
  return new Date(n).toISOString(); // 24 chars: 2026-12-13T08:41:06.119Z
}

function main() {
  const [input, output] = process.argv.slice(2);
  if (!input || !output) {
    console.error('usage: node trace_from_dsh.mjs <session.jsonl|session.v4.jsonl.zstd> <out.jsonl>');
    process.exit(2);
  }

  const rows = load(input)
    .split('\n')
    .filter((l) => l.trim())
    .map((l) => { try { return JSON.parse(l); } catch { return null; } })
    .filter(Boolean);

  // pass 1: which tool calls actually have a recorded result?
  const answered = new Set();
  for (const r of rows) {
    if (r.type === 'tool/result' && r.data?.message?.toolCallId) {
      answered.add(String(r.data.message.toolCallId));
    }
  }

  const steps = [];
  // Seed the monotonic clock with the earliest real timestamp in the log.
  // Starting from 0 stamps the first step at 1970-01-01, and the CLI derives the
  // manifest run window from the trace — that fake epoch becomes a 55-year
  // wall_time_s in the submission, i.e. fabricated runtime metadata.
  let lastTs = 0;
  for (const r of rows) {
    const t = Number(r.time);
    if (Number.isFinite(t) && t > 0 && (lastTs === 0 || t < lastTs)) lastTs = t;
    if (r.type === 'session') {
      const c = Date.parse(r.createdAt);
      if (Number.isFinite(c) && c > 0 && (lastTs === 0 || c < lastTs)) lastTs = c;
    }
  }
  if (lastTs > 0) lastTs -= 1;

  const push = (step) => {
    const ts = iso(step.__ms);
    const useTs = ts && Date.parse(ts) >= lastTs
      ? ts
      : new Date(lastTs + 1).toISOString();
    lastTs = Date.parse(useTs);
    delete step.__ms;
    step.step_order = steps.length + 1;
    step.step_id = `s${step.step_order}`;
    step.timestamp = useTs;
    steps.push(step);
  };

  for (const r of rows) {
    const d = r.data || {};
    switch (r.type) {
      case 'session': {
        // no usable timestamp => emit no step, rather than a fabricated 1970 one
        const ms = Date.parse(r.createdAt);
        if (!Number.isFinite(ms) || ms <= 0) break;
        push({ step_type: 'observation', __ms: ms,
               body: `session start · cwd=${r.cwd ?? '?'} · preset=${r.agentPreset ?? '?'}` });
        break;
      }
      case 'user/message': {
        push({ step_type: 'observation', __ms: r.time,
               body: `user: ${clip(text(d.content))}` });
        break;
      }
      case 'assistant/message': {
        const body = text(d.message?.content ?? d.message?.text ?? d.message);
        if (!body.trim()) break;
        const usage = d.usage || {};
        push({ step_type: 'thought', __ms: r.time, body: clip(body),
               tokens_in: usage.inputTokens ?? undefined,
               tokens_out: usage.outputTokens ?? undefined });
        break;
      }
      case 'tool/call': {
        const id = String(d.callId ?? '');
        if (!id || !answered.has(id)) break;   // never emit an unpaired call
        push({ step_type: 'tool_call', __ms: r.time, tool_call_id: id,
               tool_name: d.name ?? 'unknown',
               body: clip(`${d.name} ${JSON.stringify(d.arguments ?? {})}`) });
        break;
      }
      case 'tool/result': {
        const m = d.message || {};
        const id = m.toolCallId ? String(m.toolCallId) : '';
        if (!id || !answered.has(id)) break;
        push({ step_type: 'tool_result', __ms: r.time, tool_call_id: id,
               is_error: Boolean(m.isError),
               body: clip(text(m.content)) });
        break;
      }
      case 'todo/write': {
        const todos = Array.isArray(d.todos) ? d.todos : [];
        if (!todos.length) break;
        push({ step_type: 'decision', __ms: r.time,
               body: clip('plan:\n' + todos.map((t) => `- [${t.status || '?'}] ${t.text || t.content || ''}`).join('\n')) });
        break;
      }
      case 'turn/end': {
        if (d.reason && d.reason !== 'completed') {
          push({ step_type: 'observation', __ms: r.time, body: `turn ended: ${d.reason}` });
        }
        break;
      }
      default:
        break;
    }
  }

  if (!steps.length) {
    console.error('no steps derived from ' + input);
    process.exit(3);
  }

  // Redact on the parsed value tree, not on serialized JSON: replacing text
  // inside a JSON string can otherwise break quoting and silently drop lines.
  const lines = steps.map((s) => JSON.stringify(deepRedact(s)));

  // Fail loudly rather than ship a credential.
  const leaks = [];
  lines.forEach((line, i) => {
    DETECTORS.forEach((re, pi) => {
      re.lastIndex = 0;
      if (re.test(line)) leaks.push(`${i + 1}/d${pi}`);
    });
  });
  if (leaks.length) {
    console.error(`refusing to write: credential-shaped text still present at ${leaks.slice(0, 10).join(',')}`);
    process.exit(4);
  }

  fs.writeFileSync(output, lines.join('\n') + '\n', 'utf8');
  const byType = steps.reduce((acc, s) => { acc[s.step_type] = (acc[s.step_type] || 0) + 1; return acc; }, {});
  console.log(JSON.stringify({ input, output, steps: steps.length, by_type: byType,
                               redactions: redactionCount,
                               dropped_unpaired_calls: rows.filter((r) => r.type === 'tool/call' && !answered.has(String(r.data?.callId ?? ''))).length }, null, 2));
}

main();
