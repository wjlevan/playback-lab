"""Observation schema validation and per-run metric extraction."""

import json

from runner.errors import ValidationError

CALLBACK_EVENTS = {
    "play_requested",
    "first_frame_rendered",
    "rebuffer_begin",
    "rebuffer_end",
    "seek_start",
    "seek_end",
    "user_pause",
    "user_resume",
    "ad_start",
    "ad_end",
    "observation_complete",
}
PROXY_EVENTS = {"first_frame_readiness_proxy"}
SAMPLED_EVENTS = {"dropped_frame_increment", "dropped_frame_counter"}
SUPPORTED_EVENTS = CALLBACK_EVENTS | PROXY_EVENTS | SAMPLED_EVENTS
EXPECTED_KIND = {
    **{event: "callback" for event in CALLBACK_EVENTS},
    **{event: "proxy" for event in PROXY_EVENTS},
    **{event: "sampled" for event in SAMPLED_EVENTS},
}
ALLOWED_OBSERVATION_KEYS = {
    "run_id",
    "source",
    "source_seq",
    "source_clock_id",
    "elapsed_ms",
    "event",
    "evidence_kind",
    "quality",
    "value",
    "unit",
    "missing_reason",
}


def _obs_int(obj, key, where, minimum=0):
    if key not in obj:
        raise ValidationError(f"{where}: missing required field {key!r}")
    value = obj[key]
    if isinstance(value, bool) or not isinstance(value, int):
        raise ValidationError(f"{where}: {key} must be an integer")
    if value < minimum:
        raise ValidationError(f"{where}: {key} must be >= {minimum}")
    return value


