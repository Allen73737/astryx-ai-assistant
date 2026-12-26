"""Task-List Planner — Pre-loop query decomposition and multi-step execution.

Inspired by isair/jarvis planner architecture:
- Decomposes complex user requests into discrete executable task steps
- Direct step resolver for tool dispatching
- Prevents context rot and ensures deterministic tool execution
"""

from __future__ import annotations

import json
import re
from typing import Any, AsyncGenerator, Dict, List, Optional
import structlog

logger = structlog.get_logger(__name__)


class TaskStep:
    def __init__(self, step_id: int, description: str, tool_name: Optional[str] = None, tool_args: Optional[dict] = None):
        self.step_id = step_id
        self.description = description
        self.tool_name = tool_name
        self.tool_args = tool_args or {}
        self.status = "pending"  # pending, running, completed, failed
        self.result: Any = None

    def to_dict(self) -> dict:
        return {
            "id": self.step_id,
            "description": self.description,
            "tool_name": self.tool_name,
            "status": self.status,
            "result": self.result,
        }


class TaskPlanner:
    def __init__(self):
        pass

    async def plan_query(self, query: str, available_tools: List[str], llm_client: Any) -> List[TaskStep]:
        """Decompose complex user prompt into structured execution steps."""
        # Simple heuristic: if query requires simple conversation, single step
        query_lower = query.lower()
        if len(query.split()) < 6 or not any(k in query_lower for k in ["and then", "after that", "search and", "find and", "check and"]):
            return [TaskStep(step_id=1, description=query)]

        prompt = f"""Decompose the following user goal into 1-4 logical execution steps.
Goal: "{query}"

Available Tools: {", ".join(available_tools)}

Return ONLY a JSON list of objects:
[
  {{"step_id": 1, "description": "Step 1 goal", "tool_name": "tool_name_or_null"}},
  ...
]
"""
        try:
            response = await llm_client.generate_completion(
                messages=[{"role": "user", "content": prompt}],
                temperature=0.2,
                max_tokens=300
            )
            content = response.get("content", "").strip()
            # Extract JSON block
            json_match = re.search(r"\[.*\]", content, re.DOTALL)
            if json_match:
                raw_steps = json.loads(json_match.group(0))
                steps = []
                for item in raw_steps:
                    steps.append(TaskStep(
                        step_id=item.get("step_id", len(steps) + 1),
                        description=item.get("description", ""),
                        tool_name=item.get("tool_name")
                    ))
                if steps:
                    return steps
        except Exception as err:
            logger.warning("Task decomposition failed, falling back to direct execution", error=str(err))

        return [TaskStep(step_id=1, description=query)]


task_planner = TaskPlanner()
