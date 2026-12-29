# playback-lab

Local-only owned Git repository for reproducible offline playback comparisons.
The streaming parent workspace is outside Git; this checkout is the only product
boundary.

## Purpose

Give a playback engineer one offline command that compares two trace runs,
shows which evidence supports each difference and says when evidence is missing
or the pair is not comparable. Results from synthetic inputs are labelled
synthetic and establish calculator behavior only.

## Offline entry point proposal (P01)

From this directory:

```sh
./lab replay examples/paired-stall
```

P00 only establishes the repository and its boundaries. The comparator, example
inputs, schema and tests described by the P01 plan are added after P00 is
verified.

## Data exclusions

This repository holds source, tests and explicitly reviewed portable synthetic
examples only. Keep raw captures, device logs, local configuration, generated
media, build caches, private records and absolute paths outside the tree (see
`.gitignore` and `specs/workspace.md`). No network, device or sibling-repository
dependency is required for offline replay.

## Boundaries

This checkout is local-only. No remote is configured. Publication, pushes,
device access and release policy are separate decisions recorded in the private
workspace records.
