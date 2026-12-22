import logging

from recipes import config, server


def settings_with(tmp_path, asset_dir):
    p = tmp_path / "recipes.toml"
    p.write_text(f'[storage]\nasset_dir = "{asset_dir}"\n')
    p.chmod(0o600)
    return config.load(p)


def test_asset_dir_present(tmp_path, caplog):
    (tmp_path / "assets").mkdir()
    with caplog.at_level(logging.INFO, logger="recipes.server"):
        assert server.check_asset_dir(settings_with(tmp_path, tmp_path / "assets"))
    assert f"asset_dir: {tmp_path / 'assets'}" in caplog.text
    assert not [r for r in caplog.records if r.levelno >= logging.WARNING]


def test_asset_dir_missing_warns(tmp_path, caplog):
    with caplog.at_level(logging.INFO, logger="recipes.server"):
        assert not server.check_asset_dir(settings_with(tmp_path, tmp_path / "nowhere"))
    warnings = [r.getMessage() for r in caplog.records if r.levelno == logging.WARNING]
    assert len(warnings) == 1 and "does not exist" in warnings[0] and "restart" in warnings[0]


def test_asset_dir_unreadable_warns(tmp_path, caplog, monkeypatch):
    (tmp_path / "assets").mkdir()
    monkeypatch.setattr(server.os, "access", lambda *a: False)
    with caplog.at_level(logging.INFO, logger="recipes.server"):
        assert not server.check_asset_dir(settings_with(tmp_path, tmp_path / "assets"))
    assert "not readable" in caplog.text
