"""
solvers/logic_engine.py — Converts vague instructions into a JSON Task DAG

Input:  Natural language instruction + optional context dict
Output: TaskDAG — ordered list of atomic tasks with dependency graph

Example:
  "Find the best yield on NEAR, bridge 10 USD from Base, deposit it."
  → [research_yield, bridge_usdc_base_to_near, deposit_near]  (with depends_on)
"""

from __future__ import annotations

import json
import os
from typing import Any, Literal

import anthropic
from pydantic import BaseModel, Field

# ─────────────────────────────────────────────────────────────────────────────
# Schema
# ─────────────────────────────────────────────────────────────────────────────

class TaskNode(BaseModel):
    id: str = Field(description="Unique step ID, e.g. 'step_1'")
    type: str = Field(
        description=(
            "One of: research, swap, sign, deploy_contract, "
            "call_api, call_near, transfer, wait, verify"
        )
    )
    description: str = Field(description="One-line human-readable description")
    args: dict[str, Any] = Field(
        default_factory=dict,
        description="Step-specific arguments (varies by type)",
    )
    depends_on: list[str] = Field(
        default_factory=list,
        description="IDs of steps that must complete before this one",
    )
    shadow: bool = Field(
        default=True,
        description="Run in shadow/dry-run mode first (Safety Gate)",
    )


class TaskDAG(BaseModel):
    goal: str = Field(description="Restatement of the overall objective")
    nodes: list[TaskNode] = Field(description="Ordered list of atomic tasks")

    def execution_batches(self) -> list[list[TaskNode]]:
        """
        Topological sort → returns batches of nodes that can run in parallel.
        All nodes in a batch have their dependencies satisfied by prior batches.
        """
        completed: set[str] = set()
        remaining = list(self.nodes)
        batches: list[list[TaskNode]] = []
        while remaining:
            batch = [n for n in remaining if all(d in completed for d in n.depends_on)]
            if not batch:
                cycle_ids = [n.id for n in remaining]
                raise RuntimeError(f"DAG has unresolvable dependencies: {cycle_ids}")
            batches.append(batch)
            for n in batch:
                completed.add(n.id)
            remaining = [n for n in remaining if n.id not in completed]
        return batches

    def get(self, node_id: str) -> TaskNode:
        for n in self.nodes:
            if n.id == node_id:
                return n
        raise KeyError(f"Node '{node_id}' not found in DAG")


# ─────────────────────────────────────────────────────────────────────────────
# LLM prompt
# ─────────────────────────────────────────────────────────────────────────────

_SYSTEM = """\
You are the Logic Engine for the Sovereign Architect, an autonomous multi-chain AI agent.

Given a natural language instruction, decompose it into an ordered list of atomic steps.
Return ONLY a valid JSON object matching this schema — no prose, no markdown fences:

{
  "goal": "<restate the objective>",
  "nodes": [
    {
      "id": "step_1",
      "type": "<one of the types below>",
      "description": "<one-line description>",
      "args": { ... },
      "depends_on": [],
      "shadow": true
    }
  ]
}

TASK TYPES and their args:
- research:        { "urls": [...], "query": "..." }
- swap:            { "from_symbol": "USDC", "from_chain": "eth", "to_symbol": "NEAR",
                     "to_chain": "near", "amount_human": 10.0, "recipient": "...",
                     "slippage_bps": 100 }
- sign:            { "payload_type": "eip712|raw", "data": {...}, "path": "ethereum-1" }
- deploy_contract: { "chain": "near|evm", "template": "...", "constructor_args": {...} }
- call_api:        { "base_url": "...", "method": "GET|POST", "endpoint": "/...",
                     "body": {...}, "headers": {...} }
- call_near:       { "contract_id": "...", "method": "...", "args": {...},
                     "deposit_near": 0.0 }
- transfer:        { "token": "NEAR", "chain": "near", "to": "...", "amount_human": 1.0 }
- wait:            { "condition": "...", "timeout_seconds": 60 }
- verify:          { "check": "...", "expected": "..." }

RULES:
1. Each step has a unique id: "step_1", "step_2", ...
2. Use depends_on to express ordering. Steps with empty depends_on can run in parallel.
3. shadow=true by default (dry-run first). Only set false for trivially safe read operations.
4. Prefer swap over manual transfer+bridge sequences when cross-chain movement is needed.
5. Use research before call_api if the API schema is unknown.
6. Keep args concrete and minimal."""


# ─────────────────────────────────────────────────────────────────────────────
# Engine
# ─────────────────────────────────────────────────────────────────────────────

class LogicEngine:
    """
    Decomposes natural language instructions into executable Task DAGs.

    Usage:
        engine = LogicEngine()
        dag = await engine.decompose(
            "Bridge 10 USDC from Base to NEAR and stake it in the top yield vault"
        )
        for batch in dag.execution_batches():
            await asyncio.gather(*[execute(node) for node in batch])
    """

    def __init__(self, model: str = "claude-sonnet-4-6") -> None:
        self._client = anthropic.Anthropic(api_key=os.environ["ANTHROPIC_API_KEY"])
        self.model = model

    async def decompose(
        self,
        instruction: str,
        context: dict[str, Any] | None = None,
    ) -> TaskDAG:
        """Parse instruction into TaskDAG (async wrapper)."""
        import asyncio
        return await asyncio.get_event_loop().run_in_executor(
            None, self._decompose_sync, instruction, context
        )

    def _decompose_sync(
        self,
        instruction: str,
        context: dict[str, Any] | None = None,
    ) -> TaskDAG:
        context_block = ""
        if context:
            context_block = f"\n\nAvailable context:\n{json.dumps(context, indent=2)}"

        msg = self._client.messages.create(
            model=self.model,
            max_tokens=2048,
            system=_SYSTEM,
            messages=[{
                "role": "user",
                "content": f"Instruction: {instruction}{context_block}",
            }],
        )

        raw = msg.content[0].text.strip()
        # Strip markdown fences if LLM wraps in code block
        if raw.startswith("```"):
            parts = raw.split("```")
            raw = parts[1].lstrip("json").strip() if len(parts) > 1 else raw

        data = json.loads(raw)
        return TaskDAG(**data)

    def refine(self, dag: TaskDAG, feedback: str) -> TaskDAG:
        """
        Refine an existing DAG based on execution feedback or errors.
        Used by the main loop's self-fix mechanism.
        """
        instruction = (
            f"The following task plan failed with this feedback:\n{feedback}\n\n"
            f"Original goal: {dag.goal}\n"
            f"Original plan:\n{dag.model_dump_json(indent=2)}\n\n"
            "Produce a corrected TaskDAG that avoids the error."
        )
        return self._decompose_sync(instruction)
