#!/usr/bin/env python3
"""playback-lab command line: replay, new-pair, seal and template."""

import argparse
import json
import shutil
import sys
import uuid
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from metrics.compare import build_report  # noqa: E402
from metrics.observations import parse_observations  # noqa: E402
from reports.render import render_summary  # noqa: E402
from runner.errors import ValidationError  # noqa: E402
from runner.integrity import (  # noqa: E402
    SCHEMA_VERSION,
    canonical_json,
    check_schema_version,
    load_json_file,
    pretty_json,
    require,
    require_int,
    require_str,
    resolve_inside,
    sha256_bytes,
)


def _write_atomic(path, text):
    path = Path(path)
    tmp = path.with_name(path.name + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    tmp.replace(path)


def _read_raw_events(path):
    path = Path(path)
    if not path.is_file():
        raise ValidationError(f"event sequence file not found: {path}")
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise ValidationError(f"cannot read event sequence {path}: {exc}") from exc
    events = []
    for line_no, line in enumerate(text.splitlines(), 1):
        if not line.strip():
            raise ValidationError(f"{path}: line {line_no}: blank line not allowed")
        try:
            obj = json.loads(line)
        except json.JSONDecodeError as exc:
            raise ValidationError(f"{path}: line {line_no}: invalid JSON: {exc}") from exc
        if not isinstance(obj, dict):
            raise ValidationError(f"{path}: line {line_no}: expected a JSON object")
        if "run_id" in obj and obj["run_id"] != "auto":
            raise ValidationError(
                f"{path}: line {line_no}: omit run_id or use 'auto'; "
                "new-pair generates fresh run identities"
            )
        events.append(obj)
    if not events:
        raise ValidationError(f"{path}: no events found")
    return events


def _derive_completion(events):
    exact = [e for e in events if e.get("quality", "exact") != "missing"]
    has_complete = any(e.get("event") == "observation_complete" for e in exact)
    open_rebuffers = 0
    max_open = 0
    for item in exact:
        if item.get("event") == "rebuffer_begin":
            open_rebuffers += 1
            max_open = max(max_open, open_rebuffers)
        elif item.get("event") == "rebuffer_end" and open_rebuffers > 0:
            open_rebuffers -= 1
    if not has_complete:
        return {"state": "incomplete", "reason": "observation_complete event missing"}
    if open_rebuffers:
        return {"state": "incomplete", "reason": "rebuffer_end event missing"}
    if max_open > 1:
        return {"state": "incomplete", "reason": "overlapping rebuffer events"}
    return {"state": "complete"}


def _generate_run_id(case_id, role):
    slug = "".join(ch.lower() if ch.isalnum() else "-" for ch in case_id)
    slug = "-".join(part for part in slug.split("-") if part) or "pair"
    return f"{slug}-{role}-{uuid.uuid4().hex[:8]}"


def _new_pair(args):
    out_dir = Path(args.out_dir)
    if out_dir.exists() and any(out_dir.iterdir()):
        raise ValidationError(f"output directory already exists and is not empty: {out_dir}")

    base_raw = _read_raw_events(args.baseline_events)
    cand_raw = _read_raw_events(args.candidate_events)
    require_str(args.case, "--case")
    case_revision = args.case_revision
    require_str(case_revision, "--case-revision")
    condition = args.condition
    require_str(condition, "--condition")

    clock_ids = set()
    max_elapsed = None
    for raw in (base_raw, cand_raw):
        for item in raw:
            clock = item.get("source_clock_id")
            if not isinstance(clock, str) or not clock:
                raise ValidationError("every raw observation requires source_clock_id")
            clock_ids.add(clock)
            elapsed = item.get("elapsed_ms")
            if isinstance(elapsed, bool) or not isinstance(elapsed, int) or elapsed < 0:
                raise ValidationError("every raw observation requires integer elapsed_ms >= 0")
            max_elapsed = elapsed if max_elapsed is None else max(max_elapsed, elapsed)
    if len(clock_ids) != 1:
        raise ValidationError(
            "all events must use one source_clock_id; unrelated clocks cannot be compared"
        )
    clock_id = next(iter(clock_ids))

    try:
        settings = json.loads(args.settings_json)
    except json.JSONDecodeError as exc:
        raise ValidationError(f"--settings-json is not valid JSON: {exc}") from exc
    if not isinstance(settings, dict):
        raise ValidationError("--settings-json must decode to a JSON object")

    window_start = args.planned_window_start_ms
    require_int(window_start, "--planned-window-start-ms", 0)
    if args.planned_window_end_ms is None:
        window_end = max_elapsed
    else:
        window_end = args.planned_window_end_ms
    require_int(window_end, "--planned-window-end-ms", 0)
    if window_start >= window_end:
        raise ValidationError("planned window start must be less than end")

    if args.fixture_file:
        fixture_path = Path(args.fixture_file)
        if not fixture_path.is_file():
            raise ValidationError(f"fixture file not found: {fixture_path}")
        fixture_bytes = fixture_path.read_bytes()
        try:
            fixture_obj = json.loads(fixture_bytes.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValidationError(f"fixture file is not valid JSON: {exc}") from exc
        if not isinstance(fixture_obj, dict) or not isinstance(fixture_obj.get("id"), str):
            raise ValidationError("fixture file must be a JSON object with string id")
    else:
        fixture_obj = {
            "id": f"{args.case}-fixture-v{case_revision}",
            "kind": "synthetic-events",
            "case": args.case,
            "revision": case_revision,
        }
        fixture_bytes = pretty_json(fixture_obj).encode("utf-8")
    fixture_digest = sha256_bytes(fixture_bytes)

    baseline_build = {
        "id": args.baseline_build,
        "revision": args.baseline_build_revision,
    }
    candidate_build = {
        "id": args.candidate_build,
        "revision": args.candidate_build_revision,
    }
    require_str(baseline_build["id"], "--baseline-build")
    require_str(baseline_build["revision"], "--baseline-build-revision")
    require_str(candidate_build["id"], "--candidate-build")
    require_str(candidate_build["revision"], "--candidate-build-revision")
    require_str(args.environment_class, "--environment-class")

    declared = []
    if baseline_build["id"] != candidate_build["id"]:
        declared.append(
            {
                "field": "build.id",
                "baseline": baseline_build["id"],
                "candidate": candidate_build["id"],
                "reason": args.change_reason,
            }
        )
    if baseline_build["revision"] != candidate_build["revision"]:
        declared.append(
            {
                "field": "build.revision",
                "baseline": baseline_build["revision"],
                "candidate": candidate_build["revision"],
                "reason": args.change_reason,
            }
        )

    planned_window = {"start_ms": window_start, "end_ms": window_end}
    time_anchors = {"origin_event": "play_requested", "origin_elapsed_ms": 0}
    runs = []
    for role, raw, build in (
        ("baseline", base_raw, baseline_build),
        ("candidate", cand_raw, candidate_build),
    ):
        run_id = _generate_run_id(args.case, role)
        stamped = []
        for item in raw:
            copy = dict(item)
            copy["run_id"] = run_id
            stamped.append(copy)
            # Validate required evidence fields early with a readable message.
            if "event" not in copy:
                raise ValidationError("raw observation missing event")
            if "evidence_kind" not in copy:
                copy["evidence_kind"] = _default_kind(copy["event"])
            if "quality" not in copy:
                copy["quality"] = "exact"
            if "source" not in copy:
                copy["source"] = "user-supplied"
            if "source_seq" not in copy:
                raise ValidationError("raw observation missing source_seq")
        completion = _derive_completion(stamped)
        obs_text = "".join(canonical_json(item) + "\n" for item in stamped)
        obs_digest = sha256_bytes(obs_text.encode("utf-8"))
        manifest = {
            "schema_version": SCHEMA_VERSION,
            "run_id": run_id,
            "acquisition": {
                "kind": "synthetic",
                "origin": "synthetic",
                "parent_run_id": None,
            },
            "case": {"id": args.case, "revision": case_revision},
            "condition_id": condition,
            "build": build,
            "fixture": {"id": fixture_obj["id"], "digest": fixture_digest},
            "environment": {
                "class": args.environment_class,
                "clock_id": clock_id,
            },
            "settings": settings,
            "time_anchors": time_anchors,
            "planned_window": planned_window,
            "completion": completion,
            "evidence": {
                "observations": {
                    "path": "events.jsonl",
                    "digest": obs_digest,
                    "format": "jsonl",
                }
            },
        }
        parse_observations(obs_text, manifest, role)
        runs.append((role, manifest, obs_text, fixture_bytes))

    baseline_roles = [run for run in runs if run[0] == "baseline"]
    candidate_roles = [run for run in runs if run[0] == "candidate"]
    if baseline_roles[0][1]["run_id"] == candidate_roles[0][1]["run_id"]:
        raise ValidationError("generated duplicate run IDs; retry")

    out_dir.mkdir(parents=True, exist_ok=True)
    for role, manifest, obs_text, fixture_bytes in runs:
        run_dir = out_dir / role
        run_dir.mkdir(parents=True, exist_ok=True)
        _write_atomic(run_dir / "events.jsonl", obs_text)
        _write_atomic(run_dir / "fixture.json", fixture_bytes.decode("utf-8"))
        _write_atomic(run_dir / "run.json", pretty_json(manifest))
    pair = {
        "schema_version": SCHEMA_VERSION,
        "pair_id": args.pair_id or args.case,
        "baseline_manifest": "baseline/run.json",
        "candidate_manifest": "candidate/run.json",
        "declared_variables": declared,
    }
    require_str(pair["pair_id"], "--pair-id")
    _write_atomic(out_dir / "pair.json", pretty_json(pair))
    print(
        f"created pair {pair['pair_id']}: baseline={baseline_roles[0][1]['run_id']} "
        f"candidate={candidate_roles[0][1]['run_id']}"
    )
    return 0


def _default_kind(event):
    if event == "first_frame_readiness_proxy":
        return "proxy"
    if event in ("dropped_frame_increment", "dropped_frame_counter"):
        return "sampled"
    return "callback"


def _seal(args):
    pair_dir = Path(args.pair_dir).resolve()
    if not pair_dir.is_dir():
        raise ValidationError("pair directory not found")
    pair_path = pair_dir / "pair.json"
    pair = load_json_file(pair_path, "pair manifest")
    check_schema_version(pair.get("schema_version"), "pair manifest")
    baseline_path = resolve_inside(
        pair_dir, pair.get("baseline_manifest"), "pair manifest.baseline_manifest"
    )
    candidate_path = resolve_inside(
        pair_dir, pair.get("candidate_manifest"), "pair manifest.candidate_manifest"
    )
    refresh = args.refresh_run_id
    targets = []
    for role, path in (("baseline", baseline_path), ("candidate", candidate_path)):
        manifest = load_json_file(path, f"{role} manifest")
        check_schema_version(manifest.get("schema_version"), f"{role} manifest")
        run_dir = path.parent.resolve()
        fixture_path = run_dir / "fixture.json"
        if not fixture_path.is_file():
            raise ValidationError(f"{role} manifest: broken reference; fixture.json not found")
        fixture_bytes = fixture_path.read_bytes()
        try:
            fixture_obj = json.loads(fixture_bytes.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise ValidationError(f"{role} fixture.json is not valid JSON: {exc}") from exc
        if not isinstance(fixture_obj, dict) or not isinstance(fixture_obj.get("id"), str):
            raise ValidationError(f"{role} fixture.json must be an object with string id")
        obs_rel = manifest.get("evidence", {}).get("observations", {}).get("path")
        obs_path = resolve_inside(run_dir, obs_rel, f"{role} observations path")
        try:
            obs_text = obs_path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError) as exc:
            raise ValidationError(f"{role} observations cannot be read: {exc}") from exc
        lines = []
        for line_no, line in enumerate(obs_text.splitlines(), 1):
            if not line.strip():
                raise ValidationError(f"{role} observations line {line_no}: blank line")
            try:
                item = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ValidationError(
                    f"{role} observations line {line_no}: invalid JSON: {exc}"
                ) from exc
            if not isinstance(item, dict):
                raise ValidationError(f"{role} observations line {line_no}: expected object")
            lines.append(item)

        if refresh == "both" or refresh == role:
            case_id = manifest.get("case", {}).get("id", "pair")
            new_run_id = _generate_run_id(str(case_id), role)
            manifest["run_id"] = new_run_id
            for item in lines:
                item["run_id"] = new_run_id
        if args.refresh_completion:
            manifest["completion"] = _derive_completion(lines)
        obs_text = "".join(canonical_json(item) + "\n" for item in lines)
        obs_bytes = obs_text.encode("utf-8")
        manifest["fixture"] = {
            "id": fixture_obj["id"],
            "digest": sha256_bytes(fixture_bytes),
        }
        manifest.setdefault("evidence", {}).setdefault("observations", {})
        manifest["evidence"]["observations"]["path"] = obs_rel
        manifest["evidence"]["observations"]["format"] = "jsonl"
        manifest["evidence"]["observations"]["digest"] = sha256_bytes(obs_bytes)
        targets.append((role, run_dir, manifest, obs_text))

    for role, run_dir, manifest, obs_text in targets:
        _write_atomic(run_dir / "events.jsonl", obs_text)
        _write_atomic(run_dir / "run.json", pretty_json(manifest))
        print(f"sealed {role}: run_id={manifest['run_id']}")
    return 0


def _template(args):
    out_dir = Path(args.out_dir)
    if out_dir.exists() and any(out_dir.iterdir()):
        raise ValidationError(f"output directory already exists and is not empty: {out_dir}")
    source = REPO_ROOT / "examples" / "template"
    if not source.is_dir():
        raise ValidationError("examples/template is missing from this checkout")
    shutil.copytree(source, out_dir, dirs_exist_ok=True)
    print(f"copied blank template to {out_dir}")
    return 0


def _replay(args):
    report = build_report(args.pair_dir)
    json_text = pretty_json(report)
    summary_text = render_summary(report)
    if args.out:
        out_dir = Path(args.out)
        out_dir.mkdir(parents=True, exist_ok=True)
        _write_atomic(out_dir / "comparison.json", json_text)
        _write_atomic(out_dir / "summary.txt", summary_text)
    if args.json:
        sys.stdout.write(json_text)
    else:
        sys.stdout.write(summary_text)
    return 0


def build_parser():
    parser = argparse.ArgumentParser(prog="lab", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)

    replay = sub.add_parser("replay", help="validate and compare a pair directory")
    replay.add_argument("pair_dir")
    replay.add_argument("--out", help="write comparison.json and summary.txt here")
    replay.add_argument(
        "--json", action="store_true", help="print the machine report to stdout"
    )
    replay.set_defaults(func=_replay)

    new_pair = sub.add_parser(
        "new-pair", help="build a sealed pair from two raw observation sequences"
    )
    new_pair.add_argument("out_dir")
    new_pair.add_argument("--case", required=True)
    new_pair.add_argument("--case-revision", default="1")
    new_pair.add_argument("--condition", default="synthetic-condition")
    new_pair.add_argument("--pair-id")
    new_pair.add_argument("--baseline-events", required=True)
    new_pair.add_argument("--candidate-events", required=True)
    new_pair.add_argument("--fixture-file")
    new_pair.add_argument("--planned-window-start-ms", type=int, default=0)
    new_pair.add_argument("--planned-window-end-ms", type=int)
    new_pair.add_argument("--baseline-build", default="synthetic-build")
    new_pair.add_argument("--candidate-build", default="synthetic-build")
    new_pair.add_argument("--baseline-build-revision", default="synthetic-r1")
    new_pair.add_argument("--candidate-build-revision", default="synthetic-r1")
    new_pair.add_argument("--change-reason", default="declared build change")
    new_pair.add_argument("--environment-class", default="synthetic")
    new_pair.add_argument("--settings-json", default="{}")
    new_pair.set_defaults(func=_new_pair)

    seal = sub.add_parser(
        "seal", help="recompute digests and optionally refresh run identities"
    )
    seal.add_argument("pair_dir")
    seal.add_argument(
        "--refresh-run-id",
        choices=("none", "baseline", "candidate", "both"),
        default="none",
    )
    seal.add_argument("--refresh-completion", action="store_true")
    seal.set_defaults(func=_seal)

    template = sub.add_parser("template", help="copy the blank pair template")
    template.add_argument("out_dir")
    template.set_defaults(func=_template)
    return parser


def main(argv=None):
    parser = build_parser()
    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except ValidationError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
