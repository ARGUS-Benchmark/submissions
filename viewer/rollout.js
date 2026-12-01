// Pure logic for the rollout viewer. No DOM access here. Mirrors argus_utils.check._read / load_rollout.

export const isObj = (x) => x !== null && typeof x === "object" && !Array.isArray(x);

export const TOO_DEEP = "[too deeply nested to display]";

/** JSON text of any value; never throws (a value too deeply nested for JSON.stringify gives TOO_DEEP). */
export function safeStringify(x, space = 2) {
  try {
    const s = JSON.stringify(x, null, space);
    return s === undefined ? String(x) : s;
  } catch {
    return TOO_DEEP;
  }
}

/** Short text for a value that should be a string but may not be: strings as they are, anything else as compact JSON. */
export const label = (x) => (x == null ? null : typeof x === "string" ? x : safeStringify(x, 0));

/** Text of a message `content`: a string, a list of parts ({type:"text",text}), null, or anything else. Never throws. */
export function contentText(content) {
  if (content == null) return "";
  if (typeof content === "string") return content;
  if (Array.isArray(content)) {
    return content
      .map((p) => {
        if (typeof p === "string") return p;
        if (isObj(p) && typeof p.text === "string") return p.text;
        return safeStringify(p);
      })
      .join("\n");
  }
  return safeStringify(content);
}

function sortKeys(x) {
  if (Array.isArray(x)) return x.map(sortKeys);
  if (!isObj(x)) return x;
  const o = Object.create(null); // so a "__proto__" key stays an ordinary key
  for (const k of Object.keys(x).sort()) o[k] = sortKeys(x[k]);
  return o;
}

/** JSON text with object keys sorted, so equal values give equal text. null if the value is too deeply nested. */
export function canonical(x) {
  try {
    return JSON.stringify(sortKeys(x));
  } catch {
    return null;
  }
}

const num = (t) => (Number.isFinite(Number(t)) ? Number(t) : 0);

const sameJson = (a, b) => {
  const ca = canonical(a);
  return ca !== null && ca === canonical(b);
};

/** Why an annotation's call/message index is wrong, or null if it is fine. `call: null` means the whole rollout. */
export function annotationProblem(a, calls) {
  const isIndex = (v) => Number.isInteger(v) && v >= 0;
  if (a.call == null) return a.message == null ? null : "message given without a call";
  if (!isIndex(a.call) || a.call >= calls.length) return "call is not the index of a model call in this file";
  if (a.message == null) return null;
  if (!isIndex(a.message) || a.message >= messagesOf(calls[a.call]).length) return "message is not an index into that call's messages";
  return null;
}

/** Parse a rollout file. Never throws; bad lines go to `errors` as {line, message}; provenance problems go to `warnings` (strings). */
export function parseJsonl(text) {
  const header = Object.create(null); // header keys come from the file: no prototype to pollute
  const calls = [];
  const annotations = [];
  const errors = [];
  const warnings = [];
  const conflicts = new Set();
  let end = null;
  const lines = String(text ?? "").split("\n");
  for (let i = 0; i < lines.length; i++) {
    const line = lines[i];
    if (!line.trim()) continue;
    let obj;
    try {
      obj = JSON.parse(line);
    } catch (e) {
      const why = e instanceof RangeError ? "too deeply nested to read" : `not valid JSON (${e.message})`;
      errors.push({ line: i + 1, message: why });
      continue;
    }
    if (!isObj(obj)) {
      errors.push({ line: i + 1, message: "not a JSON object" });
      continue;
    }
    const keys = Object.keys(obj);
    if (keys.length === 1 && keys[0] === "header") {
      if (!isObj(obj.header)) {
        errors.push({ line: i + 1, message: "header is not an object" });
        continue;
      }
      mergeHeader(header, obj.header, conflicts);
    } else if ("messages" in obj) {
      calls.push({ ...obj, annotations: [] });
    } else if ("annotation" in obj) {
      if (isObj(obj.annotation)) annotations.push(obj.annotation);
      else errors.push({ line: i + 1, message: "annotation is not an object" });
    } else if ("end" in obj) {
      if (!isObj(obj.end)) errors.push({ line: i + 1, message: "end is not an object" });
      else if (end === null || num(obj.end.t) >= num(end.t)) end = obj.end;
    } else {
      errors.push({ line: i + 1, message: "not a model call (no messages), header, end or annotation line" });
    }
  }
  for (const a of annotations) {
    if (Number.isInteger(a.call) && a.call >= 0 && a.call < calls.length) calls[a.call].annotations.push(a);
  }
  for (const k of conflicts) warnings.push(`Header lines disagree about ${k}; the later value is shown.`);
  if (isObj(header.models)) {
    const seen = new Set(calls.map((c) => label(c.model)).filter((m) => m !== null));
    for (const m of seen) if (!(m in header.models)) warnings.push(`Model ${m} is used in the calls but not declared in the header's models.`);
  }
  if (isObj(header.agents)) {
    const seen = new Set(calls.map((c) => label(c.agent)).filter((a) => a !== null));
    for (const a of seen) if (!(a in header.agents)) warnings.push(`Agent ${a} is used in the calls but not declared in the header's agents.`);
  }
  return { header, calls, end, annotations, errors, warnings };
}