def parse_observations(text, manifest, label):
    """Parse and validate a JSONL observation file against its manifest."""
    lines = text.splitlines()
    if not lines or not any(line.strip() for line in lines):
        raise ValidationError(f"{label}: no observations found")

    observations = []
    previous_seq = None
    previous_elapsed = None

    for line_no, line in enumerate(lines, 1):
        where = f"{label} observation line {line_no}"
        if not line.strip():
            raise ValidationError(f"{where}: blank line not allowed")
        try:
            obj = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ValidationError(f"{where}: invalid JSON: {exc}") from exc
        if not isinstance(obj, dict):
            raise ValidationError(f"{where}: expected a JSON object")
        unknown = sorted(set(obj) - ALLOWED_OBSERVATION_KEYS)
        if unknown:
            raise ValidationError(f"{where}: unknown field(s): {', '.join(unknown)}")

        for key in (
            "run_id",
            "source",
            "source_clock_id",
            "event",
            "evidence_kind",
            "quality",
        ):
            if key not in obj or not isinstance(obj[key], str) or not obj[key]:
                raise ValidationError(f"{where}: {key} must be a non-empty string")

        if obj["run_id"] != manifest["run_id"]:
            raise ValidationError(
                f"{where}: broken reference; observation run_id {obj['run_id']!r} "
                f"does not match manifest run_id {manifest['run_id']!r}"
            )
        expected_clock = manifest["environment"]["clock_id"]
        if obj["source_clock_id"] != expected_clock:
            raise ValidationError(
                f"{where}: broken reference; observation source_clock_id "
                f"{obj['source_clock_id']!r} does not match manifest clock_id "
                f"{expected_clock!r}"
            )

        seq = _obs_int(obj, "source_seq", where, minimum=1)
        elapsed = _obs_int(obj, "elapsed_ms", where, minimum=0)
        if previous_seq is not None and seq <= previous_seq:
            raise ValidationError(
                f"{where}: source_seq must be strictly increasing "
                f"({previous_seq} then {seq})"
            )
        if previous_elapsed is not None and elapsed < previous_elapsed:
            raise ValidationError(
                f"{where}: elapsed_ms must be monotonic "
                f"({previous_elapsed} then {elapsed})"
            )
        window = manifest["planned_window"]
        if elapsed < window["start_ms"] or elapsed > window["end_ms"]:
            raise ValidationError(
                f"{where}: elapsed_ms {elapsed} is outside planned window "
                f"[{window['start_ms']}, {window['end_ms']}]"
            )
        previous_seq = seq
        previous_elapsed = elapsed

        event = obj["event"]
        if event not in SUPPORTED_EVENTS:
            raise ValidationError(f"{where}: unsupported event name {event!r}")
        kind = obj["evidence_kind"]
        if kind not in ("callback", "proxy", "sampled"):
            raise ValidationError(
                f"{where}: evidence_kind must be callback, proxy or sampled"
            )
        expected_kind = EXPECTED_KIND[event]
        if kind != expected_kind:
            raise ValidationError(
                f"{where}: event {event!r} must use evidence_kind {expected_kind!r}, "
                f"got {kind!r}"
            )
        if obj["quality"] not in ("exact", "missing"):
            raise ValidationError(f"{where}: quality must be 'exact' or 'missing'")
        if obj["quality"] == "missing":
            if not isinstance(obj.get("missing_reason"), str) or not obj["missing_reason"]:
                raise ValidationError(
                    f"{where}: missing_reason is required when quality is 'missing'"
                )
        elif "missing_reason" in obj:
            raise ValidationError(
                f"{where}: missing_reason is only allowed when quality is 'missing'"
            )

        has_value = "value" in obj
        has_unit = "unit" in obj
        if has_value != has_unit:
            raise ValidationError(f"{where}: value and unit must appear together")
        if has_value:
            value = obj["value"]
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                raise ValidationError(f"{where}: value must be a number")
            if not isinstance(obj["unit"], str) or not obj["unit"]:
                raise ValidationError(f"{where}: unit must be a non-empty string")
        if event in SAMPLED_EVENTS:
            if not has_value or not has_unit:
                raise ValidationError(
                    f"{where}: {event} requires integer value and unit 'frames'"
                )
            if isinstance(obj["value"], bool) or not isinstance(obj["value"], int):
                raise ValidationError(f"{where}: {event} value must be an integer")
            if obj["value"] < 0:
                raise ValidationError(f"{where}: {event} value must be >= 0")
            if obj["unit"] != "frames":
                raise ValidationError(f"{where}: {event} unit must be 'frames'")
        observations.append(obj)

    for event in ("play_requested", "first_frame_rendered", "observation_complete"):
        matches = [obs for obs in observations if obs["event"] == event]
        if len(matches) > 1:
            raise ValidationError(f"{label}: multiple {event} observations are not supported")
    complete = [obs for obs in observations if obs["event"] == "observation_complete"]
    if complete:
        if observations[-1]["event"] != "observation_complete":
            raise ValidationError(
                f"{label}: observation_complete must be the last observation"
            )
        if complete[0]["quality"] != "exact":
            raise ValidationError(
                f"{label}: observation_complete must have quality 'exact'"
            )
    return observations


def _exclusion(run_label, obs, reason):
    return {
        "run": run_label,
        "event": obs["event"],
        "source": obs["source"],
        "source_seq": obs["source_seq"],
        "elapsed_ms": obs["elapsed_ms"],
        "reason": reason,
    }


def _evaluate_startup(obs, label):
    exclusions = []
    play = next((o for o in obs if o["event"] == "play_requested"), None)
    first = next((o for o in obs if o["event"] == "first_frame_rendered"), None)
    proxies = [o for o in obs if o["event"] == "first_frame_readiness_proxy"]
    for proxy in proxies:
        exclusions.append(
            _exclusion(
                label,
                proxy,
                "readiness proxy reported separately; never used as first render",
            )
        )
    proxy_ms = proxies[0]["elapsed_ms"] if proxies else None

    if play is None:
        return {
            "status": "unknown",
            "value": None,
            "reason": "play_requested event missing",
            "proxy_ms": proxy_ms,
            "exclusions": exclusions,
        }
    if play["quality"] == "missing":
        return {
            "status": "unknown",
            "value": None,
            "reason": f"play_requested observation missing: {play['missing_reason']}",
            "proxy_ms": proxy_ms,
            "exclusions": exclusions,
        }
    if first is None:
        if proxies:
            reason = (
                "first render unknown: readiness proxy only; proxy at "
                f"{proxy_ms} ms is not a first-render callback"
            )
        else:
            reason = "first render unknown: first_frame_rendered callback missing"
        return {
            "status": "unknown",
            "value": None,
            "reason": reason,
            "proxy_ms": proxy_ms,
            "exclusions": exclusions,
        }
    if first["quality"] == "missing":
        return {
            "status": "unknown",
            "value": None,
            "reason": (
                f"first_frame_rendered observation missing: {first['missing_reason']}"
            ),
            "proxy_ms": proxy_ms,
            "exclusions": exclusions,
        }
    if first["elapsed_ms"] < play["elapsed_ms"]:
        raise ValidationError(
            f"{label}: malformed timeline; first_frame_rendered at "
            f"{first['elapsed_ms']} ms precedes play_requested at {play['elapsed_ms']} ms"
        )
    return {
        "status": "ok",
        "value": first["elapsed_ms"] - play["elapsed_ms"],
        "reason": None,
        "start_ms": play["elapsed_ms"],
        "first_render_ms": first["elapsed_ms"],
        "proxy_ms": proxy_ms,
        "exclusions": exclusions,
    }


