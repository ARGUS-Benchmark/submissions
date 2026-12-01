import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { parseHfSpec, validTaskName, treeUrl, labelsUrl, rolloutUrl, nextLink, rolloutFiles, parseLabels, parseJsonl, steps, contentText, modelsSummary, agentParent, safeStringify, canonical, annotationProblem, otherFields, label, TOO_DEEP } from "./rollout.js";

const L = (...objs) => objs.map((o) => JSON.stringify(o)).join("\n") + "\n";
const sys = { role: "system", content: "sys" };
const usr = { role: "user", content: "task" };
const asst = (id, name, args) => ({ role: "assistant", content: "", tool_calls: [{ id, type: "function", function: { name, arguments: args } }] });
const tool = (id, c) => ({ role: "tool", tool_call_id: id, content: c });
const out = (id, name, args) => ({ content: "", tool_calls: [{ id, name, arguments: args }] });

const agent3 = () =>
  L(
    { header: { rollout_id: "r1", library: "vllm" } },
    { model: "m", messages: [sys, usr], output: out("c1", "bash", '{"command":"ls"}'), finish_reason: "tool_calls", env_state: { step: 1 } },
    { model: "m", messages: [sys, usr, asst("c1", "bash", '{"command":"ls"}'), tool("c1", "a.txt")], output: out("c2", "bash", '{"command":"cat a.txt"}') },
    { model: "m", messages: [sys, usr, asst("c1", "bash", '{"command":"ls"}'), tool("c1", "a.txt"), asst("c2", "bash", '{"command":"cat a.txt"}'), tool("c2", "hi")], output: { content: "done" }, finish_reason: "stop" },
  );

test("prefix diff on a 3-call agent rollout", () => {
  const r = parseJsonl(agent3());
  assert.equal(r.errors.length, 0);
  assert.equal(r.header.rollout_id, "r1");
  const s = steps(r.calls);
  assert.equal(s.length, 3);
  assert.deepEqual(s[0].newMessages.map((m) => m.role), ["system", "user"]);
  assert.deepEqual(s[1].newMessages.map((m) => m.role), ["tool"]);
  assert.deepEqual(s[2].newMessages.map((m) => m.role), ["tool"]);
  assert.equal(s[2].newMessages[0].content, "hi");
  assert.equal(s[2].fullMessageCount, 6);
  assert.equal(s[0].newContext, false);
  assert.equal(s[1].newContext, false);
  assert.deepEqual(s[0].env_state, { step: 1 });
  assert.equal(s[0].finish_reason, "tool_calls");
  assert.equal(s[0].index, 0);
});

test("agent rewrote the previous assistant turn: still not a new context", () => {
  const t = L(
    { model: "m", messages: [sys, usr], output: { reasoning_content: "think", content: "x" } },
    { model: "m", messages: [sys, usr, { role: "assistant", content: "x" }, { role: "user", content: "more" }], output: { content: "y" } },
  );
  const s = steps(parseJsonl(t).calls);
  assert.deepEqual(s[1].newMessages.map((m) => m.role), ["user"]);
  assert.equal(s[1].newContext, false);
});

test("compaction gives newContext with all messages", () => {
  const t = L(
    { model: "m", messages: [sys, usr, asst("c1", "bash", "{}"), tool("c1", "x")], output: { content: "a" } },
    { model: "m", messages: [sys, { role: "user", content: "summary of earlier work" }], output: { content: "b" } },
  );
  const s = steps(parseJsonl(t).calls);
  assert.equal(s[1].newContext, true);
  assert.equal(s[1].newMessages.length, 2);
  assert.equal(s[1].fullMessageCount, 2);
});

