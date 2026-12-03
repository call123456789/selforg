# Protocol compatibility v3

Parallel branch `hybrid-protocol-v3` adds deterministic protocol normalization to v2.
Live v2 runs produced complete tool-name/arguments frames, misplaced reason fields and
JSON missing only final container closers. V3 accepts only those unambiguous shapes;
it never invents action names, parameter values or unfinished strings. Canonical calls
still pass the same action schema, organization and permission checks. Normalization
rules are recorded as protocol_normalized events. The explicit run_python argv form
[python3, -c, code] is accepted as an alias for code.

129 regression tests pass, including malformed/ambiguous rejection and preserving
spawn_agent's actual reason parameter. The v2 branch and its live runs remain untouched.

The companion v3 adapter additionally corrects Agents-A1's private reasoning capability
flag. Pi's installed anthropic-messages adapter otherwise does not transmit explicit
thinking disabled when thinking off is requested. No global model registry is modified.
Task graders and all suite budgets are otherwise identical to v2.
