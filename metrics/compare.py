"""Pair validation and deterministic comparison report construction."""

import hashlib
import json

from metrics.observations import evaluate_run, parse_observations
from runner.errors import ValidationError
from runner.integrity import (
    COMPARATOR_VERSION,
    SCHEMA_VERSION,
    canonical_json,
    check_schema_version,
    load_json_file,
    require_digest,
    require_int,
    require_str,
    resolve_inside,
    sha256_bytes,
)

PAIR_KEYS = {
    "schema_version",
    "pair_id",
    "baseline_manifest",
    "candidate_manifest",
    "declared_variables",
}
MANIFEST_KEYS = {
    "schema_version",
    "run_id",
    "acquisition",
    "case",
    "condition_id",
    "build",
    "fixture",
    "environment",
    "settings",
    "time_anchors",
    "planned_window",
    "completion",
    "evidence",
}
DECLARABLE_FIELDS = {"build.id", "build.revision", "condition_id"}
MISSING = object()


def _unknown_keys(obj, allowed, where):
    unknown = sorted(set(obj) - allowed)
    if unknown:
        raise ValidationError(f"{where}: unknown field(s): {', '.join(unknown)}")


def _require_keys(obj, required, where):
    missing = sorted(set(required) - set(obj))
    if missing:
        raise ValidationError(f"{where}: missing field(s): {', '.join(missing)}")


def _validate_declarable_field(field, where):
    require_str(field, f"{where}.field")
    if field in DECLARABLE_FIELDS:
        return
    if field.startswith("settings."):
        suffix = field[len("settings.") :]
        segments = suffix.split(".")
        if suffix and all(segments):
            return
    raise ValidationError(
        f"{where}: field {field!r} is not declarable; allowed fields are "
        "build.id, build.revision, condition_id and settings.<path>"
    )


def _validate_pair_shape(pair, raw_digest):
    check_schema_version(pair.get("schema_version"), "pair manifest")
    _unknown_keys(pair, PAIR_KEYS, "pair manifest")
    _require_keys(pair, PAIR_KEYS, "pair manifest")
    require_str(pair["pair_id"], "pair manifest.pair_id")
    require_str(pair["baseline_manifest"], "pair manifest.baseline_manifest")
    require_str(pair["candidate_manifest"], "pair manifest.candidate_manifest")
    if not isinstance(pair["declared_variables"], list):
        raise ValidationError("pair manifest.declared_variables: expected a list")
    seen_fields = set()
    declared = []
    for index, item in enumerate(pair["declared_variables"]):
        where = f"pair manifest.declared_variables[{index}]"
        if not isinstance(item, dict):
            raise ValidationError(f"{where}: expected an object")
        _unknown_keys(item, {"field", "baseline", "candidate", "reason"}, where)
        _require_keys(item, {"field", "baseline", "candidate"}, where)
        field = item["field"]
        _validate_declarable_field(field, where)
        if field in seen_fields:
            raise ValidationError(f"{where}: duplicate declared field {field!r}")
        seen_fields.add(field)
        if "reason" in item and not isinstance(item["reason"], str):
            raise ValidationError(f"{where}.reason: expected a string")
        declared.append(
            {
                "field": field,
                "baseline": item["baseline"],
                "candidate": item["candidate"],
                "reason": item.get("reason"),
            }
        )
    pair["declared_variables"] = declared
    return raw_digest