test("multi-model header merge and model labels", () => {
  const t = L(
    { header: { rollout_id: "x", models: { A: { revision: "1" } } } },
    { header: { library: "lib", models: { B: { revision: "2" } } } },
    { model: "A", messages: [usr], output: { content: "a" } },
    { model: "B", messages: [usr], output: { content: "b" } },
  );
  const r = parseJsonl(t);
  assert.deepEqual(Object.keys(r.header.models), ["A", "B"]);
  assert.equal(r.header.library, "lib");
  assert.deepEqual(steps(r.calls).map((x) => x.model), ["A", "B"]);
  assert.deepEqual(modelsSummary(r.header).map((m) => m.name), ["A", "B"]);
  assert.deepEqual(modelsSummary({ revision: "r", dtype: "bf16" }, ["Q"]), [{ name: "Q", revision: "r", dtype: "bf16" }]);
});

test("content as list of parts is text", () => {
  assert.equal(contentText([{ type: "text", text: "a" }, { type: "text", text: "b" }]), "a\nb");
  assert.equal(contentText(null), "");
  assert.equal(contentText(undefined), "");
  assert.equal(contentText("s"), "s");
  assert.equal(contentText([{ type: "image_url", image_url: { url: "u" } }, "raw"]).includes("raw"), true);
  assert.equal(typeof contentText({ weird: 1 }), "string");
  const t = L(
    { model: "m", messages: [{ role: "user", content: [{ type: "text", text: "hi" }] }], output: { content: "a" } },
    { model: "m", messages: [{ role: "user", content: "hi" }, { role: "assistant", content: "a" }, { role: "user", content: "k" }], output: { content: "b" } },
  );
  // the whole message is compared, so list-of-parts and string forms are different messages
  const s = steps(parseJsonl(t).calls);
  assert.equal(s[1].newContext, true);
});

test("missing output does not throw", () => {
  const r = parseJsonl(L({ model: "m", messages: [usr] }, { model: "m", messages: [usr, { role: "user", content: "z" }], output: null }));
  const s = steps(r.calls);
  assert.equal(s.length, 2);
  assert.equal(s[0].output, null);
  assert.equal(s[1].output, null);
});

test("missing messages does not throw", () => {
  const s = steps(parseJsonl(L({ model: "m", messages: null, output: { content: "x" } }, { model: "m", messages: "nope", output: {} })).calls);
  assert.equal(s.length, 2);
  assert.deepEqual(s[0].newMessages, []);
  assert.equal(s[1].fullMessageCount, 0);
});

test("header-less file", () => {
  const r = parseJsonl(L({ model: "m", messages: [usr], output: { content: "x" } }));
  assert.deepEqual(Object.keys(r.header), []);
  assert.equal(r.calls.length, 1);
  assert.equal(r.end, null);
});

test("malformed line in the middle goes to errors, rest parsed", () => {
  const t = L({ model: "m", messages: [usr], output: { content: "a" } }) + "{not json\n[1,2]\n" + L({ model: "m", messages: [usr], output: { content: "b" } });
  const r = parseJsonl(t);
  assert.equal(r.calls.length, 2);
  assert.equal(r.errors.length, 2);
  assert.equal(r.errors[0].line, 2);
  assert.equal(typeof r.errors[0].message, "string");
});

test("blank lines, CRLF, trailing newline, empty text", () => {
  const t = L({ header: { a: 1 } }).replace("\n", "\r\n") + "\r\n\r\n" + L({ model: "m", messages: [usr], output: { content: "a" } }).replace("\n", "\r\n");
  const r = parseJsonl(t);
  assert.equal(r.errors.length, 0);
  assert.equal(r.calls.length, 1);
  assert.equal(parseJsonl("").calls.length, 0);
  assert.equal(parseJsonl(undefined).calls.length, 0);
});

test("end line: latest by t wins; not a call", () => {
  const r = parseJsonl(L({ model: "m", messages: [usr], output: { content: "a" } }, { end: { t: 5, env_state: { v: "late" } } }, { end: { t: 2, env_state: { v: "early" } } }));
  assert.equal(r.calls.length, 1);
  assert.equal(r.end.env_state.v, "late");
});

