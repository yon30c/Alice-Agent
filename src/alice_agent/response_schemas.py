"""JSON Schemas used to constrain Ollama role responses."""

PLANNER_RESPONSE_SCHEMA = {
    "type": "object",
    "properties": {
        "should_decompose": {"type": "boolean"},
        "tasks": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "key": {"type": "string"},
                    "title": {"type": "string"},
                    "description": {"type": "string"},
                    "acceptance_criteria": {
                        "type": "array", "items": {"type": "string"}
                    },
                    "dependencies": {
                        "type": "array", "items": {"type": "string"}
                    },
                },
                "required": [
                    "key", "title", "description",
                    "acceptance_criteria", "dependencies",
                ],
            },
        },
    },
    "required": ["should_decompose", "tasks"],
}

WORKER_RESPONSE_SCHEMA = {
    "type": "object",
    "properties": {
        "result": {"type": "string"},
        "artifacts": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "name": {"type": "string"},
                    "content": {"type": "string"},
                    "media_type": {"type": "string"},
                },
                "required": ["name", "content", "media_type"],
            },
        },
    },
    "required": ["result", "artifacts"],
}

TOOL_WORKER_RESPONSE_SCHEMA = {
    "oneOf": [
        {
            "type": "object",
            "properties": {
                "type": {"const": "tool_call"},
                "name": {"type": "string"},
                "arguments": {"type": "object"},
            },
            "required": ["type", "name", "arguments"],
        },
        {
            "type": "object",
            "properties": {
                "type": {"const": "final"},
                "result": {"type": "string"},
                "artifacts": WORKER_RESPONSE_SCHEMA["properties"]["artifacts"],
            },
            "required": ["type", "result", "artifacts"],
        },
    ]
}

VERIFIER_RESPONSE_SCHEMA = {
    "type": "object",
    "properties": {
        "accepted": {"type": "boolean"},
        "reason": {"type": "string"},
    },
    "required": ["accepted", "reason"],
}
