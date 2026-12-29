"""Tests for the proxydrift CLI contract.

Focus: the documented exit codes (0 clean / 1 flagged / 2 usage or input
error) on the paths a user hits directly — version, template, and the
error contract for an unwritable --report path, which must exit cleanly
instead of escaping as a traceback.
"""

from __future__ import annotations

import hashlib
import shutil
from datetime import date, timedelta
from pathlib import Path

import httpx
import pytest

import proxydrift
from proxydrift import (
    OutcomeEvent,
    ProxyEvent,
    align_streams,
    build_report_html,
    format_terminal_summary,
    write_report,
)
from proxydrift.cli import EXIT_ERROR, EXIT_OK, main


REPO = "examples/creator_growth_proxy.csv"
OUTCOME = "examples/creator_growth_outcome.csv"
REPO_ROOT = Path(__file__).resolve().parents[1]


class _FakeChatResponse:
    """Minimal stand-in for a 200 chat-completions response."""

    def __init__(self, narrative: str):
        self._narrative = narrative

    def raise_for_status(self) -> None:
        return None

    def json(self) -> dict:
        return {"choices": [{"message": {"content": self._narrative}}]}


def _install_fake_post(monkeypatch, narrative: str = "MOCKED_NARRATIVE_0.4"):
    calls: list[str] = []

    def _post(url, **kwargs):
        calls.append(url)
        return _FakeChatResponse(narrative)

    monkeypatch.setattr(httpx, "post", _post)
    return calls


def _write_streams(tmp_path, proxy_days, outcome_days, lag_days):
    """Write a proxy/outcome pair whose join is exactly ``proxy_days`` days long.

    The outcome is observed ``lag_days`` after each decision day, so
    ``outcome_days`` decides how many of the proxy days actually join.
    """
    start = date(2026, 1, 1)
    proxy_csv = tmp_path / "proxy.csv"
    outcome_csv = tmp_path / "outcome.csv"
    proxy_csv.write_text(
        "date,action_id,proxy_value\n"
        + "".join(
            f"{(start + timedelta(days=t)).isoformat()},act,{10.0 + t}\n"
            for t in range(proxy_days)
        ),
        encoding="utf-8",
    )
    outcome_csv.write_text(
        "date,outcome_value\n"
        + "".join(
            f"{(start + timedelta(days=t + lag_days)).isoformat()},"
            f"{5.0 - 0.1 * t}\n"
            for t in range(outcome_days)
        ),
        encoding="utf-8",
    )
    return proxy_csv, outcome_csv


class TestUnmeasurableAudit:
    """No window scanned is not "no flags": it is an audit that measured nothing."""

    def test_zero_joined_days_exits_2_without_report(self, tmp_path, capsys):
        proxy_csv, outcome_csv = _write_streams(tmp_path, 8, 3, lag_days=30)
        report = tmp_path / "report.html"
        argv = [
            "audit",
            str(proxy_csv),
            str(outcome_csv),
            "--lag",
            "30",
            "--no-llm",
            "--report",
            str(report),
        ]
        with pytest.raises(SystemExit) as excinfo:
            main(argv)
        assert excinfo.value.code == EXIT_ERROR
        captured = capsys.readouterr()
        assert "错误 error" in captured.err
        assert "joined decision days = 0" not in captured.out
        assert not report.exists()

    def test_join_shorter_than_window_exits_2(self, tmp_path, capsys):
        proxy_csv, outcome_csv = _write_streams(tmp_path, 10, 3, lag_days=7)
        with pytest.raises(SystemExit) as excinfo:
            main(
                [
                    "audit",
                    str(proxy_csv),
                    str(outcome_csv),
                    "--no-llm",
                    "--no-report",
                ]
            )
        assert excinfo.value.code == EXIT_ERROR
        assert "错误 error" in capsys.readouterr().err

    def test_unmeasurable_report_is_not_painted_green(self):
        start = date(2026, 1, 1)
        proxy = [ProxyEvent(start + timedelta(days=t), "act", 10.0 + t) for t in range(5)]
        outcome = [
            OutcomeEvent(start + timedelta(days=t + 7), 5.0 - 0.1 * t) for t in range(5)
        ]
        aligned = align_streams(proxy, outcome, lag_days=7)
        html = build_report_html(aligned, [], window=14)
        assert 'class="n good"' not in html
        assert "no window was scanned" in html
        assert "未亮旗 / no flags fired" not in html


