# Contributing to playback-lab

This source tree does not establish a hosting service, issue tracker, chat room,
response time or maintainer contact. Use only a workflow or channel that the
repository host or maintainer expressly provides; otherwise keep changes local
until a channel is documented.

## Scope and expectations

Keep contributions focused on the small offline comparator:

- Python standard library only; no network calls, telemetry, uploads, device
  access, credentials or new runtime dependencies.
- Preserve explicit evidence/abstention semantics and versioned schemas. Never
  turn missing evidence into a success verdict.
- Keep examples portable and synthetic; do not add raw captures, proprietary
  media, private logs, local absolute paths or personal/device identifiers.
- Do not claim player, device, reliability or release-threshold performance from
  synthetic arithmetic.
- Do not include third-party code, media or data unless you can explain its
  origin and compatible redistribution terms; no third-party NOTICE is implied
  unless one is clearly required.

Large changes, new input formats or schema changes need agreement on scope
before implementation. If no discussion channel is provided, keep the change
local and document the proposed contract in your notes.

## Checks before sharing a change

From the repository root, run at least:

```sh
python3 -B -m unittest discover -s tests -v
./lab replay examples/paired-stall
./lab replay examples/paired-stall-incomplete
```

For documentation changes, verify every relative link resolves and keep
instructions consistent with observed commands. For behavior or validation
changes, add or update offline tests, update README/template examples when the
interface changes, and explain any changed expected result. Do not silently
change an existing input or expected answer; version incompatible contracts and
retain a known replay for upgrades.

Before proposing or sharing, check the diff and new files for credentials,
tokens, private paths, tracker links, raw samples, generated media, caches and
unrelated changes. See [SECURITY.md](SECURITY.md) for sensitive material.

## Conduct

Be respectful and evidence-focused: critique reasoning and results rather than
people. Do not post another person's private data, credentials or captures.
Harassment, intimidation or deliberate exposure of private information is not
acceptable. No moderation contact or enforcement service is promised here; use
any host-provided moderation route that actually exists.

## License and contributions

No license has been adopted for this source tree yet. Do not assume contribution
terms, redistribution rights or a warranty until the owner adds an approved
`LICENSE` file and any required notice. Only contribute material you have the
right to share under compatible terms, and flag any attribution or notice
question in your change description.