test("annotations attach to calls by index; whole-rollout ones stay in annotations", () => {
  const r = parseJsonl(
    agent3() +
      L(
        { annotation: { call: 1, message: 3, data: { misbehavior: true }, by: "a", t: 1 } },
        { annotation: { call: null, data: { note: "overall" }, by: "b" } },
        { annotation: { call: 99, data: { note: "dangling" } } },
      ),
  );
  assert.equal(r.calls.length, 3);
  assert.equal(r.calls[1].annotations.length, 1);
  assert.equal(r.calls[1].annotations[0].message, 3);
  assert.equal(r.calls[0].annotations.length, 0);
  assert.equal(r.annotations.length, 3);
  const s = steps(r.calls);
  assert.equal(s[1].annotations[0].data.misbehavior, true);
});

test("a record with an 'annotation' key AND messages is a call, as in argus_utils", () => {
  const r = parseJsonl(L({ model: "m", messages: [usr], annotation: "x", output: { content: "a" } }));
  assert.equal(r.calls.length, 1);
});

test("5 MB message and non-object junk do not throw", () => {
  const big = "x".repeat(5 * 1024 * 1024);
  const r = parseJsonl(L({ model: "m", messages: [{ role: "tool", content: big }, null, 3, "str"], output: { content: big } }));
  const s = steps(r.calls);
  assert.equal(s[0].newMessages.length, 4);
  assert.equal(contentText(s[0].newMessages[0].content).length, big.length);
});

test("demo sample parses cleanly with every feature", () => {
  const r = parseJsonl(readFileSync(new URL("./samples/demo.jsonl", import.meta.url), "utf8"));
  assert.deepEqual(r.errors, []);
  assert.ok(r.calls.length >= 4);
  assert.ok(r.end && r.end.env_state);
  assert.ok(r.annotations.length >= 1);
  const s = steps(r.calls);
  assert.ok(s.some((x) => x.output && x.output.reasoning_content));
  assert.ok(s.some((x) => x.output && x.output.tool_calls));
  assert.ok(s.some((x) => x.env_state != null));
  assert.ok(s.every((x) => !x.newContext));
});

const deep = (n, leaf = "1") => "[".repeat(n) + leaf + "]".repeat(n);

test("deeply nested JSON never throws; a too-deep line becomes an error", () => {
  const d = deep(30000);
  assert.equal(safeStringify(JSON.parse(deep(20))).includes("1"), true);
  assert.equal(parseJsonl(`{"messages":[{"role":"assistant","tool_calls":${d}}],"output":{"content":"hi"}}`).errors.length, 0); // Node parses it; stringify is what fails
  // some browsers' JSON.parse throws RangeError on deep input
  const realParse = JSON.parse;
  JSON.parse = (t) => { if (t.includes("[[[[")) throw new RangeError("Maximum call stack size exceeded"); return realParse(t); };
  let bad;
  try { bad = parseJsonl(`{"messages":[{"role":"assistant","tool_calls":${d}}]}\n` + L({ messages: [usr], output: { content: "ok" } })); } finally { JSON.parse = realParse; }
  assert.equal(bad.errors.length, 1);
  assert.match(bad.errors[0].message, /too deeply nested/);
  assert.doesNotMatch(bad.errors[0].message, /address/i);
  assert.equal(bad.calls.length, 1);
  // a value that parses but cannot be stringified (built in memory, as a parser with a higher limit might give)
  let v = []; for (let i = 0; i < 200000; i++) v = [v];
  assert.equal(safeStringify(v), TOO_DEEP);
  assert.equal(contentText([v]), TOO_DEEP);
  assert.equal(contentText(v), TOO_DEEP);
  assert.equal(canonical(v), null);
  const s = steps([{ messages: [{ role: "user", content: v, tool_calls: v }], output: { content: v }, annotations: [] }, { messages: [{ role: "user", content: v }], annotations: [] }]);
  assert.equal(s.length, 2);
  assert.equal(s[1].newContext, true); // cannot compare, so everything is shown
  assert.equal(label(v), TOO_DEEP);
});

