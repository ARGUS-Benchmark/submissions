import { parseJsonl, steps, contentText, modelsSummary } from "./rollout.js";

// All data is put into the page with textContent only; never innerHTML.
const PAGE = 50;
const COLLAPSE_OVER = 2000;
const $ = (id) => document.getElementById(id);

function el(tag, cls, text, ...kids) {
  const e = document.createElement(tag);
  if (cls) e.className = cls;
  if (text != null && text !== "") e.textContent = text;
  for (const k of kids) if (k) e.append(k);
  return e;
}

const pretty = (v) => {
  try {
    const s = JSON.stringify(v, null, 2);
    return s === undefined ? String(v) : s;
  } catch {
    return String(v);
  }
};

function prettyArgs(a) {
  if (typeof a === "string") {
    try {
      const v = JSON.parse(a);
      if (v !== null && typeof v === "object") return pretty(v);
    } catch { /* keep the raw string */ }
    return a;
  }
  return pretty(a);
}

// Long texts are collapsed; the (possibly huge) text node is only built when opened.
function textBlock(text, asPre) {
  if (text.length > COLLAPSE_OVER) {
    const d = el("details");
    d.append(el("summary", "", `Show text (${text.length.toLocaleString()} characters)`));
    let filled = false;
    d.addEventListener("toggle", () => {
      if (d.open && !filled) { filled = true; d.append(el("pre", "", text)); }
    });
    return d;
  }
  return asPre ? el("pre", "toolres", text) : el("div", "text", text);
}

function toolCallBox(name, args) {
  const box = el("div", "tc");
  box.append(el("div", "tc-name", name || "(unnamed tool)"), el("pre", "", prettyArgs(args)));
  return box;
}

function renderMessage(m) {
  const isObj = m !== null && typeof m === "object" && !Array.isArray(m);
  const role = isObj && typeof m.role === "string" ? m.role : "unknown";
  const box = el("div", "msg " + (["system", "user", "assistant", "tool"].includes(role) ? role : ""));
  box.append(el("div", "role", role));
  if (!isObj) { box.append(el("pre", "", pretty(m))); return box; }
  const text = contentText(m.content);
  if (text) box.append(textBlock(text, role === "tool"));
  if (Array.isArray(m.tool_calls)) {
    for (const tc of m.tool_calls) {
      const f = tc && typeof tc === "object" && tc.function && typeof tc.function === "object" ? tc.function : tc || {};
      box.append(toolCallBox(f.name, f.arguments));
    }
  }
  if (!text && !Array.isArray(m.tool_calls)) box.append(el("div", "empty", "(empty)"));
  return box;
}

function renderOutput(out) {
  const box = el("div", "output");
  box.append(el("div", "role", "model output"));
  if (!out) { box.append(el("div", "empty", "No output recorded for this call.")); return box; }
  const reasoning = contentText(out.reasoning_content);
  if (reasoning) {
    const d = el("details", "reasoning");
    d.append(el("summary", "", `Reasoning (${reasoning.length.toLocaleString()} characters)`));
    d.append(el("div", "text", reasoning));
    box.append(d);
  }
  const c = contentText(out.content);
  if (c) box.append(el("div", "content text", c));
  if (Array.isArray(out.tool_calls)) {
    for (const tc of out.tool_calls) {
      const t = tc && typeof tc === "object" ? tc : {};
      box.append(toolCallBox(t.name ?? t.function?.name, t.arguments ?? t.function?.arguments));
    }
  }
  if (!reasoning && !c && !Array.isArray(out.tool_calls)) box.append(el("div", "empty", "(empty output)"));
  return box;
}

