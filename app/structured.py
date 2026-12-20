"""Provider-compatible JSON schemas with stricter validation retained locally."""


def structured_format(model, name):
    def simplify(value):
        if isinstance(value, dict):
            return {
                key: simplify(item)
                for key, item in value.items()
                if key not in {"minLength", "maxLength", "minItems", "maxItems", "pattern", "title"}
            }
        if isinstance(value, list):
            return [simplify(item) for item in value]
        return value

    return {
        "type": "json_schema",
        "json_schema": {
            "name": name,
            "strict": True,
            "schema": simplify(model.model_json_schema()),
        },
    }
