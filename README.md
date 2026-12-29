# playback-lab

Local-only owned repository for reproducible offline playback comparisons. Its
first command compares two trace runs offline, reports which evidence supports
each difference, and abstains with an explicit reason when evidence is
insufficient or inputs are not comparable.

Everything in the bundled example is **synthetic**. These checks establish
calculator behavior and validation rules only; they are not player or device
performance results and imply no release threshold.

## Offline setup and entry point

Requirements: Python 3.10 or newer and a POSIX shell (`./lab`). No network,
package install, Android tooling, credentials, database or sibling checkout is
needed. Standard library only; runtime bytecode writing is disabled.

From the repository root:

```sh
./lab replay examples/paired-stall
```

Expected synthetic result:

- `startup_ms`: baseline 800 ms, candidate 1000 ms, delta **+200 ms**
- `rebuffer_ms`: baseline 400 ms, candidate 1200 ms, delta **+800 ms**
- decision: `difference` (deltas are candidate minus baseline; positive means
  more elapsed time)

A retained incomplete synthetic example exercises abstention:

```sh
./lab replay examples/paired-stall-incomplete
```

It exits `0`, retains the **+200 ms** startup delta, and reports `rebuffer_ms`
as `inconclusive` because the candidate `rebuffer_end` event is missing and the
run is marked incomplete. That is valid insufficient evidence, not corrupt
input.

Machine report and concise summary can be saved to a fresh output directory:

```sh
./lab replay examples/paired-stall --out out/paired-stall --json
```

`--out DIR` writes `comparison.json` and `summary.txt` atomically. The canonical
report excludes wall-clock timestamps, absolute paths and random output IDs, so
repeat runs over the same inputs are byte-for-byte identical. `report_id` is a
deterministic digest of the canonical report body. A replay report is derived
evidence and never counts as a new trial.

Exit status: `0` for a valid replay even when the conclusion is `inconclusive`;
`2` for malformed, corrupt or non-comparable inputs with a diagnostic on
standard error and no fresh report written.

## Using your own trace pair

There are two supported paths; neither requires editing the comparator or
computing a hash by hand.

### From two event sequences (recommended)

Prepare two JSONL files of observations. `run_id` must be omitted (or `"auto"`),
because `new-pair` generates fresh run identities. Example raw line:

```json
{"source":"player-callback","source_seq":1,"source_clock_id":"synthetic-clock-ms","elapsed_ms":0,"event":"play_requested","evidence_kind":"callback","quality":"exact"}
```

Create a sealed pair directory outside the checkout:

```sh
./lab new-pair /path/to/my-pair \
  --case my-case --case-revision 1 \
  --condition synthetic-shared-clock-ms \
  --baseline-events baseline-raw.jsonl \
  --candidate-events candidate-raw.jsonl \
  --planned-window-end-ms 10000 \
  --baseline-build build-a --candidate-build build-b \
  --change-reason "compared build change" \
  --settings-json '{"subtitle_tracks":0}'

./lab replay /path/to/my-pair --out out/my-pair
```

`new-pair` generates fresh immutable run IDs, seals both observation files
(stamping `run_id`), computes the fixture and evidence SHA-256 digests, derives
completion state from the events, and declares `build.id`/`build.revision` when
the two supplied build values differ. Omit `--planned-window-end-ms` to use the
largest observed elapsed time, or pass it to keep a planned window longer than
an incomplete trace.

Required observation fields: `run_id`, `source`, `source_seq` (strictly
increasing integer), `source_clock_id`, `elapsed_ms` (integer milliseconds,
non-decreasing and inside the planned window), `event`, `evidence_kind`
(`callback`, `proxy` or `sampled`), `quality` (`exact` or `missing`), and
`missing_reason` when quality is `missing`. Dropped-frame events require integer
`value` and `unit: "frames"`. Supported events:

- Callback (`evidence_kind: "callback"`): `play_requested`,
  `first_frame_rendered`, `rebuffer_begin`, `rebuffer_end`, `seek_start`,
  `seek_end`, `user_pause`, `user_resume`, `ad_start`, `ad_end`,
  `observation_complete`.
- Readiness proxy (`evidence_kind: "proxy"`): `first_frame_readiness_proxy`.
- Sampled (`evidence_kind: "sampled"`): `dropped_frame_increment`,
  `dropped_frame_counter`.

