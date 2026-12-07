"""Strict local validation against the schema and *sent* source fragments."""
import json
from collections import defaultdict

from jsonschema import Draft202012Validator

from stage3_io import DIMS


def unique_keys(pairs):
    result = {}
    for k, v in pairs:
        if k in result:
            raise ValueError(f"duplicate key: {k}")
        result[k] = v
    return result


def invalid_number(token):
    raise ValueError(f"invalid numeric literal: {token}")


def verify(content, schema, passages):
    result = dict(json_valid=False, schema_valid=False, valid=False,
                  quote_total=0, quote_matched=0, errors=[])
    try:
        data = json.loads(content, object_pairs_hook=unique_keys, parse_constant=invalid_number)
    except (ValueError, TypeError, RecursionError) as e:
        result["errors"].append(str(e))
        return result
    result["json_valid"] = True
    errors = sorted(e.json_path + ": " + e.validator for e in Draft202012Validator(schema).iter_errors(data))
    if errors:
        result["errors"] = errors
        return result
    result["schema_valid"] = True
    fragments = defaultdict(list)
    for p in passages:
        fragments[p["paragraph_id"]].append(p["text"])
    for dim in DIMS:
        for e in data[dim].get("evidence", []):
            result["quote_total"] += 1
            pid, quote = e["paragraph_id"], e["quote"]
            if "〔评级已隐〕" not in quote and any(quote in s for s in fragments[pid]):
                result["quote_matched"] += 1
            else:
                result["errors"].append(f"{dim}: quote mismatch in {pid}")
    if not result["errors"]:
        scores = {dim: int(data[dim]["score"]) for dim in DIMS}
        result.update(valid=True, scores=scores, HCS=5 * (sum(scores.values()) - 5),
                      warning=int(max(scores.values()) >= 3))
    return result