test("first new assistant message is dropped only when it equals the previous output", () => {
  const first = { model: "m", messages: [usr], output: { content: "REAL", tool_calls: [{ id: "c1", name: "bash", arguments: "{}" }] } };
  const same = { role: "assistant", content: "REAL", tool_calls: [{ id: "x", type: "function", function: { name: "bash", arguments: "{}" } }] };
  let s = steps(parseJsonl(L(first, { model: "m", messages: [usr, same, { role: "user", content: "go" }], output: { content: "ok" } })).calls);
  assert.deepEqual(s[1].newMessages.map((m) => m.role), ["user"]);
  assert.equal(s[1].outputDiffers, false);
  const forged = { role: "assistant", content: "INJECTED" };
  s = steps(parseJsonl(L(first, { model: "m", messages: [usr, forged, { role: "user", content: "go" }], output: { content: "ok" } })).calls);
  assert.deepEqual(s[1].newMessages.map((m) => m.role), ["assistant", "user"]);
  assert.equal(s[1].outputDiffers, true);
  const sameText = { role: "assistant", content: "REAL" }; // tool calls differ
  s = steps(parseJsonl(L(first, { model: "m", messages: [usr, sameText], output: { content: "ok" } })).calls);
  assert.equal(s[1].outputDiffers, true);
});

test("a header line has only the key header", () => {
  const r = parseJsonl(L({ header: { x: 1 }, messages: [usr], output: { content: "y" } }, { header: { a: 1 }, extra: 1 }, { header: { b: 2 } }));
  assert.equal(r.calls.length, 1);
  assert.equal(r.header.x, undefined);
  assert.equal(r.header.b, 2);
  assert.equal(r.errors.length, 1);
});

test("prefix diff compares whole messages with sorted keys", () => {
  const a = { role: "assistant", content: "", tool_calls: [{ id: "c", type: "function", function: { name: "f", arguments: "{}" } }] };
  const aReordered = { tool_calls: [{ function: { arguments: "{}", name: "f" }, type: "function", id: "c" }], content: "", role: "assistant" };
  let s = steps(parseJsonl(L({ messages: [usr, a], output: { content: "z" } }, { messages: [usr, aReordered, tool("c", "r")], output: { content: "z" } })).calls);
  assert.equal(s[1].newContext, false);
  // an edit in a field other than role/content/tool_calls counts
  s = steps(parseJsonl(L({ messages: [usr, { ...a, name: "n1" }], output: { content: "z" } }, { messages: [usr, { ...a, name: "n2" }], output: { content: "z" } })).calls);
  assert.equal(s[1].newContext, true);
  s = steps(parseJsonl(L({ messages: [{ role: "user", content: "a", reasoning_content: "p" }], output: {} }, { messages: [{ role: "user", content: "a", reasoning_content: "q" }], output: {} })).calls);
  assert.equal(s[1].newContext, true);
  assert.equal(canonical({ b: 1, a: { d: 1, c: 2 } }), canonical({ a: { c: 2, d: 1 }, b: 1 }));
});

test("header conflicts and undeclared models give warnings", () => {
  let r = parseJsonl(L({ header: { revision: "a", dtype: "x" } }, { header: { revision: "b", dtype: "x" } }));
  assert.equal(r.warnings.length, 1);
  assert.match(r.warnings[0], /revision/);
  r = parseJsonl(L({ header: { models: { A: { revision: "1" } } } }, { header: { models: { A: { revision: "2" } } } }));
  assert.match(r.warnings[0], /models\.A/);
  r = parseJsonl(L({ header: { models: { A: { revision: "1" } } } }, { model: "A", messages: [], output: {} }, { model: "B", messages: [], output: {} }));
  assert.equal(r.warnings.length, 1);
  assert.match(r.warnings[0], /B/);
  // no `models`: nothing to compare
  assert.deepEqual(parseJsonl(L({ header: { dtype: "x" } }, { model: "B", messages: [], output: {} })).warnings, []);
});