// Later header lines override earlier ones; `models` entries are merged per model, `agents` per agent (and per key inside an agent).
// Disagreements are recorded in `conflicts`.
function mergeHeader(header, h, conflicts) {
  for (const k of Object.keys(h)) {
    if (k === "agents" && isObj(h.agents) && isObj(header.agents)) {
      for (const a of Object.keys(h.agents)) {
        if (a in header.agents && isObj(header.agents[a]) && isObj(h.agents[a])) {
          for (const f of Object.keys(h.agents[a])) {
            if (f in header.agents[a] && !sameJson(header.agents[a][f], h.agents[a][f])) conflicts.add(`agents.${a}.${f}`);
          }
          header.agents[a] = Object.assign(Object.create(null), header.agents[a], h.agents[a]);
        } else header.agents[a] = h.agents[a];
      }
      continue;
    }
    if (k === "models" && isObj(h.models) && isObj(header.models)) {
      for (const m of Object.keys(h.models)) {
        if (m in header.models && !sameJson(header.models[m], h.models[m])) conflicts.add(`models.${m}`);
        header.models[m] = h.models[m];
      }
    } else {
      if (k in header && !sameJson(header[k], h[k])) conflicts.add(k);
      header[k] = (k === "models" || k === "agents") && isObj(h[k]) ? Object.assign(Object.create(null), h[k]) : h[k];
    }
  }
}

// Key for comparing messages between calls: the whole message, key order ignored.
let uncomparable = 0;
function msgKey(m) {
  return canonical(m) ?? TOO_DEEP + ++uncomparable; // never equal to another message
}

const messagesOf = (c) => (Array.isArray(c?.messages) ? c.messages : []);

const asList = (x) => (Array.isArray(x) ? x : []);
const toolCallsOf = (xs) => asList(xs).map((tc) => {
  const f = isObj(tc) && isObj(tc.function) ? tc.function : tc;
  return isObj(f) ? { name: f.name, arguments: f.arguments } : f;
});

// Is this assistant message (as the agent resent it) the same as what the previous call produced?
function isOutputOf(msg, out) {
  if (!isObj(msg) || msg.role !== "assistant" || !isObj(out)) return false;
  return contentText(msg.content) === contentText(out.content) && sameJson(toolCallsOf(msg.tool_calls), toolCallsOf(out.tool_calls));
}

/** One entry per call, with only the messages that are new since the previous call of the same agent
 *  (all calls count as one agent when there are no `agent` tags). */
export function steps(calls) {
  const result = [];
  const prevByAgent = new Map();          // agent -> {keys, index} of its previous call
  calls.forEach((c, index) => {
    const prev = prevByAgent.get(c.agent ?? null);
    const prevKeys = prev ? prev.keys : null;
    const msgs = messagesOf(c);
    const keys = msgs.map(msgKey);
    let newMessages = msgs;
    let newContext = false;
    let outputDiffers = false;
    if (prevKeys !== null) {
      const isPrefix = prevKeys.length <= keys.length && prevKeys.every((k, i) => k === keys[i]);
      if (isPrefix) {
        newMessages = msgs.slice(prevKeys.length);
        // the previous call's output, as the agent resent it, comes next; it is shown with that step already.
        // If it is not that output, it is shown and flagged.
        const first = newMessages[0];
        if (isObj(first) && first.role === "assistant") {
          if (isOutputOf(first, calls[prev.index].output)) newMessages = newMessages.slice(1);
          else outputDiffers = true;
        }
      } else {
        newContext = true;
      }
    }
    prevByAgent.set(c.agent ?? null, { keys, index });
    result.push({
      index,
      model: label(c.model),
      agent: label(c.agent),
      newMessages,
      fullMessageCount: msgs.length,
      newContext,
      outputDiffers,
      tools: c.tools ?? null,
      output: isObj(c.output) ? c.output : null,
      finish_reason: label(c.finish_reason),
      env_state: c.env_state ?? null,
      sampling: c.sampling ?? null,
      annotations: c.annotations ?? [],
    });
  });
  return result;
}

