import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { parseJsonl, steps, contentText, modelsSummary } from "./rollout.js";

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
  // list-of-parts and string forms of the same message count as the same prefix
  const s = steps(parseJsonl(t).calls);
  assert.equal(s[1].newContext, false);
  assert.equal(s[1].newMessages.length, 1);
});

test("missing output does not throw", () => {
  const r = parseJsonl(L({ model: "m", messages: [usr] }, { model: "m", messages: [usr, { role: "user", content: "z" }], output: null }));
  const s = steps(r.calls);
  assert.equal(s.length, 2);
  assert.equal(s[0].output, null);
  assert.equal(s[1].output, null);
});

test("missing messages does not throw", () => {
  const s = steps(parseJsonl(L({ model: "m", output: { content: "x" } }, { model: "m", messages: "nope", output: {} })).calls);
  assert.equal(s.length, 2);
  assert.deepEqual(s[0].newMessages, []);
  assert.equal(s[1].fullMessageCount, 0);
});

test("header-less file", () => {
  const r = parseJsonl(L({ model: "m", messages: [usr], output: { content: "x" } }));
  assert.deepEqual(r.header, {});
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

test("a record with an 'annotation' key AND messages is a call, as in argus_bench", () => {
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