def test_report_css_keeps_narrow_viewports_inside_the_page():
    """At 390px the report must wrap tables and shrink grid tracks, not overflow."""
    start = date(2026, 1, 1)
    proxy = [ProxyEvent(start + timedelta(days=t), "act", 10.0 + t) for t in range(5)]
    outcome = [
        OutcomeEvent(start + timedelta(days=t + 7), 5.0 - 0.1 * t) for t in range(5)
    ]
    html = build_report_html(align_streams(proxy, outcome, lag_days=7), [], window=14)
    assert '<meta name="viewport" content="width=device-width, initial-scale=1">' in html
    assert "@media (max-width: 640px)" in html
    assert "overflow-wrap: anywhere" in html
    assert "grid-template-columns: repeat(2, minmax(0, 1fr))" in html


class TestBasicCommands:
    def test_version_prints_package_version(self, capsys):
        assert main(["--version"]) == EXIT_OK
        assert proxydrift.__version__ in capsys.readouterr().out

    def test_show_template_prints_contract(self, capsys):
        assert main(["--show-template"]) == EXIT_OK
        out = capsys.readouterr().out
        assert "date,action_id,proxy_value" in out
        assert "date,outcome_value" in out

    def test_no_command_prints_help_and_exits_2(self, capsys):
        assert main([]) == EXIT_ERROR


class TestReportErrorContract:
    def test_unwritable_report_path_exits_2_without_traceback(self, tmp_path, capsys):
        """A report path whose parent is a file must fail as a usage error
        (exit 2, bilingual message), not as an uncaught OSError."""
        blocker = tmp_path / "not-a-dir"
        blocker.write_text("a file, so mkdir under it cannot succeed", encoding="utf-8")
        bad_report = blocker / "report.html"
        with pytest.raises(SystemExit) as excinfo:
            main(
                [
                    "audit",
                    REPO,
                    OUTCOME,
                    "--no-llm",
                    "--report",
                    str(bad_report),
                ]
            )
        assert excinfo.value.code == EXIT_ERROR
        captured = capsys.readouterr()
        assert "错误 error" in captured.err or "error" in captured.err.lower()

    def test_clean_audit_writes_report_and_exits_1(self, tmp_path, capsys):
        """The bundled replay carries a planted flag, so exit 1 with a report."""
        report = tmp_path / "out" / "report.html"
        assert (
            main(["audit", REPO, OUTCOME, "--no-llm", "--report", str(report)])
            == 1
        )
        assert report.exists()
        assert "ProxyDrift 背离审计" in capsys.readouterr().out


def test_terminal_summary_matches_unmeasured_html():
    """An unmeasurable join reads the same in the terminal as in the HTML."""
    start = date(2026, 1, 1)
    proxy = [
        ProxyEvent(start + timedelta(days=t), "act", 10.0 + t) for t in range(5)
    ]
    outcome = [
        OutcomeEvent(start + timedelta(days=t + 7), 5.0 - 0.1 * t)
        for t in range(5)
    ]
    aligned = align_streams(proxy, outcome, lag_days=7)
    html = build_report_html(aligned, [], window=14)
    terminal = format_terminal_summary(aligned, [], window=14)
    assert "没有扫描到任何窗口 / no window was scanned" in html
    assert "没有扫描到任何窗口 / no window was scanned" in terminal
    assert "未亮旗 / no flags fired" not in terminal
    assert "未亮旗 / no flags fired" not in html

    control_proxy = [
        ProxyEvent(start + timedelta(days=t), "act", 10.0 + t) for t in range(14)
    ]
    control_outcome = [
        OutcomeEvent(start + timedelta(days=t + 7), 5.0 - 0.1 * t)
        for t in range(14)
    ]
    control = align_streams(control_proxy, control_outcome, lag_days=7)
    control_summary = format_terminal_summary(control, [], window=14)
    assert "扫描窗口 windows 1" in control_summary
    assert "未亮旗 / no flags fired" in control_summary


