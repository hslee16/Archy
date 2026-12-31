from archy.forbid_handoff import no_verdict


def test_no_verdict_reason_has_one_full_stop() -> None:
    reason = no_verdict("--forbid", "the graph could not be read.")
    assert reason == (
        "--forbid produced no transitive verdict "
        "(the graph could not be read)."
    )
