# playback-lab

Did a playback change make things worse, and is the available evidence enough to
say?

`playback-lab` compares two trace runs offline, reports which observations
support each difference, and abstains with an explicit reason when evidence is
missing or two runs are not comparable.

All bundled examples are **synthetic**. They demonstrate calculator and
validation behavior only, not player or device performance, and imply no release
threshold or reliability claim.

## Quick start: one offline command

Requirements: Python 3.10 or newer and a POSIX shell (`./lab`). No install,
network, credentials, Android tooling, database or sibling repository is
needed. The tool uses the Python standard library only and writes no bytecode
caches.

From the repository root:

```sh
./lab replay examples/paired-stall
```

Expected synthetic result (exit `0`):

- `startup_ms`: baseline 800 ms, candidate 1000 ms, delta **+200 ms**
- `rebuffer_ms`: baseline 400 ms, candidate 1200 ms, delta **+800 ms**
- decision: `difference`
- `report_id`: `replay-a09cce608f0c7447`

Deltas are candidate minus baseline; positive means more elapsed time. The
core output is:

```text
metric startup_ms (ms): baseline 800 ms -> candidate 1000 ms · delta +200 ms · ok
metric rebuffer_ms (ms): baseline 400 ms -> candidate 1200 ms · delta +800 ms · ok
decision: difference — candidate differs from baseline: startup_ms +200 ms, rebuffer_ms +800 ms
```

### Inconclusive counterexample

```sh
./lab replay examples/paired-stall-incomplete
```

This also exits `0` — the inputs are valid, but the evidence is incomplete:

- `startup_ms`: baseline 800 ms, candidate 1000 ms, delta **+200 ms** retained
- `rebuffer_ms`: `inconclusive` because the candidate is missing
  `rebuffer_end` for an interruption beginning at 4000 ms
- decision: `inconclusive`

```text
metric startup_ms (ms): baseline 800 ms -> candidate 1000 ms · delta +200 ms · ok
metric rebuffer_ms (ms): baseline 400 ms -> candidate inconclusive (missing rebuffer_end for interruption beginning at 4000 ms) · delta n/a · inconclusive
decision: inconclusive — comparison inconclusive: rebuffer_ms (candidate: missing rebuffer_end for interruption beginning at 4000 ms)
```

Valid but incomplete evidence is different from invalid data: malformed,
corrupt or non-comparable inputs exit `2` with a diagnostic on standard error
and write no fresh report. Consumers must inspect the decision, not only the
exit code.

### Saving reports

```sh
./lab replay examples/paired-stall --out out/paired-stall --json
```

`--out DIR` writes `comparison.json` and `summary.txt` atomically. Canonical
reports exclude wall-clock timestamps, absolute paths and random output IDs, so
repeat runs over the same inputs are byte-for-byte identical. `report_id` is a
deterministic digest of the canonical report body. A replay report is derived
evidence and never counts as a new trial.

Exit status: `0` for a valid replay even when the decision is `inconclusive`;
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
(stamping `run_id`), computes fixture and evidence SHA-256 digests, derives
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
`inconclusive` decision naming the affected metric and reason. Examples include
a missing rebuffer end, incomplete coverage, proxy-only first render, missing
dropped-frame samples or a counter reset. A well-formed zero delta requires
complete coverage and comparable inputs.

## Sharing a reproducible case safely

A useful report is usually a tiny synthetic pair, not a raw capture. Include:

1. The command, result decision and `report_id` (and `comparator_version`) from
   `comparison.json`.
2. Two short synthetic event sequences, or a minimal pair directory created
   with `./lab new-pair` so identities and digests are generated.
3. Expected versus actual metric values, delta, decision and exit status.
4. Python version and OS family only.
5. `comparison.json` and `summary.txt` produced from synthetic inputs.

Before sharing, review the pair and reports:

- Do not include raw traces, household names or titles, account or device
  identifiers, server URLs, credentials/tokens, proprietary media, or local
  absolute paths.
- Treat everything you supply as shareable: `source`, `case`, `condition_id`,
  build IDs, fixture metadata and settings appear in reports. Use synthetic or
  pseudonymous values.
- Reports omit wall-clock timestamps, absolute paths and random output IDs, but
  they still contain the fields you supplied. Inspect before posting.
- If a case depends on sensitive data, do not paste it. Describe the rule or
  decision and construct minimal synthetic events that exercise the same
  behavior. Keep the sensitive material local until a channel expressly
  authorized by the maintainer is provided.

## Support

There is no guaranteed support channel, response time or compatibility
commitment for this tool. No maintainer email address, chat room, issue tracker
or security mailbox is created or implied by this document. If this copy was
provided through a hosting service with an enabled issue tracker, use that for
non-sensitive usage questions and minimal synthetic reproducers. Otherwise keep
your notes with your local copy until a channel is expressly provided.

## Contributing and conduct

Contribution arrangements, review workflows and issue-tracker availability
depend on where this copy is hosted; none is assumed here. Keep changes focused
on the offline comparator, include offline tests, preserve versioned behavior
and synthetic portability, and never include private traces or third-party
material without compatible terms. See [CONTRIBUTING.md](CONTRIBUTING.md) for
checks and conduct expectations.

## Sensitive reports

Do not post raw traces, tokens, account details, household viewing data or other
sensitive material in a public issue or attach it to a synthetic example. If a
release of the tool exposes private data or unsafe file behavior, keep details
local and share only a minimal synthetic reproducer or short description of the
affected command/rule. This document publishes no security address and makes no
response-time promise; share sensitive material only through a channel that the
maintainer or host explicitly provides after review. See
[SECURITY.md](SECURITY.md).

## License and attribution

This is original work written for the offline playback comparison task. It uses
only the Python standard library; no third-party code, media or traces are
bundled, so no separate third-party NOTICE is required. It is independent of any
player project and claims no upstream code or ownership.

Copyright (c) 2026 Walter Levan. This source tree is licensed under the MIT
License; see [LICENSE](LICENSE) for the full copyright and permission notice.
See [CONTRIBUTING.md](CONTRIBUTING.md#license-and-contributions) for
contribution expectations.

## Repository layout and tests

```text
lab                         shell entry point (python3 -B, no cache files)
runner/                     CLI, integrity checks and error type
metrics/                    observation schema, per-run metrics, pair comparison
reports/                    deterministic human summary
examples/paired-stall/      synthetic worked example
examples/paired-stall-incomplete/  synthetic abstention example
examples/template/          blank pair template with field/unit notes
tests/                      standard-library unittest acceptance suite
```

Run the offline test suite from the repository root:

```sh
python3 -B -m unittest discover -s tests -v
```

The current suite runs 15 tests.

## Limitations and private data

This repository holds source, tests and small portable synthetic examples only.
Keep raw captures, private logs, device identifiers, local configuration,
generated media and build caches outside the tree. The tool does not map
unrelated monotonic clocks, infer player stalls from disconnected observers,
treat every buffer event as a rebuffer, or set release thresholds. It is an
offline comparator and calculator check, not a player benchmark or device
observer.