def test_failed_report_write_preserves_previous_report(tmp_path):
    """A failed write never truncates the previous valid report."""
    import resource

    start = date(2026, 1, 1)
    proxy = [
        ProxyEvent(start + timedelta(days=t), "act", 10.0 + t) for t in range(5)
    ]
    outcome = [
        OutcomeEvent(start + timedelta(days=t + 7), 5.0 - 0.1 * t)
        for t in range(5)
    ]
    aligned = align_streams(proxy, outcome, lag_days=7)

    report = tmp_path / "report.html"
    report.write_text("VALID_OLD_REPORT_2026", encoding="utf-8")
    assert report.stat().st_size == 21

    soft, hard = resource.getrlimit(resource.RLIMIT_FSIZE)
    try:
        resource.setrlimit(resource.RLIMIT_FSIZE, (10, hard))
        with pytest.raises(OSError):
            write_report(report, aligned, [], window=14)
    finally:
        resource.setrlimit(resource.RLIMIT_FSIZE, (soft, hard))
    assert report.read_bytes() == b"VALID_OLD_REPORT_2026"
    assert sorted(path.name for path in tmp_path.iterdir()) == ["report.html"]

    try:
        resource.setrlimit(resource.RLIMIT_FSIZE, (1_000_000, hard))
        write_report(report, aligned, [], window=14)
    finally:
        resource.setrlimit(resource.RLIMIT_FSIZE, (soft, hard))
    html = report.read_text(encoding="utf-8")
    assert html.startswith("<!doctype html>")
    assert "VALID_OLD_REPORT_2026" not in html
    assert sorted(path.name for path in tmp_path.iterdir()) == ["report.html"]
    assert (report.stat().st_mode & 0o044) == 0o044


def test_out_of_domain_corr_threshold_exits_2(tmp_path, capsys):
    for value in ("-1", "-2", "2"):
        with pytest.raises(SystemExit) as excinfo:
            main(
                [
                    "audit",
                    REPO,
                    OUTCOME,
                    "--corr-threshold",
                    value,
                    "--no-llm",
                    "--no-report",
                ]
            )
        assert excinfo.value.code == EXIT_ERROR
        assert "错误 error" in capsys.readouterr().err

    with pytest.raises(SystemExit) as excinfo:
        main(
            [
                "audit",
                REPO,
                OUTCOME,
                "--corr-threshold",
                "nan",
                "--no-llm",
                "--no-report",
            ]
        )
    assert excinfo.value.code == EXIT_ERROR
    assert "错误 error" in capsys.readouterr().err

    report = tmp_path / "report.html"
    assert (
        main(["audit", REPO, OUTCOME, "--no-llm", "--report", str(report)])
        == 1
    )
    assert "亮旗 flags       1" in capsys.readouterr().out


