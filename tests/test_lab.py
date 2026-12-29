"""Offline acceptance tests for playback-lab. Standard library only."""

import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent
LAB = REPO / "lab"
EXAMPLE = REPO / "examples" / "paired-stall"


def run_lab(args, cwd=None, env=None):
    return subprocess.run(
        [str(LAB), *args],
        cwd=str(cwd or REPO),
        env=env,
        capture_output=True,
        text=True,
    )


def event(seq, elapsed, name, kind="callback", clock="test-clock-ms", **extra):
    item = {
        "source": "test-source",
        "source_seq": seq,
        "source_clock_id": clock,
        "elapsed_ms": elapsed,
        "event": name,
        "evidence_kind": kind,
        "quality": "exact",
    }
    item.update(extra)
    return item


def base_events(startup=800, rebuffer=(4000, 4800), end=10000, clock="test-clock-ms"):
    events = [
        event(1, 0, "play_requested", clock=clock),
        event(2, startup, "first_frame_rendered", clock=clock),
    ]
    seq = 3
    if rebuffer is not None:
        events.append(event(seq, rebuffer[0], "rebuffer_begin", clock=clock))
        seq += 1
        events.append(event(seq, rebuffer[1], "rebuffer_end", clock=clock))
        seq += 1
    events.append(event(seq, end, "observation_complete", clock=clock))
    return events


def write_events(path, events):
    path.write_text(
        "".join(json.dumps(item, sort_keys=True) + "\n" for item in events),
        encoding="utf-8",
    )


def make_pair(tmp, name, baseline_events, candidate_events, **options):
    root = Path(tmp)
    base_raw = root / f"{name}-baseline-raw.jsonl"
    cand_raw = root / f"{name}-candidate-raw.jsonl"
    write_events(base_raw, baseline_events)
    write_events(cand_raw, candidate_events)
    args = [
        "new-pair",
        str(root / name),
        "--case",
        options.get("case", "test-case"),
        "--case-revision",
        options.get("case_revision", "1"),
        "--condition",
        options.get("condition", "test-condition"),
        "--baseline-events",
        str(base_raw),
        "--candidate-events",
        str(cand_raw),
        "--planned-window-end-ms",
        str(options.get("window_end", 10000)),
        "--baseline-build",
        options.get("baseline_build", "build-a"),
        "--candidate-build",
        options.get("candidate_build", "build-a"),
        "--baseline-build-revision",
        options.get("baseline_rev", "rev-1"),
        "--candidate-build-revision",
        options.get("candidate_rev", "rev-1"),
        "--settings-json",
        options.get("settings", "{}"),
    ]
    if options.get("pair_id"):
        args += ["--pair-id", options["pair_id"]]
    if options.get("change_reason"):
        args += ["--change-reason", options["change_reason"]]
    result = run_lab(args)
    if result.returncode != 0:
        raise AssertionError(f"new-pair failed: {result.stderr}")
    return root / name