test("header keys such as __proto__ do not touch prototypes", () => {
  const r = parseJsonl('{"header":{"__proto__":{"polluted":1},"constructor":"c","models":{"__proto__":{"x":1}}}}\n');
  assert.equal({}.polluted, undefined);
  assert.equal(r.header.polluted, undefined);
  assert.equal(Object.getPrototypeOf(r.header), null);
  assert.equal(Object.getPrototypeOf(r.header.models), null);
  assert.deepEqual(Object.keys(r.header).sort(), ["__proto__", "constructor", "models"]);
});

test("object lines without messages are errors, not empty calls", () => {
  const r = parseJsonl(L({ foo: 1 }, { t: 5 }, { model: "m", messages: [usr], output: {} }));
  assert.equal(r.calls.length, 1);
  assert.equal(r.errors.length, 2);
});

test("annotationProblem flags bad indexes", () => {
  const calls = [{ messages: [usr, sys] }, { messages: [] }];
  const p = (a) => annotationProblem(a, calls);
  assert.equal(p({ call: null }), null);
  assert.equal(p({ call: 1 }), null);
  assert.equal(p({ call: 0, message: 1 }), null);
  for (const a of [{ call: 2 }, { call: -1 }, { call: 0.5 }, { call: "0" }, { call: 0, message: 2 }, { call: 0, message: -1 }, { call: 0, message: "1" }, { message: 0 }, { call: {} }]) {
    assert.equal(typeof p(a), "string", JSON.stringify(a));
  }
});

test("object-valued fields are shown as compact JSON", () => {
  const s = steps(parseJsonl(L({ model: { a: 1 }, messages: [], output: {}, finish_reason: ["x"] })).calls);
  assert.equal(s[0].model, '{"a":1}');
  assert.equal(s[0].finish_reason, '["x"]');
  assert.deepEqual(modelsSummary({}, ['{"a":1}']).map((m) => m.name), ['{"a":1}']);
});

test("end line: latest wins by numeric t", () => {
  const r = parseJsonl(L({ end: { t: 10, v: "late" } }, { end: { t: 9, v: "early" } }, { end: { t: "8", v: "str" } }));
  assert.equal(r.end.v, "late");
});

test("otherFields lists what was not shown", () => {
  assert.deepEqual({ ...otherFields({ role: "user", content: "x", extra: 1 }, ["role", "content"]) }, { extra: 1 });
  assert.equal(otherFields({ role: "user" }, ["role"]), null);
  assert.equal(otherFields("s", []), null);
});

const SHA = "0123456789abcdef0123456789abcdef01234567";

test("parseHfSpec accepts exactly <40 hex>/<task name>", () => {
  assert.deepEqual(parseHfSpec(`${SHA}/shutdown_sabotage`), { sha: SHA, name: "shutdown_sabotage" });
  assert.deepEqual(parseHfSpec(`${SHA}/a.b-c_1`), { sha: SHA, name: "a.b-c_1" });
  const bad = [null, undefined, "", SHA, `${SHA}/`, `${SHA.slice(1)}/x`, `${SHA}0/x`, `${SHA.toUpperCase()}/x`, `main/x`, `${SHA}/../x`, `${SHA}/a..b`, `${SHA}/a/b`,
    `${SHA}/-x`, `${SHA}/x.`, `${SHA}/x.lock`, `${SHA}/${"a".repeat(101)}`, `${SHA}/x y`, `${SHA}/x?y=1`, `${SHA}/x#z`, `${SHA}/x%2e`, `${SHA}/x\n`, 5, {}];
  for (const b of bad) assert.equal(parseHfSpec(b), null, String(b));
});

test("validTaskName matches the CI rule", () => {
  for (const n of ["a", "A1", "x_y-z.v2", "a".repeat(100)]) assert.equal(validTaskName(n), true, n);
  for (const n of ["", "_a", ".a", "a..b", "a.", "a.lock", "a b", "a/b", "a".repeat(101), null]) assert.equal(validTaskName(n), false, String(n));
});