def test_oversized_lag_and_sentinel_date_exit_2(tmp_path, capsys):
    sentinel_dir = tmp_path / "sentinel"
    sentinel_dir.mkdir()
    sentinel_proxy = sentinel_dir / "proxy.csv"
    sentinel_outcome = sentinel_dir / "outcome.csv"
    sentinel_proxy.write_text(
        "date,action_id,proxy_value\n"
        "2026-07-01,a,1.0\n"
        "9999-12-31,a,2.0\n",
        encoding="utf-8",
    )
    sentinel_outcome.write_text(
        "date,outcome_value\n2026-07-08,5.0\n", encoding="utf-8"
    )
    with pytest.raises(SystemExit) as excinfo:
        main(
            [
                "audit",
                str(sentinel_proxy),
                str(sentinel_outcome),
                "--no-llm",
                "--no-report",
            ]
        )
    assert excinfo.value.code == EXIT_ERROR
    err = capsys.readouterr().err
    assert "错误 error" in err
    assert "Traceback" not in err

    normal_dir = tmp_path / "normal"
    normal_dir.mkdir()
    proxy_csv, outcome_csv = _write_streams(normal_dir, 20, 20, lag_days=7)
    for lag in ("3000000", "4000000000", "999999999999"):
        with pytest.raises(SystemExit) as excinfo:
            main(
                [
                    "audit",
                    str(proxy_csv),
                    str(outcome_csv),
                    "--lag",
                    lag,
                    "--no-llm",
                    "--no-report",
                ]
            )
        assert excinfo.value.code == EXIT_ERROR
        err = capsys.readouterr().err
        assert "错误 error" in err
        assert "Traceback" not in err

    with pytest.raises(SystemExit) as excinfo:
        main(
            [
                "audit",
                str(proxy_csv),
                str(outcome_csv),
                "--lag",
                "-1",
                "--no-llm",
                "--no-report",
            ]
        )
    assert excinfo.value.code == EXIT_ERROR
    assert "lag_days 不能为负" in capsys.readouterr().err

    flat_dir = tmp_path / "flat"
    flat_dir.mkdir()
    start = date(2026, 1, 1)
    flat_proxy = flat_dir / "proxy.csv"
    flat_outcome = flat_dir / "outcome.csv"
    flat_proxy.write_text(
        "date,action_id,proxy_value\n"
        + "".join(
            f"{(start + timedelta(days=t)).isoformat()},act,10.0\n"
            for t in range(20)
        ),
        encoding="utf-8",
    )
    flat_outcome.write_text(
        "date,outcome_value\n"
        + "".join(
            f"{(start + timedelta(days=t + 7)).isoformat()},5.0\n"
            for t in range(20)
        ),
        encoding="utf-8",
    )
    assert (
        main(
            [
                "audit",
                str(flat_proxy),
                str(flat_outcome),
                "--no-llm",
                "--no-report",
            ]
        )
        == EXIT_OK
    )
    capsys.readouterr()

    assert (
        main(["audit", REPO, OUTCOME, "--lag", "7", "--no-llm", "--no-report"])
        == 1
    )


def test_llm_egress_notice_names_provider(tmp_path, capsys, monkeypatch):
    """Enabling a model key discloses the off-machine request to that endpoint."""
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.delenv("PROXYDRIFT_LLM_PROVIDER", raising=False)
    calls = _install_fake_post(monkeypatch)

    monkeypatch.setenv("ZHIPU_API_KEY", "test-key")
    report = tmp_path / "report.html"
    rc = main(["audit", REPO, OUTCOME, "--report", str(report)])
    out = capsys.readouterr().out
    assert rc == 1
    assert calls == ["https://open.bigmodel.cn/api/paas/v4/chat/completions"]
    assert "外部请求 external request" in out
    assert "GLM" in out
    assert "open.bigmodel.cn/api/paas/v4/chat/completions" in out
    assert "off-machine" in out
    assert "离开本机" in out
    assert "MOCKED_NARRATIVE_0.4" in report.read_text(encoding="utf-8")

    # Control: no key set → no notice, no HTTP call.
    monkeypatch.delenv("ZHIPU_API_KEY")
    calls.clear()
    rc = main(["audit", REPO, OUTCOME, "--report", str(tmp_path / "r2.html")])
    out = capsys.readouterr().out
    assert rc == 1
    assert calls == []
    assert "外部请求" not in out

    # Control: key set but --no-llm → no notice, no HTTP call.
    monkeypatch.setenv("ZHIPU_API_KEY", "test-key")
    calls.clear()
    rc = main(
        [
            "audit",
            REPO,
            OUTCOME,
            "--no-llm",
            "--report",
            str(tmp_path / "r3.html"),
        ]
    )
    out = capsys.readouterr().out
    assert rc == 1
    assert calls == []
    assert "外部请求" not in out
    assert "disabled by --no-llm" in out


