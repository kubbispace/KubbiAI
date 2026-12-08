import os

from kubbiai.pi_demo import prepare


def test_pi_demo_cannot_inherit_an_external_database(tmp_path, monkeypatch):
    monkeypatch.setenv("KUBBI_DATABASE_URL", "not-a-database-url")
    monkeypatch.setenv("KUBBI_AUTH_PROVIDER", "oidc")
    configurations = prepare(tmp_path)
    assert len(configurations) == 2
    assert (tmp_path / "kubbiai.db").is_file()
    assert os.environ["KUBBI_DATABASE_URL"] == "not-a-database-url"
