# Security and privacy notes

## Scope

`playback-lab` is a local offline parser and comparator. It reads pair
directories and files you point it at, writes reports to standard output or to
explicit `--out`, `new-pair`, `seal` and `template` destinations, and makes no
network calls, telemetry, uploads or device access by design.

Security- or privacy-relevant weaknesses include, for example:

- a crafted pair path or manifest that reads or writes outside its declared
  pair/output directory;
- a malformed input that crashes with a stack trace or diagnostic exposing
  private paths or file contents;
- a failed replay leaving a fresh success report behind;
- unexpected network access, telemetry, credential use or hidden overwrite;
- report fields that expose sensitive user-supplied values more widely than the
  documented schema suggests.

Ordinary validation failures (exit `2` with a diagnostic), valid incomplete
evidence (exit `0`, decision `inconclusive`), and synthetic numeric differences
are expected behavior, not security vulnerabilities. Filesystem permissions on
directories you deliberately share are outside the tool's control.

## Handling sensitive reports

Do not include secrets, tokens, credentials, raw captures, account or device
identifiers, titles, server URLs, private absolute paths or household data in a
public report, issue or synthetic reproducer. Reports contain the observation
fields and metadata you supply; generate synthetic events with `./lab new-pair`
and inspect `comparison.json` and `summary.txt` before sharing.

This document does not publish a security email address or promise a response
time. If the maintainer or hosting service expressly provides a private
reporting channel, use only that channel for sensitive details; otherwise keep
the sensitive material local and share a minimal synthetic reproducer or a
short description of the affected command and rule. If sensitive data was
accidentally exposed somewhere public, remove it from places you control and
rotate any exposed credentials; do not paste it into a new report.
