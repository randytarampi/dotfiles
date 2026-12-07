"""Process attribution and memory sampling for the context probe."""

import local_context_metrics as metrics


def _fake_output(argv, **kwargs):
    if argv[0] == "lsof":
        return "123\n"
    if argv[:3] == ["ps", "-o", "command="]:
        return "/opt/homebrew/bin/omlx-server\n"
    if argv[:3] == ["ps", "-o", "rss="]:
        return "2097152\n"
    if argv == ["sysctl", "vm.swapusage"]:
        return "vm.swapusage: total = 1024.00M  used = 12.50M  free = 1011.50M\n"
    raise AssertionError(argv)


def test_memory_snapshot_reads_attributed_rss_and_swap(monkeypatch):
    monkeypatch.setattr(metrics.subprocess, "check_output", _fake_output)
    monkeypatch.setattr(metrics.sys, "platform", "darwin")
    snapshot = metrics.memory_snapshot(port=11427)
    assert snapshot == {
        "omlx_pid": 123,
        "omlx_rss_gib": 2.0,
        "swap_used_mib": 12.5,
    }


def test_memory_snapshot_reports_unknown_for_ambiguous_or_foreign_listener(
    monkeypatch,
):
    monkeypatch.setattr(
        metrics.subprocess, "check_output", lambda argv, **kwargs: "123\n456\n"
    )
    snapshot = metrics.memory_snapshot(port=11427)
    assert snapshot["omlx_pid"] is None
    assert snapshot["omlx_rss_gib"] is None

    def foreign(argv, **kwargs):
        if argv[0] == "lsof":
            return "123\n"
        return "python -m http.server\n"

    monkeypatch.setattr(metrics.subprocess, "check_output", foreign)
    assert metrics.memory_snapshot(port=11427)["omlx_pid"] is None


def test_memory_snapshot_without_a_port_is_unknown(monkeypatch):
    monkeypatch.setattr(metrics.subprocess, "check_output", _fake_output)
    monkeypatch.setattr(metrics.sys, "platform", "darwin")
    snapshot = metrics.memory_snapshot(port=None)
    assert snapshot["omlx_pid"] is None
    assert snapshot["omlx_rss_gib"] is None
    assert snapshot["swap_used_mib"] == 12.5
