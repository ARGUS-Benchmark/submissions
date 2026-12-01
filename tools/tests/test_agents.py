"""Rollouts with several agents go through the check like any other (the rules live in argus_utils)."""
import json

from test_cli import details, failed, hf_file, run_check

AGENTS = {"header": {"agents": {"planner": {"model": "Qwen/Qwen3-1.7B"}, "worker": {"model": "Qwen/Qwen3-1.7B", "parent": "planner"}}}}


def tag(fake_hf, name, agents_line=AGENTS, tags=("planner", "worker")):
    """Rewrite a fixture rollout: add the agents header after the first line and tag the model calls in turn."""
    p = hf_file(fake_hf, f"rollouts/{name}")
    lines = [json.loads(x) for x in p.read_text().splitlines() if x.strip()]
    out, n = [lines[0]] + ([agents_line] if agents_line else []), 0
    for obj in lines[1:]:
        if "messages" in obj:
            obj = {**obj, **({"agent": tags[n % len(tags)]} if tags else {})}
            n += 1
        out.append(obj)
    p.write_text("".join(json.dumps(o) + "\n" for o in out))


def test_multi_agent_rollouts_pass_the_check(tmp_path, fake_hf):
    for f in ("rollout_01.jsonl", "rollout_02.jsonl"):
        tag(fake_hf, f)
    rep, md, _ = run_check(tmp_path)
    assert rep["ok"] is True, rep["checks"]
    assert all(r["calls"] for r in rep["rollouts"])


def test_an_untagged_call_in_a_multi_agent_rollout_fails_the_check(tmp_path, fake_hf):
    tag(fake_hf, "rollout_01.jsonl")
    tag(fake_hf, "rollout_02.jsonl", tags=None)                      # declares agents, tags nothing
    rep, _, _ = run_check(tmp_path)
    assert [c["name"] for c in failed(rep)] == ["Submission is complete and well-formed"]
    assert "rollouts/rollout_02.jsonl: the header declares `agents`, so every call needs an `agent`" in details(rep)


def test_an_undeclared_agent_fails_the_check(tmp_path, fake_hf):
    tag(fake_hf, "rollout_01.jsonl", agents_line=None)
    rep, _, _ = run_check(tmp_path)
    assert "rollouts/rollout_01.jsonl: call 0: agent 'planner' is not declared in the header `agents`" in details(rep)