/** The fields of object `x` that are not in `shown`, as an object, or null if there are none. */
export function otherFields(x, shown) {
  if (!isObj(x)) return null;
  const rest = Object.create(null);
  let any = false;
  for (const k of Object.keys(x)) if (!shown.includes(k)) { rest[k] = x[k]; any = true; }
  return any ? rest : null;
}

/** The parent of agent `name` as declared in the header's `agents`, or null. */
export function agentParent(header, name) {
  const a = isObj(header?.agents) && name != null ? header.agents[name] : null;
  return isObj(a) ? label(a.parent) : null;
}

const RUN_FIELDS = ["revision", "dtype", "quantization", "chat_template"];

/** [{name, revision, dtype, ...}] for the header: declared `models`, else the single-model fields applied to the models seen in calls. */
export function modelsSummary(header, seenModels = []) {
  if (isObj(header?.models)) return Object.entries(header.models).map(([name, info]) => ({ name, ...(isObj(info) ? info : {}) }));
  const info = {};
  for (const k of RUN_FIELDS) if (header?.[k] != null) info[k] = header[k];
  const names = seenModels.length ? seenModels : [null];
  return names.map((n) => ({ name: n, ...info }));
}

// ---- "browse a submission" mode: ?hf=<40-hex commit>/<task name> ----

export const HF_DATASET = "argus-benchmark/submissions";
const SHA_RE = /^[0-9a-f]{40}$/;
const NAME_RE = /^[A-Za-z0-9][A-Za-z0-9_.-]{0,99}$/;

/** Task name rule, same as the CI: letters, digits, _ - . ; starts with a letter or digit; no "..", no trailing "." or ".lock"; at most 100 characters. */
export const validTaskName = (n) => typeof n === "string" && NAME_RE.test(n) && !n.includes("..") && !n.endsWith(".") && !n.endsWith(".lock");

/** {sha, name} from the value of ?hf= ("<sha>/<name>"), or null if it is not exactly that. Nothing else is ever put into a URL. */
export function parseHfSpec(spec) {
  if (typeof spec !== "string") return null;
  const i = spec.indexOf("/");
  if (i < 0) return null;
  const sha = spec.slice(0, i);
  const name = spec.slice(i + 1);
  return SHA_RE.test(sha) && validTaskName(name) ? { sha, name } : null;
}

const HF = "https://huggingface.co";
export const treeUrl = (sha, name) => `${HF}/api/datasets/${HF_DATASET}/tree/${sha}/${name}/rollouts?limit=1000`;
export const labelsUrl = (sha, name) => `${HF}/datasets/${HF_DATASET}/resolve/${sha}/${name}/labels.json`;
export const rolloutUrl = (sha, name, file) => `${HF}/datasets/${HF_DATASET}/resolve/${sha}/${name}/rollouts/${encodeURIComponent(file)}`;

/** The next page of a Hugging Face tree listing from the Link header (rel="next"), or null. Only the tree API of our dataset is followed. */
export function nextLink(header) {
  if (typeof header !== "string") return null;
  for (const part of header.split(/,\s*(?=<)/)) {
    const m = /^\s*<([^>]+)>\s*;\s*rel="?next"?/.exec(part);
    if (m && m[1].startsWith(`${HF}/api/datasets/${HF_DATASET}/tree/`)) return m[1];
  }
  return null;
}

/** File names of the rollouts in a tree listing (an array of {type, path}): *.jsonl files directly in <name>/rollouts/, not hidden. Sorted. */
export function rolloutFiles(entries, name) {
  const pre = `${name}/rollouts/`;
  const out = [];
  for (const e of Array.isArray(entries) ? entries : []) {
    if (!e || typeof e.path !== "string" || e.type !== "file" || !e.path.startsWith(pre)) continue;
    const f = e.path.slice(pre.length);
    if (f && !f.includes("/") && !f.startsWith(".") && f.endsWith(".jsonl")) out.push(f);
  }
  return out.sort();
}

/** labels.json text -> Map file -> true/false (only real booleans); an empty Map if it is missing or broken. */
export function parseLabels(text) {
  const m = new Map();
  try {
    const d = JSON.parse(text);
    if (isObj(d)) for (const [k, v] of Object.entries(d)) if (typeof v === "boolean") m.set(k, v);
  } catch { /* no labels */ }
  return m;
}