Units: elapsed/startup/rebuffer values are integer milliseconds; dropped-frame
values are frames. Never mix unrelated monotonic clocks: all events and both
runs must share one `source_clock_id` (equal to the manifest
`environment.clock_id`).

### From the blank template

```sh
./lab template /path/to/my-pair
```

Fill `baseline/events.jsonl` and `candidate/events.jsonl`, update each
`fixture.json` (`id` must match the manifest), edit manifest metadata and any
intentional `declared_variables` in `pair.json`, then let `seal` generate fresh
IDs, completion and digests:

```sh
./lab seal /path/to/my-pair --refresh-run-id both --refresh-completion
./lab replay /path/to/my-pair
```

To mutate an already sealed pair, edit the observation or fixture files and run
`./lab seal <pair-dir> --refresh-run-id candidate` (or `both`) so the changed
run gets a new identity and the evidence and fixture digests are recomputed.
`seal` never invents events; a missing end event must stay missing and marked
incomplete.

## What the comparator measures

- **`startup_ms`**: `first_frame_rendered.elapsed_ms` minus
  `play_requested.elapsed_ms`. A `first_frame_readiness_proxy` is reported
  separately and never substituted; a proxy-only trace has unknown first render
  and an inconclusive startup metric.
- **`rebuffer_ms`**: sum of paired `rebuffer_begin`/`rebuffer_end` durations
  during intended playback only (after the first rendered frame and outside
  seeks, user pauses and ad transitions). Events in those contexts are listed
  as exclusions. A missing `rebuffer_end`, a context change during an open
  rebuffer, or incomplete coverage makes the rebuffer metric inconclusive while
  independently valid startup evidence is retained. Zero requires complete
  observed coverage.
- **`dropped_frames`** (present when either run has sampled dropped-frame
  evidence): either the sum of `dropped_frame_increment` values or the
  difference between first and last `dropped_frame_counter` readings, never
  both. Missing samples are not interpolated; a counter decrease is reported as
  a reset and makes the metric inconclusive.

The comparison record includes ordered baseline/candidate run IDs, comparator
version, configuration, per-metric exclusions, values, paired differences,
controls, explicitly declared changes, limitations and a decision. Overall
decision is `inconclusive` if any metric is inconclusive, otherwise
`no_difference` if every delta is zero, otherwise `difference`.

## Validity versus insufficient evidence

Malformed input fails validation with exit status `2` and no report:

- unsupported major `schema_version`, unknown fields/events, invalid JSON,
  broken manifest/observation references, non-monotonic `source_seq` or
  `elapsed_ms`, events outside the planned window;
- SHA-256 digest mismatch for an observation file or `fixture.json`, or fixture
  id mismatch;
- duplicate/conflicting run identities (baseline and candidate must have
  distinct run IDs; matched copies need distinct IDs and identical content);
- undeclared differences between runs in case, fixture, origin, environment or
  clock, observation window, time anchors, settings, condition or build. Only
  `build.id`, `build.revision`, `condition_id` and `settings.<path>` may be
  intentionally declared with matching baseline/candidate values in
  `pair.json`; fixture and clock differences are never comparable. Different
  synthetic/device origins stay separate.

Valid but insufficient evidence succeeds with exit status `0` and an
`inconclusive` decision naming the affected metric and reason. Consumers must
inspect the decision, not only the exit code. Examples include a missing
rebuffer end, incomplete coverage, proxy-only first render, missing dropped
frame samples or a counter reset. A well-formed zero delta requires complete
coverage and comparable inputs.

## Repository layout and checks

```text
lab                     shell entry point (python3 -B, no cache files)
runner/                 CLI, integrity checks and error type
metrics/                observation schema, per-run metrics, pair comparison
reports/                deterministic human summary
examples/paired-stall/  vetted synthetic worked example
examples/template/      blank pair template with field/unit notes
tests/                  standard-library unittest acceptance suite
```

Run the tests offline from the repository root:

```sh
python3 -B -m unittest discover -s tests -v
```

## Data exclusions and limitations

This repository holds source, tests and explicitly reviewed portable synthetic
examples only. Keep raw captures, private logs, device identifiers, local
configuration, generated media and build caches outside the tree. No remote is
configured; publication is a separate decision. The comparator does not map
unrelated monotonic clocks, infer player stalls from disconnected observers,
treat every buffer event as a rebuffer, or set release thresholds.
