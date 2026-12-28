# team-chess reference

Stdlib Python reference for specs/team-chess, used by tests/test_spec_harnesses.py to prove the harness.
Its rules are written independently of the harness's oracle (`rules.py`), so that the two check each other.
Its API is one possible design; the adapter is `tests/fixtures/adapters/teamchess_ref.py`.