def _evaluate_rebuffer(obs, manifest, label):
    exclusions = []
    completed = []
    started = False
    contexts = set()
    open_begin = None
    open_context_broken = False
    ignored_open = 0
    missing_rebuffer = None
    context_reason = None
    coverage_event = False

    for item in obs:
        event = item["event"]
        if item["quality"] == "missing":
            if event in ("rebuffer_begin", "rebuffer_end"):
                if missing_rebuffer is None:
                    missing_rebuffer = (
                        f"missing {event} observation at source_seq "
                        f"{item['source_seq']}: {item['missing_reason']}"
                    )
            continue

        if event == "play_requested":
            continue
        if event == "first_frame_rendered":
            started = True
            continue
        if event == "first_frame_readiness_proxy":
            continue
        if event == "user_pause":
            if started:
                contexts.add("user_pause")
                if open_begin is not None:
                    open_context_broken = True
                    context_reason = (
                        f"playback context changed (user_pause) during open rebuffer "
                        f"beginning at {open_begin} ms"
                    )
            continue
        if event == "user_resume":
            contexts.discard("user_pause")
            continue
        if event == "seek_start":
            if started:
                contexts.add("seek")
                if open_begin is not None:
                    open_context_broken = True
                    context_reason = (
                        f"playback context changed (seek) during open rebuffer "
                        f"beginning at {open_begin} ms"
                    )
            continue
        if event == "seek_end":
            contexts.discard("seek")
            continue
        if event == "ad_start":
            if started:
                contexts.add("ad")
                if open_begin is not None:
                    open_context_broken = True
                    context_reason = (
                        f"playback context changed (ad) during open rebuffer "
                        f"beginning at {open_begin} ms"
                    )
            continue
        if event == "ad_end":
            contexts.discard("ad")
            continue
        if event == "observation_complete":
            coverage_event = True
            continue
        if event == "rebuffer_begin":
            if not started:
                ignored_open += 1
                exclusions.append(
                    _exclusion(
                        label,
                        item,
                        "outside intended playback: initial startup before first frame",
                    )
                )
            elif contexts:
                ignored_open += 1
                context = ",".join(sorted(contexts))
                exclusions.append(
                    _exclusion(
                        label,
                        item,
                        f"outside intended playback: {context}",
                    )
                )
            elif open_begin is not None:
                raise ValidationError(
                    f"{label}: overlapping rebuffer_begin at source_seq "
                    f"{item['source_seq']}"
                )
            else:
                open_begin = item["elapsed_ms"]
                open_context_broken = False
            continue
        if event == "rebuffer_end":
            if open_begin is not None:
                begin_ms = open_begin
                open_begin = None
                if open_context_broken:
                    exclusions.append(
                        _exclusion(
                            label,
                            item,
                            f"discarded interruption begun at {begin_ms} ms: "
                            f"{context_reason}",
                        )
                    )
                    open_context_broken = False
                else:
                    completed.append(
                        {
                            "begin_ms": begin_ms,
                            "end_ms": item["elapsed_ms"],
                            "duration_ms": item["elapsed_ms"] - begin_ms,
                        }
                    )
            elif ignored_open > 0:
                ignored_open -= 1
                exclusions.append(
                    _exclusion(
                        label,
                        item,
                        "closes a rebuffer outside intended playback; not counted",
                    )
                )
            else:
                raise ValidationError(
                    f"{label}: malformed timeline; rebuffer_end without matching "
                    f"rebuffer_begin at source_seq {item['source_seq']}"
                )
            continue
        # Dropped-frame events are handled by their own metric.
        if event in SAMPLED_EVENTS:
            continue
        raise ValidationError(f"{label}: unhandled event {event!r}")

    reason = None
    if open_begin is not None:
        reason = f"missing rebuffer_end for interruption beginning at {open_begin} ms"
    elif context_reason is not None:
        reason = context_reason
    elif missing_rebuffer is not None:
        reason = missing_rebuffer
    elif manifest["completion"]["state"] != "complete":
        suffix = ""
        completion_reason = manifest["completion"].get("reason")
        if completion_reason:
            suffix = f": {completion_reason}"
        reason = (
            f"incomplete coverage: completion state is "
            f"{manifest['completion']['state']}{suffix}"
        )
    elif not coverage_event:
        reason = "incomplete coverage: observation_complete event missing"
    elif not started:
        reason = (
            "intended playback start unknown: no genuine first_frame_rendered callback"
        )

    if reason is not None:
        return {
            "status": "inconclusive",
            "value": None,
            "reason": reason,
            "interruptions": completed,
            "exclusions": exclusions,
        }
    total = sum(item["duration_ms"] for item in completed)
    return {
        "status": "ok",
        "value": total,
        "reason": None,
        "interruptions": completed,
        "exclusions": exclusions,
    }


