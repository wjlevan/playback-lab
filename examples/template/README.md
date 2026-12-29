# Blank pair template

Copy this directory (`./lab template <dir>`), or let `./lab new-pair` build a
sealed pair directly from two event sequences. Do not edit the comparator.

1. Put one JSON object per line in `baseline/events.jsonl` and
   `candidate/events.jsonl`. The required event fields are `source`,
   `source_seq` (strictly increasing integer), `source_clock_id`, `elapsed_ms`
   (integer milliseconds, non-decreasing), `event`, `evidence_kind`
   (`callback`, `proxy` or `sampled`), `quality` (`exact` or `missing`) and
   `run_id` (the sealed run identity). `source` names the collector. Missing
   observations also need `missing_reason`. Dropped-frame observations need
   integer `value` and `unit: "frames"`.
2. Common callback events: `play_requested`, `first_frame_rendered`,
   `rebuffer_begin`, `rebuffer_end`, `seek_start`, `seek_end`, `user_pause`,
   `user_resume`, `ad_start`, `ad_end`, `observation_complete`. A readiness
   proxy uses `first_frame_readiness_proxy` with `evidence_kind: "proxy"`.
   Dropped frames use `dropped_frame_increment` or `dropped_frame_counter` with
   `evidence_kind: "sampled"`.
3. Edit `fixture.json` in each run directory (`id` must match), the manifest
   metadata (`case`, `condition_id`, `build`, `environment`, `settings`,
   `planned_window`, `time_anchors`), and declare any intentional change in
   `pair.json` `declared_variables` (`build.id`, `build.revision`,
   `condition_id` or `settings.<path>` with baseline/candidate values).
4. Run `./lab seal <pair-dir> --refresh-run-id both --refresh-completion`.
   `seal` creates fresh run identities, stamps them into every observation,
   updates completion from the events and recomputes the fixture and evidence
   digests. No manual hashing is needed.
5. Run `./lab replay <pair-dir>` (optionally `--out <dir>` for
   `comparison.json` and `summary.txt`, or `--json` on standard output).

Units are integer milliseconds for `elapsed_ms` and frame counts for dropped
frames. Validity is separate from conclusions: malformed or corrupt data exits
nonzero and writes no report; a valid but incomplete trace exits 0 with an
`inconclusive` decision and a per-metric reason.
