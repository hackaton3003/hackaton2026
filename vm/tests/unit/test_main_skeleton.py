"""Every run ends with run_info and DONE, also when it fails (CONTRACT §2)."""

import sqlite3

import main


def test_run_writes_run_info_then_done(tmp_path, monkeypatch):
    monkeypatch.setattr(main, "OUT", tmp_path)
    monkeypatch.setenv("RUN_ID", "20261221T100000Z")
    monkeypatch.setenv("MAIL_SOURCE", "fixtures")
    assert main.run() == 0
    assert (tmp_path / "DONE").exists()
    conn = sqlite3.connect(tmp_path / "run.sqlite")
    row = conn.execute("SELECT run_id, source, result FROM run_info").fetchone()
    conn.close()
    assert row == ("20261221T100000Z", "fixtures", "error")
    assert (tmp_path / "DONE").stat().st_mtime_ns >= (tmp_path / "run.sqlite").stat().st_mtime_ns
