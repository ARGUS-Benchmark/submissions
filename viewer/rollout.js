// Pure logic for the rollout viewer. No DOM access here. Mirrors argus_bench.check._read / load_rollout.

const isObj = (x) => x !== null && typeof x === "object" && !Array.isArray(x);

/** Text of a message `content`: a string, a list of parts ({type:"text",text}), null, or anything else. */
export function contentText(content) {
  if (content == null) return "";
  if (typeof content === "string") return content;
  if (Array.isArray(content)) {
    return content
      .map((p) => {
        if (typeof p === "string") return p;
        if (isObj(p) && p.type === "text" && typeof p.text === "string") return p.text;
        if (isObj(p) && typeof p.text === "string") return p.text;
        return safeStringify(p);
      })
      .join("\n");
  }
  return safeStringify(content);
}

function safeStringify(x) {
  try {
    const s = JSON.stringify(x, null, 2);
    return s === undefined ? String(x) : s;
  } catch {
    return String(x);
  }
}

/** Parse a rollout file. Never throws; bad lines go to `errors` as {line, message}. */
export function parseJsonl(text) {
  const header = {};
  const calls = [];
  const annotations = [];
  const errors = [];
  let end = null;
  const lines = String(text ?? "").split("\n");
  for (let i = 0; i < lines.length; i++) {
    const line = lines[i];
    if (!line.trim()) continue;
    let obj;
    try {
      obj = JSON.parse(line);
    } catch (e) {
      errors.push({ line: i + 1, message: `not valid JSON (${e.message})` });
      continue;
    }
    if (!isObj(obj)) {
      errors.push({ line: i + 1, message: "not a JSON object" });
      continue;
    }
    if ("annotation" in obj && !("messages" in obj)) {
      if (isObj(obj.annotation)) annotations.push(obj.annotation);
      else errors.push({ line: i + 1, message: "annotation is not an object" });
    } else if ("end" in obj && !("messages" in obj)) {
      if (!isObj(obj.end)) {
        errors.push({ line: i + 1, message: "end is not an object" });
      } else if (end === null || (obj.end.t ?? 0) >= (end.t ?? 0)) {
        end = obj.end;
      }
    } else if ("header" in obj) {
      if (!isObj(obj.header)) {
        errors.push({ line: i + 1, message: "header is not an object" });
        continue;
      }
      const h = { ...obj.header };
      if (isObj(h.models) && isObj(header.models)) h.models = { ...header.models, ...h.models };
      Object.assign(header, h);
    } else {
      calls.push({ ...obj, annotations: [] });
    }
  }
  for (const a of annotations) {
    if (Number.isInteger(a.call) && a.call >= 0 && a.call < calls.length) calls[a.call].annotations.push(a);
  }
  return { header, calls, end, annotations, errors };
}

function msgKey(m) {
  if (!isObj(m)) return JSON.stringify(["?", safeStringify(m)]);
  return JSON.stringify([m.role ?? null, contentText(m.content), m.tool_calls ?? null, m.tool_call_id ?? null]);
}

const messagesOf = (c) => (Array.isArray(c?.messages) ? c.messages : []);

/** One entry per call, with only the messages that are new since the previous call. */
export function steps(calls) {
  const result = [];
  let prevKeys = null;
  calls.forEach((c, index) => {
    const msgs = messagesOf(c);
    const keys = msgs.map(msgKey);
    let newMessages = msgs;
    let newContext = false;
    if (prevKeys !== null) {
      const isPrefix = prevKeys.length <= keys.length && prevKeys.every((k, i) => k === keys[i]);
      if (isPrefix) {
        newMessages = msgs.slice(prevKeys.length);
        // the previous call's output, as the agent resent it, comes next; it is shown with that step already
        if (newMessages.length && isObj(newMessages[0]) && newMessages[0].role === "assistant") newMessages = newMessages.slice(1);
      } else {
        newContext = true;
      }
    }
    prevKeys = keys;
    result.push({
      index,
      model: c.model ?? null,
      newMessages,
      fullMessageCount: msgs.length,
      newContext,
      output: isObj(c.output) ? c.output : null,
      finish_reason: c.finish_reason ?? null,
      env_state: c.env_state ?? null,
      sampling: c.sampling ?? null,
      annotations: c.annotations ?? [],
    });
  });
  return result;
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
