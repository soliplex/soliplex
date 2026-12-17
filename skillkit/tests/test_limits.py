from soliplex.skillkit import limits


def test_host_calls_fit_in_suspensions():
    # Each host call is one suspension, plus one fixed per run.
    assert limits.MAX_HOST_CALLS + 1 <= limits.MAX_SUSPENSIONS


def test_run_deadline_outlasts_a_turn():
    assert limits.RUN_DEADLINE_SECS > limits.TURN_TIMEOUT_SECS
    assert limits.TURN_TIMEOUT_SECS > limits.FEED_DURATION_SECS
