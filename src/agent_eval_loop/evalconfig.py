"""evals/checks.json: which deterministic checks apply to which capability.

The file lives in the repository (it is policy, not data), next to the agent:

    {
      "version": 1,
      "capabilities": {
        "*": {"pii_in_output": true},
        "answer-customer": {
          "allowed_tools": ["search_kb", "open_ticket"],
          "forbidden_tools": ["delete_account"],
          "expected_tools": ["search_kb"],
          "max_tool_calls": 5,
          "output": {"type": "text"},
          "must_not_contain": ["(?i)as an ai"],
          "refusal": "never"
        }
      }
    }

"*" applies to every capability; a capability's own entry overrides it key by key.
"""

from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .errors import Error

EVALS_DIR = "evals"
CHECKS_FILE = "checks.json"

POLICY_KEYS = {
    "allowed_tools": list, "forbidden_tools": list, "expected_tools": list,
    "max_tool_calls": int, "output": dict, "must_contain": list, "must_not_contain": list,
    "refusal": str, "pii_in_output": bool, "allowed_domains": list, "planner": dict,
}
DEFAULT_POLICY: dict[str, Any] = {"pii_in_output": True}


def evals_dir(project_root: Path) -> Path:
    return project_root / EVALS_DIR


def canonical_hash(value: Any) -> str:
    data = json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return hashlib.sha256(data.encode()).hexdigest()[:16]


@dataclass
class ChecksConfig:
    capabilities: dict[str, dict] = field(default_factory=dict)
    path: Path | None = None

    @property
    def hash(self) -> str:
        return canonical_hash(self.capabilities)

    def policy_for(self, capability: str | None) -> dict:
        policy = dict(DEFAULT_POLICY)
        policy.update(self.capabilities.get("*", {}))
        if capability:
            policy.update(self.capabilities.get(capability, {}))
        return policy


def _validate_policy(name: str, policy: Any, where: Path) -> dict:
    if not isinstance(policy, dict):
        raise Error(f"{where}: capability {name!r} must be an object")
    for key, value in policy.items():
        if key not in POLICY_KEYS:
            raise Error(f"{where}: unknown key {key!r} in {name!r}. "
                        f"Known keys: {', '.join(sorted(POLICY_KEYS))}")
        if not isinstance(value, POLICY_KEYS[key]) or (POLICY_KEYS[key] is int and isinstance(value, bool)):
            raise Error(f"{where}: {name}.{key} must be a {POLICY_KEYS[key].__name__}")
    for key in ("must_contain", "must_not_contain"):
        for pattern in policy.get(key, []):
            try:
                re.compile(pattern)
            except (re.error, TypeError) as exc:
                raise Error(f"{where}: {name}.{key}: bad regular expression {pattern!r}: {exc}") from exc
    if policy.get("refusal") not in (None, "never", "always"):
        raise Error(f"{where}: {name}.refusal must be 'never' or 'always'")
    output = policy.get("output")
    if output is not None:
        if output.get("type") not in ("text", "json"):
            raise Error(f"{where}: {name}.output.type must be 'text' or 'json'")
        if not isinstance(output.get("required_fields", []), list):
            raise Error(f"{where}: {name}.output.required_fields must be a list")
    return policy


def load_checks(project_root: Path) -> ChecksConfig:
    """Reads evals/checks.json. Missing file: only the always-on checks run."""
    path = evals_dir(project_root) / CHECKS_FILE
    if not path.is_file():
        return ChecksConfig()
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise Error(f"Unreadable {path}: {exc}") from exc
    if not isinstance(data, dict) or data.get("version") != 1:
        raise Error(f"{path}: expected an object with \"version\": 1")
    caps = data.get("capabilities", {})
    if not isinstance(caps, dict):
        raise Error(f"{path}: \"capabilities\" must be an object")
    return ChecksConfig({name: _validate_policy(name, p, path) for name, p in caps.items()}, path)


def write_checks(project_root: Path, capabilities: dict[str, dict]) -> Path:
    folder = evals_dir(project_root)
    folder.mkdir(exist_ok=True)
    path = folder / CHECKS_FILE
    for name, policy in capabilities.items():
        _validate_policy(name, policy, path)
    path.write_text(json.dumps({"version": 1, "capabilities": capabilities}, indent=2,
                               ensure_ascii=False) + "\n", encoding="utf-8")
    return path
