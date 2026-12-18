from types import SimpleNamespace

import pytest

from scripts import check_public_files


def select_tracked_file(monkeypatch, tmp_path, name, content):
    path = tmp_path / name
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(
        check_public_files.subprocess,
        "run",
        lambda *args, **kwargs: SimpleNamespace(stdout=name.encode() + b"\x00"),
    )


@pytest.mark.parametrize(
    "name",
    [
        ".env.production",
        "nested/.env",
        "nested/.streamlit/secrets.toml",
        "nested/state.sqlite3",
        "nested/state.sqlite3-wal",
        "legacy-backups/import/users.json",
    ],
)
def test_private_paths_are_rejected(tmp_path, monkeypatch, capsys, name):
    select_tracked_file(monkeypatch, tmp_path, name, "private-data")
    assert check_public_files.main() == 1
    output = capsys.readouterr().out
    assert "private/generated path" in output
    assert "private-data" not in output


@pytest.mark.parametrize(
    "prefix,length",
    [("gsk_", 32), ("github_pat_", 32), ("sk-proj-", 32), ("AKIA", 16), ("AIza", 35)],
)
def test_secret_values_are_detected_without_printing_them(
    tmp_path, monkeypatch, capsys, prefix, length
):
    secret = prefix + "A" * length
    select_tracked_file(monkeypatch, tmp_path, "app/example.py", secret)
    assert check_public_files.main() == 1
    output = capsys.readouterr().out
    assert "possible secret/personal identifier" in output
    assert secret not in output


def test_sanitized_environment_example_is_allowed(tmp_path, monkeypatch, capsys):
    select_tracked_file(monkeypatch, tmp_path, ".env.example", "GROQ_API_KEY=\n")
    assert check_public_files.main() == 0
    assert "0 problems" in capsys.readouterr().out