def _evaluate_dropped(obs, label):
    events = [o for o in obs if o["event"] in SAMPLED_EVENTS]
    if not events:
        return None
    exclusions = []
    missing = next((o for o in events if o["quality"] == "missing"), None)
    if missing is not None:
        return {
            "present": True,
            "status": "inconclusive",
            "value": None,
            "mode": None,
            "reason": (
                f"missing dropped-frame observation at source_seq "
                f"{missing['source_seq']}: {missing['missing_reason']}; "
                "no interpolation across missing samples"
            ),
            "exclusions": exclusions,
        }
    increments = [o for o in events if o["event"] == "dropped_frame_increment"]
    counters = [o for o in events if o["event"] == "dropped_frame_counter"]
    if increments and counters:
        return {
            "present": True,
            "status": "inconclusive",
            "value": None,
            "mode": "mixed",
            "reason": "mixed dropped-frame representations (increment and cumulative counter)",
            "exclusions": exclusions,
        }
    if increments:
        total = sum(o["value"] for o in increments)
        return {
            "present": True,
            "status": "ok",
            "value": total,
            "mode": "increment_sum",
            "reason": None,
            "exclusions": exclusions,
        }
    if len(counters) < 2:
        return {
            "present": True,
            "status": "inconclusive",
            "value": None,
            "mode": "cumulative_difference",
            "reason": "at least two cumulative counter readings are required",
            "exclusions": exclusions,
        }
    previous = counters[0]
    for current in counters[1:]:
        if current["value"] < previous["value"]:
            return {
                "present": True,
                "status": "inconclusive",
                "value": None,
                "mode": "cumulative_difference",
                "reason": (
                    "dropped-frame counter reset detected between source_seq "
                    f"{previous['source_seq']} ({previous['value']}) and "
                    f"source_seq {current['source_seq']} ({current['value']})"
                ),
                "exclusions": exclusions,
            }
        previous = current
    value = counters[-1]["value"] - counters[0]["value"]
    return {
        "present": True,
        "status": "ok",
        "value": value,
        "mode": "cumulative_difference",
        "reason": None,
        "exclusions": exclusions,
    }


def evaluate_run(manifest, observations, label):
    return {
        "startup_ms": _evaluate_startup(observations, label),
        "rebuffer_ms": _evaluate_rebuffer(observations, manifest, label),
        "dropped_frames": _evaluate_dropped(observations, label),
    }
