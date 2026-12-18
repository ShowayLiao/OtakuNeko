"""Source fingerprints and self-contained tool/result associations."""

import hashlib
import json
from typing import Any

from harness_core.events.observations import Observation


def text_digest(text: str) -> str:
    return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()


def tool_envelope(observation: Observation, result: str) -> str:
    payload: dict[str, Any] = {
        "invocation_id": observation.invocation_id,
        "capability_id": observation.capability_id,
        "action_id": observation.action_id,
        "status": observation.status.value,
        "error_code": observation.error_code,
        "original_digest": text_digest(observation.content),
        "output_digest": observation.output_digest,
        "result_truncated": result != observation.content,
        "result": result,
    }
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