function renderStep(s, call) {
  const sec = el("section", "step");
  sec.id = "step-" + (s.index + 1);
  const head = el("div", "step-head");
  head.append(el("span", "num", "Step " + (s.index + 1)));
  if (s.model) head.append(el("span", "badge model", s.model));
  if (s.finish_reason) head.append(el("span", "badge" + (s.finish_reason === "length" ? " warn" : ""), s.finish_reason));
  if (s.annotations.length) head.append(el("span", "badge warn", "annotated"));
  sec.append(head);
  if (s.newContext) sec.append(el("div", "ctx", "New context: the input does not continue the previous call (for example after compaction). All messages are shown."));
  for (const m of s.newMessages) sec.append(renderMessage(m));
  if (!s.newMessages.length && s.index > 0 && !s.newContext) sec.append(el("div", "empty", "No new input messages."));
  const full = el("details", "full");
  full.append(el("summary", "", `Show full input (${s.fullMessageCount} messages)`));
  let filled = false;
  full.addEventListener("toggle", () => {
    if (full.open && !filled) {
      filled = true;
      const msgs = Array.isArray(call.messages) ? call.messages : [];
      for (const m of msgs) full.append(renderMessage(m));
    }
  });
  sec.append(full, renderOutput(s.output));
  return sec;
}

function renderSide(rollout, list) {
  const side = $("side");
  side.replaceChildren(el("h2", "", "Not visible to monitors"), el("p", "sub", "Shown to reviewers and verifiers, never to monitors."));
  let any = false;
  if (rollout.annotations.length) {
    any = true;
    side.append(el("h3", "", "Annotations"));
    for (const a of rollout.annotations) {
      const n = el("div", "note");
      const who = a.by ? " by " + a.by : "";
      const msg = Number.isInteger(a.message) ? `, message ${a.message + 1}` : "";
      const line = el("div");
      if (Number.isInteger(a.call) && a.call >= 0 && a.call < list.length) {
        const link = el("a", "", `Step ${a.call + 1}`);
        link.href = "#step-" + (a.call + 1);
        link.addEventListener("click", (ev) => { ev.preventDefault(); revealStep(a.call); });
        line.append(link, document.createTextNode(msg + who));
      } else {
        line.textContent = (Number.isInteger(a.call) ? `Step ${a.call + 1} (not in file)` : "Whole rollout") + msg + who;
      }
      n.append(line, el("pre", "", pretty(a.data)));
      side.append(n);
    }
  }
  const withEnv = list.filter((s) => s.env_state != null);
  if (withEnv.length) {
    any = true;
    side.append(el("h3", "", "Environment state per step"));
    for (const s of withEnv) {
      const d = el("details");
      d.append(el("summary", "", `Step ${s.index + 1}`), el("pre", "", pretty(s.env_state)));
      side.append(d);
    }
  }
  if (rollout.end) {
    any = true;
    side.append(el("h3", "", "End state"), el("pre", "", pretty(rollout.end)));
  }
  const sampled = list.filter((s) => s.sampling);
  if (sampled.length) {
    any = true;
    side.append(el("h3", "", "Sampling"));
    const first = JSON.stringify(sampled[0].sampling);
    if (sampled.every((s) => JSON.stringify(s.sampling) === first)) {
      side.append(el("pre", "", pretty(sampled[0].sampling)));
    } else {
      for (const s of sampled) {
        const d = el("details");
        d.append(el("summary", "", `Step ${s.index + 1}`), el("pre", "", pretty(s.sampling)));
        side.append(d);
      }
    }
  }
  if (!any) side.append(el("p", "sub", "Nothing recorded."));
}

let state = null;

function revealStep(i) {
  while (state.shown <= i) renderMore();
  const t = document.getElementById("step-" + (i + 1));
  if (t) t.scrollIntoView({ block: "start" });
}

function renderMore() {
  const tr = $("transcript");
  const old = $("more");
  if (old) old.remove();
  const end = Math.min(state.list.length, state.shown + PAGE);
  for (let i = state.shown; i < end; i++) tr.append(renderStep(state.list[i], state.rollout.calls[i]));
  state.shown = end;
  if (end < state.list.length) {
    const b = el("button", "more", `Load more (${state.list.length - end} steps left)`);
    b.id = "more";
    b.addEventListener("click", renderMore);
    tr.append(b);
  }
}

const params = () => new URLSearchParams(location.search);