def _validate_manifest(obj, role, manifest_path, pair_dir):
    where = f"{role} manifest"
    check_schema_version(obj.get("schema_version"), where)
    _unknown_keys(obj, MANIFEST_KEYS, where)
    _require_keys(obj, MANIFEST_KEYS, where)
    require_str(obj["run_id"], f"{where}.run_id")

    acquisition = obj["acquisition"]
    if not isinstance(acquisition, dict):
        raise ValidationError(f"{where}.acquisition: expected an object")
    _unknown_keys(acquisition, {"kind", "origin", "parent_run_id"}, f"{where}.acquisition")
    _require_keys(acquisition, {"kind", "origin"}, f"{where}.acquisition")
    if acquisition["kind"] not in ("synthetic", "device"):
        raise ValidationError(
            f"{where}.acquisition.kind: must be 'synthetic' or 'device' "
            "(external reports are context only and replays are not trials)"
        )
    if acquisition["origin"] != acquisition["kind"]:
        raise ValidationError(
            f"{where}.acquisition.origin: must match acquisition.kind"
        )
    if "parent_run_id" in acquisition and acquisition["parent_run_id"] is not None:
        require_str(acquisition["parent_run_id"], f"{where}.acquisition.parent_run_id")

    case = obj["case"]
    if not isinstance(case, dict):
        raise ValidationError(f"{where}.case: expected an object")
    _unknown_keys(case, {"id", "revision"}, f"{where}.case")
    _require_keys(case, {"id", "revision"}, f"{where}.case")
    require_str(case["id"], f"{where}.case.id")
    require_str(case["revision"], f"{where}.case.revision")

    require_str(obj["condition_id"], f"{where}.condition_id")

    build = obj["build"]
    if not isinstance(build, dict):
        raise ValidationError(f"{where}.build: expected an object")
    _unknown_keys(build, {"id", "revision"}, f"{where}.build")
    _require_keys(build, {"id", "revision"}, f"{where}.build")
    require_str(build["id"], f"{where}.build.id")
    require_str(build["revision"], f"{where}.build.revision")

    fixture = obj["fixture"]
    if not isinstance(fixture, dict):
        raise ValidationError(f"{where}.fixture: expected an object")
    _unknown_keys(fixture, {"id", "digest"}, f"{where}.fixture")
    _require_keys(fixture, {"id", "digest"}, f"{where}.fixture")
    require_str(fixture["id"], f"{where}.fixture.id")
    require_digest(fixture["digest"], f"{where}.fixture.digest")

    environment = obj["environment"]
    if not isinstance(environment, dict):
        raise ValidationError(f"{where}.environment: expected an object")
    _unknown_keys(environment, {"class", "clock_id"}, f"{where}.environment")
    _require_keys(environment, {"class", "clock_id"}, f"{where}.environment")
    require_str(environment["class"], f"{where}.environment.class")
    require_str(environment["clock_id"], f"{where}.environment.clock_id")

    if not isinstance(obj["settings"], dict):
        raise ValidationError(f"{where}.settings: expected an object")

    anchors = obj["time_anchors"]
    if not isinstance(anchors, dict):
        raise ValidationError(f"{where}.time_anchors: expected an object")
    _unknown_keys(anchors, {"origin_event", "origin_elapsed_ms"}, f"{where}.time_anchors")
    _require_keys(anchors, {"origin_event", "origin_elapsed_ms"}, f"{where}.time_anchors")
    require_str(anchors["origin_event"], f"{where}.time_anchors.origin_event")
    require_int(anchors["origin_elapsed_ms"], f"{where}.time_anchors.origin_elapsed_ms", 0)

    window = obj["planned_window"]
    if not isinstance(window, dict):
        raise ValidationError(f"{where}.planned_window: expected an object")
    _unknown_keys(window, {"start_ms", "end_ms"}, f"{where}.planned_window")
    _require_keys(window, {"start_ms", "end_ms"}, f"{where}.planned_window")
    start = require_int(window["start_ms"], f"{where}.planned_window.start_ms", 0)
    end = require_int(window["end_ms"], f"{where}.planned_window.end_ms", 0)
    if start >= end:
        raise ValidationError(
            f"{where}.planned_window: start_ms must be less than end_ms"
        )

    completion = obj["completion"]
    if not isinstance(completion, dict):
        raise ValidationError(f"{where}.completion: expected an object")
    _unknown_keys(completion, {"state", "reason"}, f"{where}.completion")
    _require_keys(completion, {"state"}, f"{where}.completion")
    if completion["state"] not in ("complete", "incomplete"):
        raise ValidationError(
            f"{where}.completion.state: must be 'complete' or 'incomplete'"
        )
    if "reason" in completion:
        require_str(completion["reason"], f"{where}.completion.reason")

    evidence = obj["evidence"]
    if not isinstance(evidence, dict):
        raise ValidationError(f"{where}.evidence: expected an object")
    _unknown_keys(evidence, {"observations"}, f"{where}.evidence")
    _require_keys(evidence, {"observations"}, f"{where}.evidence")
    ev = evidence["observations"]
    if not isinstance(ev, dict):
        raise ValidationError(f"{where}.evidence.observations: expected an object")
    _unknown_keys(
        ev, {"path", "digest", "format"}, f"{where}.evidence.observations"
    )
    _require_keys(
        ev, {"path", "digest", "format"}, f"{where}.evidence.observations"
    )
    require_str(ev["path"], f"{where}.evidence.observations.path")
    require_digest(ev["digest"], f"{where}.evidence.observations.digest")
    if ev["format"] != "jsonl":
        raise ValidationError(
            f"{where}.evidence.observations.format: only 'jsonl' is supported"
        )

    run_dir = manifest_path.parent.resolve()
    fixture_path = run_dir / "fixture.json"
    if not fixture_path.is_file():
        raise ValidationError(f"{where}: broken reference; fixture.json not found")
    fixture_bytes = fixture_path.read_bytes()
    fixture_digest = sha256_bytes(fixture_bytes)
    if fixture_digest != fixture["digest"]:
        raise ValidationError(
            f"{where}: fixture digest mismatch; manifest {fixture['digest']} "
            f"does not match fixture.json {fixture_digest}"
        )
    try:
        fixture_obj = json.loads(fixture_bytes.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValidationError(f"{where}: fixture.json is not valid JSON: {exc}") from exc
    if not isinstance(fixture_obj, dict) or not isinstance(fixture_obj.get("id"), str):
        raise ValidationError(f"{where}: fixture.json must be an object with string id")
    if fixture_obj["id"] != fixture["id"]:
        raise ValidationError(
            f"{where}: fixture id mismatch; manifest {fixture['id']!r} "
            f"does not match fixture.json {fixture_obj['id']!r}"
        )

    obs_path = resolve_inside(
        run_dir, ev["path"], f"{where}.evidence.observations.path"
    )
    try:
        obs_path.resolve().relative_to(pair_dir.resolve())
    except ValueError as exc:
        raise ValidationError(
            f"{where}.evidence.observations.path: escapes the pair directory"
        ) from exc
    obs_bytes = obs_path.read_bytes()
    obs_digest = sha256_bytes(obs_bytes)
    if obs_digest != ev["digest"]:
        raise ValidationError(
            f"{where}: digest mismatch for evidence/observations; manifest "
            f"{ev['digest']} does not match file content {obs_digest}"
        )
    try:
        obs_text = obs_bytes.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise ValidationError(f"{where}: observations file is not valid UTF-8") from exc
    observations = parse_observations(obs_text, obj, role)
    manifest_bytes = manifest_path.read_bytes()
    return {
        "manifest": obj,
        "manifest_path": manifest_path,
        "run_dir": run_dir,
        "observations": observations,
        "fixture_digest": fixture_digest,
        "input_digests": {
            "manifest": sha256_bytes(manifest_bytes),
            "observations": obs_digest,
            "fixture": fixture_digest,
        },
    }


def _flatten_settings(settings, prefix=""):
    result = {}
    if isinstance(settings, dict) and settings:
        for key in sorted(settings):
            child = f"{prefix}.{key}" if prefix else key
            value = settings[key]
            if isinstance(value, dict) and value:
                result.update(_flatten_settings(value, child))
            else:
                result[child] = value
    else:
        result[prefix] = settings
    return result


def _path_value(obj, field):
    if field == "condition_id":
        return obj["condition_id"]
    if field in ("build.id", "build.revision"):
        return obj["build"][field.split(".", 1)[1]]
    if field.startswith("settings."):
        flat = _flatten_settings(obj["settings"])
        return flat.get(field[len("settings.") :], None)
    raise ValidationError(f"unknown declared field {field!r}")


def _settings_leaf_values(settings):
    flat = _flatten_settings(settings)
    return {f"settings.{key}": value for key, value in flat.items()}


def _check_declared_and_differences(pair, baseline, candidate):
    declared = {item["field"]: item for item in pair["declared_variables"]}
    for field, item in declared.items():
        base_value = _path_value(baseline["manifest"], field)
        cand_value = _path_value(candidate["manifest"], field)
        if canonical_json(base_value) != canonical_json(item["baseline"]):
            raise ValidationError(
                f"pair manifest: declared {field} baseline value does not match "
                "baseline manifest"
            )
        if canonical_json(cand_value) != canonical_json(item["candidate"]):
            raise ValidationError(
                f"pair manifest: declared {field} candidate value does not match "
                "candidate manifest"
            )
        if canonical_json(base_value) == canonical_json(cand_value):
            raise ValidationError(
                f"pair manifest: declared variable {field!r} does not differ "
                "between runs"
            )

    differences = {}
    for field in ("condition_id", "build.id", "build.revision"):
        base_value = _path_value(baseline["manifest"], field)
        cand_value = _path_value(candidate["manifest"], field)
        if canonical_json(base_value) != canonical_json(cand_value):
            differences[field] = (base_value, cand_value)
    base_leaves = _settings_leaf_values(baseline["manifest"]["settings"])
    cand_leaves = _settings_leaf_values(candidate["manifest"]["settings"])
    for field in sorted(set(base_leaves) | set(cand_leaves)):
        base_value = base_leaves.get(field, None)
        cand_value = cand_leaves.get(field, None)
        if canonical_json(base_value) != canonical_json(cand_value):
            differences[field] = (base_value, cand_value)

    for field, (base_value, cand_value) in sorted(differences.items()):
        if field not in declared:
            raise ValidationError(
                f"undeclared {field} difference prevents comparison: "
                f"baseline={canonical_json(base_value)} "
                f"candidate={canonical_json(cand_value)}; declare it in pair.json"
            )

    if declared:
        for field in sorted(declared):
            if field not in differences:
                raise ValidationError(
                    f"pair manifest: declared variable {field!r} has no difference "
                    "to declare"
                )


def _validate_comparability(baseline, candidate):
    b, c = baseline["manifest"], candidate["manifest"]
    if b["acquisition"]["kind"] != c["acquisition"]["kind"]:
        raise ValidationError(
            "origin mismatch prevents comparison: baseline "
            f"{b['acquisition']['kind']} vs candidate {c['acquisition']['kind']}; "
            "synthetic, device and external-report origins stay separate"
        )
    if canonical_json(b["case"]) != canonical_json(c["case"]):
        raise ValidationError(
            "case mismatch prevents comparison: baseline "
            f"{canonical_json(b['case'])} candidate {canonical_json(c['case'])}"
        )
    if (
        b["fixture"]["id"] != c["fixture"]["id"]
        or baseline["fixture_digest"] != candidate["fixture_digest"]
    ):
        raise ValidationError(
            "fixture mismatch prevents comparison: baseline "
            f"{b['fixture']['id']} {baseline['fixture_digest']} candidate "
            f"{c['fixture']['id']} {candidate['fixture_digest']}"
        )
    if (
        b["environment"]["class"] != c["environment"]["class"]
        or b["environment"]["clock_id"] != c["environment"]["clock_id"]
    ):
        raise ValidationError(
            "environment/clock mismatch prevents comparison: baseline "
            f"{b['environment']['class']}/{b['environment']['clock_id']} candidate "
            f"{c['environment']['class']}/{c['environment']['clock_id']}; "
            "unrelated clocks require a measured mapping (unsupported)"
        )
    if canonical_json(b["planned_window"]) != canonical_json(c["planned_window"]):
        raise ValidationError(
            "observation window mismatch prevents comparison: baseline "
            f"{canonical_json(b['planned_window'])} candidate "
            f"{canonical_json(c['planned_window'])}"
        )
    if canonical_json(b["time_anchors"]) != canonical_json(c["time_anchors"]):
        raise ValidationError(
            "time anchor mismatch prevents comparison: baseline "
            f"{canonical_json(b['time_anchors'])} candidate "
            f"{canonical_json(c['time_anchors'])}"
        )


def load_pair(pair_dir):
    from pathlib import Path

    pair_dir = Path(pair_dir)
    if not pair_dir.is_dir():
        raise ValidationError("pair directory not found")
    pair_dir = pair_dir.resolve()
    pair_path = pair_dir / "pair.json"
    if not pair_path.is_file():
        raise ValidationError("pair.json not found in pair directory")
    try:
        pair_bytes = pair_path.read_bytes()
        pair = json.loads(pair_bytes.decode("utf-8"))
    except UnicodeDecodeError as exc:
        raise ValidationError("pair manifest: not valid UTF-8") from exc
    except json.JSONDecodeError as exc:
        raise ValidationError(f"pair manifest: invalid JSON: {exc}") from exc
    if not isinstance(pair, dict):
        raise ValidationError("pair manifest: expected a JSON object")
    raw_digest = _validate_pair_shape(pair, sha256_bytes(pair_bytes))

    baseline_path = resolve_inside(
        pair_dir, pair["baseline_manifest"], "pair manifest.baseline_manifest"
    )
    candidate_path = resolve_inside(
        pair_dir, pair["candidate_manifest"], "pair manifest.candidate_manifest"
    )
    if baseline_path == candidate_path:
        raise ValidationError(
            "pair manifest: baseline and candidate must reference distinct run manifests"
        )
    baseline_obj = load_json_file(baseline_path, "baseline manifest")
    candidate_obj = load_json_file(candidate_path, "candidate manifest")
    baseline = _validate_manifest(baseline_obj, "baseline", baseline_path, pair_dir)
    candidate = _validate_manifest(candidate_obj, "candidate", candidate_path, pair_dir)

    base_id = baseline["manifest"]["run_id"]
    cand_id = candidate["manifest"]["run_id"]
    if base_id == cand_id:
        if (
            baseline["input_digests"]["observations"]
            == candidate["input_digests"]["observations"]
        ):
            raise ValidationError(
                f"duplicate run identity {base_id!r}: baseline and candidate share "
                "a run ID with identical content; matched copies require distinct "
                "fresh run IDs"
            )
        raise ValidationError(
            f"conflicting duplicate run identity {base_id!r}: baseline and "
            "candidate share a run ID with different content"
        )

    _validate_comparability(baseline, candidate)
    _check_declared_and_differences(pair, baseline, candidate)
    return {
        "pair_dir": pair_dir,
        "pair": pair,
        "pair_manifest_digest": raw_digest,
        "baseline": baseline,
        "candidate": candidate,
    }


def _metric_side(name, raw):
    if name == "startup_ms":
        side = {
            "status": raw["status"],
            "value": raw["value"],
            "reason": raw["reason"],
            "proxy_ms": raw.get("proxy_ms"),
            "exclusions": raw["exclusions"],
        }
        if raw["status"] == "ok":
            side["start_ms"] = raw["start_ms"]
            side["first_render_ms"] = raw["first_render_ms"]
        return side
    if name == "rebuffer_ms":
        return {
            "status": raw["status"],
            "value": raw["value"],
            "reason": raw["reason"],
            "interruptions": raw["interruptions"],
            "exclusions": raw["exclusions"],
        }
    return {
        "status": raw["status"],
        "value": raw["value"],
        "reason": raw["reason"],
        "mode": raw["mode"],
        "exclusions": raw["exclusions"],
    }


def _combine_metric(name, unit, base_side, cand_side):
    if base_side["status"] == "ok" and cand_side["status"] == "ok":
        delta = cand_side["value"] - base_side["value"]
        status = "ok"
        reason = None
    else:
        delta = None
        status = "inconclusive"
        parts = []
        if base_side["status"] != "ok":
            parts.append(f"baseline: {base_side['reason']}")
        if cand_side["status"] != "ok":
            parts.append(f"candidate: {cand_side['reason']}")
        reason = "; ".join(parts)
    return {
        "unit": unit,
        "baseline": base_side,
        "candidate": cand_side,
        "delta": delta,
        "status": status,
        "reason": reason,
    }


def build_report(pair_dir):
    loaded = load_pair(pair_dir)
    pair = loaded["pair"]
    baseline = loaded["baseline"]
    candidate = loaded["candidate"]
    base_eval = evaluate_run(baseline["manifest"], baseline["observations"], "baseline")
    cand_eval = evaluate_run(candidate["manifest"], candidate["observations"], "candidate")

    metrics = {}
    metrics["startup_ms"] = _combine_metric(
        "startup_ms",
        "ms",
        _metric_side("startup_ms", base_eval["startup_ms"]),
        _metric_side("startup_ms", cand_eval["startup_ms"]),
    )
    metrics["rebuffer_ms"] = _combine_metric(
        "rebuffer_ms",
        "ms",
        _metric_side("rebuffer_ms", base_eval["rebuffer_ms"]),
        _metric_side("rebuffer_ms", cand_eval["rebuffer_ms"]),
    )

    base_drop = base_eval["dropped_frames"]
    cand_drop = cand_eval["dropped_frames"]
    if base_drop is not None or cand_drop is not None:
        if base_drop is None:
            base_side = {
                "status": "unknown",
                "value": None,
                "reason": "no dropped-frame observations in baseline",
                "mode": None,
                "exclusions": [],
            }
        else:
            base_side = _metric_side("dropped_frames", base_drop)
        if cand_drop is None:
            cand_side = {
                "status": "unknown",
                "value": None,
                "reason": "no dropped-frame observations in candidate",
                "mode": None,
                "exclusions": [],
            }
        else:
            cand_side = _metric_side("dropped_frames", cand_drop)
        metrics["dropped_frames"] = _combine_metric(
            "dropped_frames", "frames", base_side, cand_side
        )

    differing = [
        name
        for name, metric in metrics.items()
        if metric["status"] == "ok" and metric["delta"] != 0
    ]
    inconclusive = [
        name for name, metric in metrics.items() if metric["status"] != "ok"
    ]
    if inconclusive:
        outcome = "inconclusive"
        details = "; ".join(
            f"{name} ({metrics[name]['reason']})" for name in inconclusive
        )
        summary = f"comparison inconclusive: {details}"
    elif differing:
        outcome = "difference"
        parts = []
        for name in differing:
            metric = metrics[name]
            sign = "+" if metric["delta"] > 0 else ""
            parts.append(f"{name} {sign}{metric['delta']} {metric['unit']}")
        summary = "candidate differs from baseline: " + ", ".join(parts)
    else:
        outcome = "no_difference"
        summary = "no difference in comparable metrics"

    origin = baseline["manifest"]["acquisition"]["kind"]
    limitations = [
        "Replay report is derived evidence and never counts as a new trial.",
        "Deltas are candidate minus baseline; positive means more elapsed time or dropped frames.",
        "Startup requires a genuine first-frame callback; readiness proxies are reported separately and never substituted.",
        "Rebuffer durations count only paired rebuffer_begin/rebuffer_end events during intended playback; initial startup, seeks, user pauses and ad transitions are excluded.",
        "Unrelated monotonic clocks are not mapped; different clock IDs prevent comparison.",
        "Dropped-frame evidence uses either increments or cumulative counter differences, never both; resets and missing samples make the metric inconclusive.",
    ]
    if origin == "synthetic":
        limitations.insert(
            0,
            "Synthetic inputs: results establish calculator behavior only, not player or device performance.",
        )

    body = {
        "schema_version": SCHEMA_VERSION,
        "comparator_version": COMPARATOR_VERSION,
        "replay": {
            "kind": "replay",
            "input_acquisition_kind": origin,
            "counts_as_new_trial": False,
        },
        "pair": {
            "pair_id": pair["pair_id"],
            "case": baseline["manifest"]["case"],
            "condition_id": baseline["manifest"]["condition_id"],
            "baseline_run_id": baseline["manifest"]["run_id"],
            "candidate_run_id": candidate["manifest"]["run_id"],
            "baseline_build": baseline["manifest"]["build"],
            "candidate_build": candidate["manifest"]["build"],
            "declared_changes": pair["declared_variables"],
            "input_digests": {
                "pair_manifest": loaded["pair_manifest_digest"],
                "fixture": baseline["fixture_digest"],
                "baseline_manifest": baseline["input_digests"]["manifest"],
                "baseline_observations": baseline["input_digests"]["observations"],
                "candidate_manifest": candidate["input_digests"]["manifest"],
                "candidate_observations": candidate["input_digests"]["observations"],
            },
        },
        "configuration": {
            "delta_convention": "candidate_minus_baseline",
            "units": {
                "startup_ms": "ms",
                "rebuffer_ms": "ms",
                "dropped_frames": "frames",
            },
            "startup": {
                "from": "play_requested",
                "to": "first_frame_rendered",
                "proxy_allowed": False,
            },
            "rebuffer": {
                "events": ["rebuffer_begin", "rebuffer_end"],
                "scope": "intended_playback_only",
                "excluded_contexts": ["initial_startup", "seek", "user_pause", "ad"],
            },
            "dropped_frames": {
                "modes": ["increment_sum", "cumulative_difference"],
                "mixed_modes_allowed": False,
                "interpolation": False,
            },
        },
        "metrics": metrics,
        "controls": {
            "matched_inputs": {
                "origin": True,
                "case": True,
                "fixture": True,
                "environment_and_clock": True,
                "settings_and_declared_changes": True,
                "observation_window": True,
                "time_anchors": True,
                "distinct_run_ids": True,
            },
            "declared_changes": pair["declared_variables"],
        },
        "limitations": limitations,
        "decision": {
            "outcome": outcome,
            "summary": summary,
            "metrics_differing": differing,
            "metrics_inconclusive": inconclusive,
        },
    }
    digest = hashlib.sha256(canonical_json(body).encode("utf-8")).hexdigest()[:16]
    report = {"report_id": f"replay-{digest}"}
    report.update(body)
    return report