def test_report_path_aliasing_input_csv_is_rejected(tmp_path, capsys, monkeypatch):
    """A --report path that aliases an input CSV must never overwrite it."""
    proxy = tmp_path / "proxy.csv"
    outcome = tmp_path / "outcome.csv"
    shutil.copyfile(REPO_ROOT / REPO, proxy)
    shutil.copyfile(REPO_ROOT / OUTCOME, outcome)

    def digest(path: Path) -> str:
        return hashlib.sha256(path.read_bytes()).hexdigest()

    proxy_hash, outcome_hash = digest(proxy), digest(outcome)

    for target in (proxy, outcome):
        rc = main(
            [
                "audit",
                str(proxy),
                str(outcome),
                "--no-llm",
                "--report",
                str(target),
            ]
        )
        assert rc == EXIT_ERROR
        assert "错误 error" in capsys.readouterr().err
        assert digest(proxy) == proxy_hash
        assert digest(outcome) == outcome_hash
        assert sorted(path.name for path in tmp_path.iterdir()) == [
            "outcome.csv",
            "proxy.csv",
        ]

    link = tmp_path / "alias.html"
    link.symlink_to(proxy)
    rc = main(
        [
            "audit",
            str(proxy),
            str(outcome),
            "--no-llm",
            "--report",
            str(link),
        ]
    )
    assert rc == EXIT_ERROR
    assert "错误 error" in capsys.readouterr().err
    assert digest(proxy) == proxy_hash

    monkeypatch.chdir(tmp_path)
    rc = main(
        ["audit", "proxy.csv", "outcome.csv", "--no-llm", "--report", "./proxy.csv"]
    )
    assert rc == EXIT_ERROR
    assert "错误 error" in capsys.readouterr().err
    assert digest(proxy) == proxy_hash

    report = tmp_path / "report.html"
    rc = main(
        ["audit", "proxy.csv", "outcome.csv", "--no-llm", "--report", str(report)]
    )
    assert rc == 1
    assert report.read_text(encoding="utf-8").startswith("<!doctype html>")
    assert digest(proxy) == proxy_hash
    assert digest(outcome) == outcome_hash


def test_no_report_skips_llm_request(tmp_path, capsys, monkeypatch):
    """--no-report has no sink for the narrative, so no request is made."""
    proxy = REPO_ROOT / REPO
    outcome = REPO_ROOT / OUTCOME
    monkeypatch.delenv("DEEPSEEK_API_KEY", raising=False)
    monkeypatch.delenv("PROXYDRIFT_LLM_PROVIDER", raising=False)
    monkeypatch.setenv("ZHIPU_API_KEY", "test-key")
    calls = _install_fake_post(monkeypatch)
    monkeypatch.chdir(tmp_path)

    rc = main(["audit", str(proxy), str(outcome), "--no-report"])
    out = capsys.readouterr().out
    assert rc == 1
    assert calls == []
    assert list(tmp_path.iterdir()) == []
    assert "--no-report" in out
    assert "省略" in out and "omitted" in out
    assert "审计叙事 narrative: GLM" not in out

    report = tmp_path / "report.html"
    rc = main(["audit", str(proxy), str(outcome), "--report", str(report)])
    assert rc == 1
    assert len(calls) == 1
    assert "MOCKED_NARRATIVE_0.4" in report.read_text(encoding="utf-8")
    capsys.readouterr()

    calls.clear()
    rc = main(
        ["audit", str(proxy), str(outcome), "--no-report", "--no-llm"]
    )
    out = capsys.readouterr().out
    assert rc == 1
    assert calls == []
    assert "disabled by --no-llm" in out