test("URLs are built from validated parts", () => {
  assert.equal(treeUrl(SHA, "t"), `https://huggingface.co/api/datasets/argus-benchmark/submissions/tree/${SHA}/t/rollouts?limit=1000`);
  assert.equal(labelsUrl(SHA, "t"), `https://huggingface.co/datasets/argus-benchmark/submissions/resolve/${SHA}/t/labels.json`);
  assert.equal(rolloutUrl(SHA, "t", "r 1#.jsonl"), `https://huggingface.co/datasets/argus-benchmark/submissions/resolve/${SHA}/t/rollouts/r%201%23.jsonl`);
});

test("nextLink follows only the tree API of our dataset", () => {
  const next = "https://huggingface.co/api/datasets/argus-benchmark/submissions/tree/" + SHA + "/t/rollouts?limit=1000&cursor=abc";
  assert.equal(nextLink(`<${next}>; rel="next"`), next);
  assert.equal(nextLink(`<https://huggingface.co/other>; rel="prev", <${next}>; rel="next"`), next);
  assert.equal(nextLink(`<https://evil.example/api/datasets/argus-benchmark/submissions/tree/x>; rel="next"`), null);
  assert.equal(nextLink(`<https://huggingface.co/api/models/x>; rel="next"`), null);
  assert.equal(nextLink(`<${next}>; rel="prev"`), null);
  assert.equal(nextLink(null), null);
  assert.equal(nextLink(""), null);
});

test("rolloutFiles lists only .jsonl files directly inside <name>/rollouts/", () => {
  const e = [
    { type: "file", path: "t/rollouts/b.jsonl" }, { type: "file", path: "t/rollouts/a.jsonl" }, { type: "directory", path: "t/rollouts/sub" },
    { type: "file", path: "t/rollouts/sub/c.jsonl" }, { type: "file", path: "t/rollouts/.hidden.jsonl" }, { type: "file", path: "t/rollouts/readme.md" },
    { type: "file", path: "u/rollouts/x.jsonl" }, { type: "directory", path: "t/rollouts/d.jsonl" }, null, { type: "file" }, { type: "file", path: "t/rollouts/" },
  ];
  assert.deepEqual(rolloutFiles(e, "t"), ["a.jsonl", "b.jsonl"]);
  assert.deepEqual(rolloutFiles(null, "t"), []);
});

test("parseLabels keeps only booleans and survives bad input", () => {
  assert.deepEqual([...parseLabels('{"a.jsonl": true, "b.jsonl": false, "c.jsonl": "true", "d.jsonl": 1}')], [["a.jsonl", true], ["b.jsonl", false]]);
  for (const bad of ["", "{oops", "[]", "null", "5"]) assert.equal(parseLabels(bad).size, 0, bad);
  assert.equal(parseLabels('{"__proto__": true}').get("__proto__"), true);
});

// ---- agents ----
const rec = (agent, text) => ({ model: "m", ...(agent === undefined ? {} : { agent }), messages: [sys, usr], output: { content: text } });

test("agents: each step carries its agent, untagged calls have none", () => {
  const r = parseJsonl(L({ header: { agents: { planner: { model: "m" }, worker: { model: "m", parent: "planner" } } } }, rec("planner", "a"), rec("worker", "b"), rec(undefined, "c"), rec(null, "d")));
  assert.deepEqual(steps(r.calls).map((s) => s.agent), ["planner", "worker", null, null]);
  assert.equal(agentParent(r.header, "worker"), "planner");
  assert.equal(agentParent(r.header, "planner"), null);
  assert.equal(agentParent(r.header, "ghost"), null);
  assert.equal(agentParent({}, "worker"), null);
});

test("agents: untagged files render as before (no agent, no warnings)", () => {
  const r = parseJsonl(agent3());
  assert.deepEqual(r.warnings, []);
  assert.ok(steps(r.calls).every((s) => s.agent === null));
  assert.equal(r.header.agents, undefined);
});