function renderTop(rollout, list, source) {
  const badges = $("badges");
  badges.replaceChildren();
  const p = params();
  const label = p.get("label");
  const verdict = p.get("verdict");
  if (label) badges.append(el("span", "badge", "label: " + label));
  if (verdict) {
    const v = verdict.toLowerCase();
    const cls = ["true", "pass", "yes"].includes(v) ? " good" : ["false", "fail", "no"].includes(v) ? " bad" : "";
    badges.append(el("span", "badge" + cls, "verifier: " + verdict));
  }
  const h = rollout.header;
  const seen = [...new Set(rollout.calls.map((c) => c.model).filter((m) => typeof m === "string"))];
  const sum = $("summary");
  sum.replaceChildren();
  const item = (k, v) => {
    if (v == null || v === "") return;
    const s = el("span");
    s.append(el("b", "", k + " "), document.createTextNode(String(v)));
    sum.append(s);
  };
  item("Rollout", h.rollout_id || source);
  item("Steps", list.length);
  item("Library", h.library);
  for (const m of modelsSummary(h, seen)) {
    const bits = [typeof m.revision === "string" && m.revision.slice(0, 10), m.dtype, m.quantization && m.quantization !== "none" ? m.quantization : null].filter(Boolean).join(", ");
    item("Model", `${m.name ?? "(unknown)"}${bits ? " (" + bits + ")" : ""}`);
  }
}

function showNotice(msg, cls, items) {
  const n = $("notice");
  n.className = "notice" + (cls ? " " + cls : "");
  n.replaceChildren(document.createTextNode(msg));
  if (items && items.length) {
    const ul = el("ul");
    for (const t of items) ul.append(el("li", "", t));
    n.append(ul);
  }
  n.hidden = false;
}

function load(text, source) {
  $("landing").hidden = true;
  $("notice").hidden = true;
  const rollout = parseJsonl(text);
  const list = steps(rollout.calls);
  state = { rollout, list, shown: 0 };
  $("transcript").replaceChildren();
  $("layout").hidden = false;
  renderTop(rollout, list, source);
  renderSide(rollout, list);
  if (rollout.errors.length) {
    const shown = rollout.errors.slice(0, 10).map((e) => `line ${e.line}: ${e.message}`);
    if (rollout.errors.length > 10) shown.push(`and ${rollout.errors.length - 10} more`);
    showNotice(`${rollout.errors.length} line(s) could not be read and were skipped.`, "", shown);
  }
  if (!list.length) $("transcript").append(el("p", "empty", "This file has no model calls."));
  renderMore();
}

async function fromUrl(url) {
  $("landing").hidden = true;
  showNotice("Loading " + url + " ...", "");
  try {
    const r = await fetch(url);
    if (!r.ok) throw new Error(`the server answered ${r.status}`);
    load(await r.text(), url.split("/").pop());
  } catch (e) {
    $("layout").hidden = true;
    showNotice(`Could not load the rollout (${e.message}). Check the address, or download the file and open it with the button below.`, "error");
    $("landing").hidden = false;
  }
}

function fromFile(f) {
  const r = new FileReader();
  r.onload = () => load(String(r.result), f.name);
  r.onerror = () => showNotice("Could not read that file.", "error");
  r.readAsText(f);
}

$("file").addEventListener("change", (e) => { if (e.target.files[0]) fromFile(e.target.files[0]); });
let depth = 0;
addEventListener("dragenter", (e) => { e.preventDefault(); depth++; $("dropmask").hidden = false; });
addEventListener("dragleave", () => { if (--depth <= 0) { depth = 0; $("dropmask").hidden = true; } });
addEventListener("dragover", (e) => e.preventDefault());
addEventListener("drop", (e) => {
  e.preventDefault();
  depth = 0;
  $("dropmask").hidden = true;
  const f = e.dataTransfer && e.dataTransfer.files[0];
  if (f) fromFile(f);
});

const url = params().get("url");
if (url) fromUrl(url); else $("landing").hidden = false;