class PlaybackLabTests(unittest.TestCase):
    def test_example_worked_numbers_and_report_shape(self):
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "out"
            result = run_lab(["replay", str(EXAMPLE), "--out", str(out), "--json"])
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stderr, "")
            report = json.loads(result.stdout)
            self.assertEqual(json.loads((out / "comparison.json").read_text()), report)
            self.assertRegex(report["report_id"], r"^replay-[0-9a-f]{16}$")
            self.assertEqual(report["replay"]["kind"], "replay")
            self.assertFalse(report["replay"]["counts_as_new_trial"])
            self.assertEqual(report["replay"]["input_acquisition_kind"], "synthetic")
            startup = report["metrics"]["startup_ms"]
            self.assertEqual(startup["baseline"]["value"], 800)
            self.assertEqual(startup["candidate"]["value"], 1000)
            self.assertEqual(startup["delta"], 200)
            self.assertEqual(startup["status"], "ok")
            rebuffer = report["metrics"]["rebuffer_ms"]
            self.assertEqual(rebuffer["baseline"]["value"], 400)
            self.assertEqual(rebuffer["candidate"]["value"], 1200)
            self.assertEqual(rebuffer["delta"], 800)
            self.assertEqual(rebuffer["status"], "ok")
            self.assertEqual(report["decision"]["outcome"], "difference")
            self.assertEqual(
                report["decision"]["metrics_differing"], ["startup_ms", "rebuffer_ms"]
            )
            self.assertEqual(
                report["pair"]["declared_changes"][0]["field"], "build.id"
            )
            self.assertTrue(
                any("Synthetic inputs" in item for item in report["limitations"])
            )
            summary = (out / "summary.txt").read_text()
            self.assertIn("+200 ms", summary)
            self.assertIn("+800 ms", summary)
            self.assertIn("decision: difference", summary)
            self.assertNotIn(str(REPO), result.stdout)
            self.assertNotIn(tmp, result.stdout)
            self.assertNotIn("generated_at", result.stdout)

    def test_deterministic_reports_in_two_clean_outputs(self):
        with tempfile.TemporaryDirectory() as tmp:
            out1 = Path(tmp) / "out1"
            out2 = Path(tmp) / "out2"
            r1 = run_lab(["replay", str(EXAMPLE), "--out", str(out1)])
            r2 = run_lab(["replay", str(EXAMPLE), "--out", str(out2)])
            self.assertEqual(r1.returncode, 0, r1.stderr)
            self.assertEqual(r2.returncode, 0, r2.stderr)
            self.assertEqual(r1.stdout, r2.stdout)
            self.assertEqual(
                (out1 / "comparison.json").read_bytes(),
                (out2 / "comparison.json").read_bytes(),
            )
            self.assertEqual(
                (out1 / "summary.txt").read_bytes(), (out2 / "summary.txt").read_bytes()
            )
            rjson = run_lab(["replay", str(EXAMPLE), "--json"])
            self.assertEqual(rjson.returncode, 0, rjson.stderr)
            self.assertEqual(
                rjson.stdout.encode("utf-8"),
                (out1 / "comparison.json").read_bytes(),
            )

    def test_clean_offline_checkout_and_outside_input(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            clean = root / "clean-repo"
            shutil.copytree(
                REPO,
                clean,
                ignore=shutil.ignore_patterns(".git", "__pycache__", "out", "*.pyc"),
            )
            blocker = root / "blocker"
            blocker.mkdir()
            (blocker / "sitecustomize.py").write_text(
                "import sys\n"
                "def _block(event, args):\n"
                "    if event.startswith('socket.') or event.startswith('http.client') "
                "or event == 'urllib.Request':\n"
                "        raise RuntimeError('network blocked: ' + event)\n"
                "sys.addaudithook(_block)\n",
                encoding="utf-8",
            )
            home = root / "home"
            home.mkdir()
            env = {
                "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
                "PYTHONPATH": str(blocker),
                "HOME": str(home),
            }
            clean_lab = clean / "lab"
            out = root / "clean-out"
            result = subprocess.run(
                [str(clean_lab), "replay", "examples/paired-stall", "--out", str(out), "--json"],
                cwd=str(clean),
                env=env,
                capture_output=True,
                text=True,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            report = json.loads(result.stdout)
            self.assertEqual(report["metrics"]["startup_ms"]["delta"], 200)
            self.assertEqual(report["metrics"]["rebuffer_ms"]["delta"], 800)
            self.assertEqual(list(clean.rglob("__pycache__")), [])

            base_raw = root / "ind-baseline.jsonl"
            cand_raw = root / "ind-candidate.jsonl"
            write_events(
                base_raw,
                [
                    event(1, 0, "play_requested", clock="independent-clock-ms"),
                    event(2, 300, "first_frame_rendered", clock="independent-clock-ms"),
                    event(3, 2000, "rebuffer_begin", clock="independent-clock-ms"),
                    event(4, 2500, "rebuffer_end", clock="independent-clock-ms"),
                    event(5, 9000, "observation_complete", clock="independent-clock-ms"),
                ],
            )
            write_events(
                cand_raw,
                [
                    event(1, 0, "play_requested", clock="independent-clock-ms"),
                    event(2, 550, "first_frame_rendered", clock="independent-clock-ms"),
                    event(3, 2000, "rebuffer_begin", clock="independent-clock-ms"),
                    event(4, 2900, "rebuffer_end", clock="independent-clock-ms"),
                    event(5, 9000, "observation_complete", clock="independent-clock-ms"),
                ],
            )
            outside = root / "outside-pair"
            created = subprocess.run(
                [
                    str(clean_lab),
                    "new-pair",
                    str(outside),
                    "--case",
                    "independent-case",
                    "--condition",
                    "independent-condition",
                    "--baseline-events",
                    str(base_raw),
                    "--candidate-events",
                    str(cand_raw),
                    "--planned-window-end-ms",
                    "9000",
                    "--baseline-build",
                    "independent-a",
                    "--candidate-build",
                    "independent-b",
                    "--change-reason",
                    "independent hand-calculated test",
                    "--settings-json",
                    '{"workload":"independent-hand-check"}',
                ],
                cwd=str(root),
                env=env,
                capture_output=True,
                text=True,
            )
            self.assertEqual(created.returncode, 0, created.stderr)
            replayed = subprocess.run(
                [str(clean_lab), "replay", str(outside), "--json"],
                cwd=str(root),
                env=env,
                capture_output=True,
                text=True,
            )
            self.assertEqual(replayed.returncode, 0, replayed.stderr)
            outside_report = json.loads(replayed.stdout)
            self.assertEqual(outside_report["metrics"]["startup_ms"]["delta"], 250)
            self.assertEqual(outside_report["metrics"]["rebuffer_ms"]["delta"], 400)
            self.assertEqual(outside_report["decision"]["outcome"], "difference")
            self.assertNotIn(str(outside), replayed.stdout)

    def test_mutation_4800_gives_plus_400_and_new_identity(self):
        with tempfile.TemporaryDirectory() as tmp:
            pair = Path(tmp) / "mutated"
            shutil.copytree(EXAMPLE, pair)
            old_manifest = json.loads((pair / "candidate" / "run.json").read_text())
            old_run_id = old_manifest["run_id"]
            old_digest = old_manifest["evidence"]["observations"]["digest"]
            events_path = pair / "candidate" / "events.jsonl"
            events = [
                json.loads(line)
                for line in events_path.read_text().splitlines()
                if line.strip()
            ]
            for item in events:
                if item["event"] == "rebuffer_end":
                    self.assertEqual(item["elapsed_ms"], 5200)
                    item["elapsed_ms"] = 4800
            write_events(events_path, events)
            sealed = run_lab(
                ["seal", str(pair), "--refresh-run-id", "candidate", "--refresh-completion"]
            )
            self.assertEqual(sealed.returncode, 0, sealed.stderr)
            new_manifest = json.loads((pair / "candidate" / "run.json").read_text())
            self.assertNotEqual(new_manifest["run_id"], old_run_id)
            self.assertNotEqual(
                new_manifest["evidence"]["observations"]["digest"], old_digest
            )
            sealed_events = [
                json.loads(line)
                for line in events_path.read_text().splitlines()
                if line.strip()
            ]
            self.assertTrue(
                all(item["run_id"] == new_manifest["run_id"] for item in sealed_events)
            )
            result = run_lab(["replay", str(pair), "--json"])
            self.assertEqual(result.returncode, 0, result.stderr)
            report = json.loads(result.stdout)
            self.assertEqual(report["metrics"]["startup_ms"]["delta"], 200)
            self.assertEqual(report["metrics"]["rebuffer_ms"]["baseline"]["value"], 400)
            self.assertEqual(report["metrics"]["rebuffer_ms"]["candidate"]["value"], 800)
            self.assertEqual(report["metrics"]["rebuffer_ms"]["delta"], 400)
            self.assertEqual(report["decision"]["outcome"], "difference")

    def test_zero_control_matched_copies(self):
        with tempfile.TemporaryDirectory() as tmp:
            events = base_events(startup=800, rebuffer=(4000, 4600))
            pair = make_pair(tmp, "zero", events, events)
            result = run_lab(["replay", str(pair), "--json"])
            self.assertEqual(result.returncode, 0, result.stderr)
            report = json.loads(result.stdout)
            self.assertEqual(report["metrics"]["startup_ms"]["delta"], 0)
            self.assertEqual(report["metrics"]["rebuffer_ms"]["delta"], 0)
            self.assertEqual(report["decision"]["outcome"], "no_difference")
            self.assertNotEqual(
                report["pair"]["baseline_run_id"], report["pair"]["candidate_run_id"]
            )
            second = run_lab(["replay", str(pair), "--json"])
            self.assertEqual(result.stdout, second.stdout)

    def test_incomplete_missing_end_retains_startup(self):
        with tempfile.TemporaryDirectory() as tmp:
            baseline = base_events(startup=800, rebuffer=(4000, 4400))
            candidate = [
                event(1, 0, "play_requested"),
                event(2, 1000, "first_frame_rendered"),
                event(3, 4000, "rebuffer_begin"),
                event(4, 10000, "observation_complete"),
            ]
            pair = make_pair(tmp, "incomplete", baseline, candidate)
            manifest = json.loads((pair / "candidate" / "run.json").read_text())
            self.assertEqual(manifest["completion"]["state"], "incomplete")
            out = Path(tmp) / "out"
            result = run_lab(["replay", str(pair), "--out", str(out), "--json"])
            self.assertEqual(result.returncode, 0, result.stderr)
            report = json.loads(result.stdout)
            self.assertEqual(report["metrics"]["startup_ms"]["status"], "ok")
            self.assertEqual(report["metrics"]["startup_ms"]["delta"], 200)
            rebuffer = report["metrics"]["rebuffer_ms"]
            self.assertEqual(rebuffer["status"], "inconclusive")
            self.assertIsNone(rebuffer["delta"])
            self.assertIn("missing rebuffer_end", rebuffer["reason"])
            self.assertEqual(report["decision"]["outcome"], "inconclusive")
            self.assertEqual(report["decision"]["metrics_inconclusive"], ["rebuffer_ms"])
            self.assertTrue((out / "comparison.json").is_file())

    def test_retained_incomplete_example(self):
        result = run_lab(["replay", str(REPO / "examples" / "paired-stall-incomplete"), "--json"])
        self.assertEqual(result.returncode, 0, result.stderr)
        report = json.loads(result.stdout)
        self.assertEqual(report["metrics"]["startup_ms"]["delta"], 200)
        self.assertEqual(report["metrics"]["rebuffer_ms"]["status"], "inconclusive")
        self.assertIn("missing rebuffer_end", report["metrics"]["rebuffer_ms"]["reason"])
        self.assertEqual(report["decision"]["outcome"], "inconclusive")

    def test_proxy_only_has_unknown_first_render(self):
        with tempfile.TemporaryDirectory() as tmp:
            baseline = base_events(startup=800, rebuffer=(4000, 4400))
            candidate = [
                event(1, 0, "play_requested"),
                event(2, 900, "first_frame_readiness_proxy", kind="proxy"),
                event(3, 10000, "observation_complete"),
            ]
            pair = make_pair(tmp, "proxy", baseline, candidate)
            result = run_lab(["replay", str(pair), "--json"])
            self.assertEqual(result.returncode, 0, result.stderr)
            report = json.loads(result.stdout)
            startup = report["metrics"]["startup_ms"]
            self.assertEqual(startup["status"], "inconclusive")
            self.assertIsNone(startup["delta"])
            self.assertEqual(startup["candidate"]["status"], "unknown")
            self.assertIsNone(startup["candidate"]["value"])
            self.assertIn("readiness proxy", startup["candidate"]["reason"])
            self.assertIn("first render unknown", startup["candidate"]["reason"])
            self.assertTrue(
                any(
                    item["event"] == "first_frame_readiness_proxy"
                    for item in startup["candidate"]["exclusions"]
                )
            )
            self.assertEqual(report["decision"]["outcome"], "inconclusive")

    def test_seek_pause_ad_and_startup_buffering_excluded(self):
        with tempfile.TemporaryDirectory() as tmp:
            baseline = base_events(startup=800, rebuffer=None)
            candidate = [
                event(1, 0, "play_requested"),
                event(2, 300, "rebuffer_begin"),
                event(3, 500, "rebuffer_end"),
                event(4, 800, "first_frame_rendered"),
                event(5, 2000, "user_pause"),
                event(6, 2100, "rebuffer_begin"),
                event(7, 2500, "rebuffer_end"),
                event(8, 3000, "user_resume"),
                event(9, 4000, "seek_start"),
                event(10, 4100, "rebuffer_begin"),
                event(11, 4500, "rebuffer_end"),
                event(12, 5000, "seek_end"),
                event(13, 6000, "ad_start"),
                event(14, 6100, "rebuffer_begin"),
                event(15, 6500, "rebuffer_end"),
                event(16, 7000, "ad_end"),
                event(17, 8000, "rebuffer_begin"),
                event(18, 8250, "rebuffer_end"),
                event(19, 10000, "observation_complete"),
            ]
            pair = make_pair(tmp, "contexts", baseline, candidate)
            result = run_lab(["replay", str(pair), "--json"])
            self.assertEqual(result.returncode, 0, result.stderr)
            report = json.loads(result.stdout)
            rebuffer = report["metrics"]["rebuffer_ms"]
            self.assertEqual(rebuffer["status"], "ok")
            self.assertEqual(rebuffer["baseline"]["value"], 0)
            self.assertEqual(rebuffer["candidate"]["value"], 250)
            self.assertEqual(rebuffer["delta"], 250)
            self.assertEqual(rebuffer["candidate"]["interruptions"] and len(rebuffer["candidate"]["interruptions"]), 1)
            exclusions = rebuffer["candidate"]["exclusions"]
            self.assertEqual(len(exclusions), 8)
            reasons = " ".join(item["reason"] for item in exclusions)
            self.assertIn("initial startup", reasons)
            self.assertIn("user_pause", reasons)
            self.assertIn("seek", reasons)
            self.assertIn("ad", reasons)

    def test_corrupt_digest_fails_without_report(self):
        with tempfile.TemporaryDirectory() as tmp:
            pair = Path(tmp) / "corrupt"
            shutil.copytree(EXAMPLE, pair)
            events_path = pair / "candidate" / "events.jsonl"
            events_path.write_text(
                events_path.read_text().replace('"elapsed_ms":5200', '"elapsed_ms":4800')
            )
            out = Path(tmp) / "out"
            out.mkdir()
            result = run_lab(["replay", str(pair), "--out", str(out)])
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("digest mismatch", result.stderr)
            self.assertEqual(result.stdout, "")
            self.assertEqual(list(out.iterdir()), [])

            fixture_path = pair / "candidate" / "fixture.json"
            fixture = json.loads(fixture_path.read_text())
            fixture["extra"] = "changed"
            fixture_path.write_text(json.dumps(fixture))
            result2 = run_lab(["replay", str(pair)])
            self.assertNotEqual(result2.returncode, 0)
            self.assertIn("digest mismatch", result2.stderr)

    def test_mismatched_fixture_and_undeclared_changes_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            pair = Path(tmp) / "fixture-mismatch"
            shutil.copytree(EXAMPLE, pair)
            fixture_path = pair / "candidate" / "fixture.json"
            fixture = json.loads(fixture_path.read_text())
            fixture["id"] = "other-fixture"
            fixture_path.write_text(json.dumps(fixture, sort_keys=True) + "\n")
            self.assertEqual(
                run_lab(["seal", str(pair), "--refresh-run-id", "candidate"]).returncode,
                0,
            )
            result = run_lab(["replay", str(pair)])
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("fixture mismatch prevents comparison", result.stderr)

            settings_pair = Path(tmp) / "settings-mismatch"
            shutil.copytree(EXAMPLE, settings_pair)
            manifest_path = settings_pair / "candidate" / "run.json"
            manifest = json.loads(manifest_path.read_text())
            manifest["settings"]["subtitle_tracks"] = 45
            manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
            result2 = run_lab(["replay", str(settings_pair)])
            self.assertNotEqual(result2.returncode, 0)
            self.assertIn("undeclared settings.subtitle_tracks difference", result2.stderr)

            clock_pair = Path(tmp) / "clock-mismatch"
            shutil.copytree(EXAMPLE, clock_pair)
            manifest_path = clock_pair / "candidate" / "run.json"
            manifest = json.loads(manifest_path.read_text())
            manifest["environment"]["clock_id"] = "other-clock-ms"
            manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
            events_path = clock_pair / "candidate" / "events.jsonl"
            events = [
                json.loads(line)
                for line in events_path.read_text().splitlines()
                if line.strip()
            ]
            for item in events:
                item["source_clock_id"] = "other-clock-ms"
            write_events(events_path, events)
            self.assertEqual(
                run_lab(["seal", str(clock_pair), "--refresh-run-id", "candidate"]).returncode,
                0,
            )
            result3 = run_lab(["replay", str(clock_pair)])
            self.assertNotEqual(result3.returncode, 0)
            self.assertIn("environment/clock mismatch prevents comparison", result3.stderr)

    def test_duplicate_identity_and_unsupported_schema_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            pair = Path(tmp) / "duplicate"
            shutil.copytree(EXAMPLE, pair)
            baseline = json.loads((pair / "baseline" / "run.json").read_text())
            manifest_path = pair / "candidate" / "run.json"
            candidate = json.loads(manifest_path.read_text())
            candidate["run_id"] = baseline["run_id"]
            manifest_path.write_text(json.dumps(candidate, indent=2, sort_keys=True) + "\n")
            events_path = pair / "candidate" / "events.jsonl"
            events = [
                json.loads(line)
                for line in events_path.read_text().splitlines()
                if line.strip()
            ]
            for item in events:
                item["run_id"] = baseline["run_id"]
            write_events(events_path, events)
            self.assertEqual(
                run_lab(["seal", str(pair), "--refresh-run-id", "none"]).returncode,
                0,
            )
            result = run_lab(["replay", str(pair)])
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("conflicting duplicate run identity", result.stderr)

            schema_pair = Path(tmp) / "schema"
            shutil.copytree(EXAMPLE, schema_pair)
            manifest_path = schema_pair / "candidate" / "run.json"
            manifest = json.loads(manifest_path.read_text())
            manifest["schema_version"] = "2.0"
            manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n")
            result2 = run_lab(["replay", str(schema_pair)])
            self.assertNotEqual(result2.returncode, 0)
            self.assertIn("unsupported schema_version '2.0'", result2.stderr)

    def test_dropped_frames_modes_reset_and_mixed(self):
        with tempfile.TemporaryDirectory() as tmp:
            def counter_events(values, startup=800):
                items = [
                    event(1, 0, "play_requested"),
                    event(2, startup, "first_frame_rendered"),
                ]
                seq = 3
                elapsed = 1000
                for value in values:
                    items.append(
                        event(
                            seq,
                            elapsed,
                            "dropped_frame_counter",
                            kind="sampled",
                            value=value,
                            unit="frames",
                        )
                    )
                    seq += 1
                    elapsed += 1000
                items.append(event(seq, 10000, "observation_complete"))
                return items

            baseline = counter_events([0, 5, 12])
            candidate = counter_events([0, 5, 15])
            pair = make_pair(tmp, "frames", baseline, candidate)
            result = run_lab(["replay", str(pair), "--json"])
            self.assertEqual(result.returncode, 0, result.stderr)
            report = json.loads(result.stdout)
            metric = report["metrics"]["dropped_frames"]
            self.assertEqual(metric["status"], "ok")
            self.assertEqual(metric["baseline"]["value"], 12)
            self.assertEqual(metric["candidate"]["value"], 15)
            self.assertEqual(metric["delta"], 3)
            self.assertEqual(metric["baseline"]["mode"], "cumulative_difference")
            self.assertEqual(report["decision"]["outcome"], "difference")

            reset_pair = make_pair(
                tmp, "frames-reset", counter_events([0, 5, 12]), counter_events([0, 5, 3, 12])
            )
            reset_result = run_lab(["replay", str(reset_pair), "--json"])
            self.assertEqual(reset_result.returncode, 0, reset_result.stderr)
            reset_report = json.loads(reset_result.stdout)
            reset_metric = reset_report["metrics"]["dropped_frames"]
            self.assertEqual(reset_metric["status"], "inconclusive")
            self.assertIn("counter reset detected", reset_metric["reason"])
            self.assertEqual(reset_report["decision"]["outcome"], "inconclusive")

            mixed_candidate = counter_events([0, 5, 15])
            mixed_candidate.insert(
                2,
                event(
                    3,
                    900,
                    "dropped_frame_increment",
                    kind="sampled",
                    value=1,
                    unit="frames",
                ),
            )
            for index, item in enumerate(mixed_candidate, 1):
                item["source_seq"] = index
            mixed_pair = make_pair(tmp, "frames-mixed", baseline, mixed_candidate)
            mixed_result = run_lab(["replay", str(mixed_pair), "--json"])
            self.assertEqual(mixed_result.returncode, 0, mixed_result.stderr)
            mixed_metric = json.loads(mixed_result.stdout)["metrics"]["dropped_frames"]
            self.assertEqual(mixed_metric["status"], "inconclusive")
            self.assertIn("mixed dropped-frame representations", mixed_metric["reason"])

            def increment_events(values):
                items = [
                    event(1, 0, "play_requested"),
                    event(2, 800, "first_frame_rendered"),
                ]
                seq = 3
                elapsed = 1000
                for value in values:
                    items.append(
                        event(
                            seq,
                            elapsed,
                            "dropped_frame_increment",
                            kind="sampled",
                            value=value,
                            unit="frames",
                        )
                    )
                    seq += 1
                    elapsed += 1000
                items.append(event(seq, 10000, "observation_complete"))
                return items

            inc_pair = make_pair(
                tmp, "frames-inc", increment_events([2, 3]), increment_events([1, 4, 2])
            )
            inc_result = run_lab(["replay", str(inc_pair), "--json"])
            self.assertEqual(inc_result.returncode, 0, inc_result.stderr)
            inc_metric = json.loads(inc_result.stdout)["metrics"]["dropped_frames"]
            self.assertEqual(inc_metric["status"], "ok")
            self.assertEqual(inc_metric["baseline"]["value"], 5)
            self.assertEqual(inc_metric["candidate"]["value"], 7)
            self.assertEqual(inc_metric["delta"], 2)
            self.assertEqual(inc_metric["candidate"]["mode"], "increment_sum")

    def test_template_and_seal_workflow(self):
        with tempfile.TemporaryDirectory() as tmp:
            tpl = Path(tmp) / "tpl"
            result = run_lab(["template", str(tpl)])
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertTrue((tpl / "pair.json").is_file())
            self.assertTrue((tpl / "baseline" / "run.json").is_file())
            self.assertTrue((tpl / "candidate" / "run.json").is_file())

            def raw(seq, elapsed, name):
                return event(seq, elapsed, name)

            write_events(
                tpl / "baseline" / "events.jsonl",
                [
                    raw(1, 0, "play_requested"),
                    raw(2, 800, "first_frame_rendered"),
                    raw(3, 10000, "observation_complete"),
                ],
            )
            write_events(
                tpl / "candidate" / "events.jsonl",
                [
                    raw(1, 0, "play_requested"),
                    raw(2, 1000, "first_frame_rendered"),
                    raw(3, 10000, "observation_complete"),
                ],
            )
            pair = json.loads((tpl / "pair.json").read_text())
            pair["declared_variables"] = [
                {
                    "field": "build.id",
                    "baseline": "your-build-a",
                    "candidate": "your-build-b",
                    "reason": "template build change",
                }
            ]
            (tpl / "pair.json").write_text(json.dumps(pair, indent=2, sort_keys=True) + "\n")
            for role in ("baseline", "candidate"):
                manifest_path = tpl / role / "run.json"
                manifest = json.loads(manifest_path.read_text())
                manifest["environment"]["clock_id"] = "test-clock-ms"
                manifest_path.write_text(
                    json.dumps(manifest, indent=2, sort_keys=True) + "\n"
                )
            sealed = run_lab(
                ["seal", str(tpl), "--refresh-run-id", "both", "--refresh-completion"]
            )
            self.assertEqual(sealed.returncode, 0, sealed.stderr)
            replay = run_lab(["replay", str(tpl), "--json"])
            self.assertEqual(replay.returncode, 0, replay.stderr)
            report = json.loads(replay.stdout)
            self.assertEqual(report["metrics"]["startup_ms"]["delta"], 200)
            self.assertEqual(report["metrics"]["rebuffer_ms"]["delta"], 0)
            self.assertEqual(report["decision"]["outcome"], "difference")
            self.assertNotEqual(
                report["pair"]["baseline_run_id"], report["pair"]["candidate_run_id"]
            )
            self.assertNotIn("REPLACE", report["pair"]["baseline_run_id"])

    def test_unrelated_clocks_rejected_by_new_pair(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            base_raw = root / "base.jsonl"
            cand_raw = root / "cand.jsonl"
            write_events(base_raw, base_events(clock="clock-a"))
            write_events(cand_raw, base_events(clock="clock-b"))
            result = run_lab(
                [
                    "new-pair",
                    str(root / "pair"),
                    "--case",
                    "clock-case",
                    "--baseline-events",
                    str(base_raw),
                    "--candidate-events",
                    str(cand_raw),
                    "--planned-window-end-ms",
                    "10000",
                ]
            )
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("unrelated clocks cannot be compared", result.stderr)
            self.assertFalse((root / "pair").exists())


if __name__ == "__main__":
    unittest.main()