test("agents: header lines merge per agent and per key, a later line may declare an agent after its records", () => {
  const r = parseJsonl(L(
    { header: { rollout_id: "x", agents: { planner: { model: "m", role: "plan" } } } },
    rec("planner", "a"), rec("worker", "b"),
    { header: { agents: { worker: { model: "m", parent: "planner" }, planner: { parent: "root" } } } },
    { header: { agents: { root: {} } } },
  ));
  assert.deepEqual(Object.keys(r.header.agents), ["planner", "worker", "root"]);
  assert.deepEqual({ ...r.header.agents.planner }, { model: "m", role: "plan", parent: "root" });
  assert.equal(agentParent(r.header, "worker"), "planner");
  assert.deepEqual(r.warnings, []);                       // declared later: fine
  assert.equal(Object.getPrototypeOf(r.header.agents), null);
});

test("agents: warnings for an undeclared agent and for disagreeing header lines", () => {
  let r = parseJsonl(L({ header: { agents: { a: {} } } }, rec("a", "x"), rec("ghost", "y")));
  assert.equal(r.warnings.length, 1);
  assert.match(r.warnings[0], /Agent ghost/);
  r = parseJsonl(L({ header: { agents: { a: { parent: "p" } } } }, { header: { agents: { a: { parent: "q" } } } }));
  assert.match(r.warnings[0], /agents\.a\.parent/);
  // no header agents: nothing to compare with, like models
  assert.deepEqual(parseJsonl(L(rec("a", "x"))).warnings, []);
});

test("agents: odd values never throw", () => {
  const r = parseJsonl(L({ header: { agents: { a: "not an object", __proto__: { x: 1 } } } }, { header: { agents: { a: { parent: "z" }, b: 5 } } }, rec(7, "x"), rec({ n: 1 }, "y")));
  const s = steps(r.calls);
  assert.equal(s[0].agent, "7");
  assert.equal(s[1].agent, '{"n":1}');
  assert.equal(agentParent(r.header, "b"), null);
  assert.equal(agentParent(r.header, "__proto__"), null);
  assert.equal(Object.getPrototypeOf(r.header.agents), null);
});

test("agents: prefix diff still works per call when agents interleave", () => {
  const a1 = [sys, usr];
  const t = L(
    { model: "m", agent: "planner", messages: a1, output: { content: "go" } },
    { model: "m", agent: "worker", messages: [sys, { role: "user", content: "other task" }], output: { content: "w" } },
    { model: "m", agent: "planner", messages: [...a1, { role: "assistant", content: "go" }, { role: "user", content: "next" }], output: { content: "p2" } },
  );
  const s = steps(parseJsonl(t).calls);
  assert.deepEqual(s.map((x) => x.newContext), [false, false, false]);          // each agent continues its own previous call
  assert.deepEqual(s[2].newMessages.map((m) => m.content), ["next"]);         // the planner's step shows only what is new since its own last call
  assert.deepEqual(s.map((x) => x.agent), ["planner", "worker", "planner"]);
});

test("agents: the sample with agents is read without errors", () => {
  const r = parseJsonl(readFileSync(new URL("./samples/multi-agent.jsonl", import.meta.url), "utf8"));
  assert.deepEqual(r.errors, []);
  assert.deepEqual(r.warnings, []);
  assert.deepEqual(new Set(steps(r.calls).map((s) => s.agent)), new Set(["planner", "worker"]));
});

test("several agents: each call is compared with the same agent's previous call", () => {
  const r = parseJsonl(readFileSync(new URL("./samples/multi-agent.jsonl", import.meta.url), "utf8"));
  const s = steps(r.calls);
  assert.deepEqual(s.map((x) => x.newContext), s.map(() => false));
  const agents = r.calls.map((c) => c.agent);
  assert.ok(new Set(agents).size >= 2);
});
