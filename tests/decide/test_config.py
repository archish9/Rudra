import pytest

from rudra.config import ConfigError
from rudra.config.layers import _reset_deprecation_warnings
from rudra.config.loader import build_config


@pytest.fixture(autouse=True)
def _hermetic_user_layer(tmp_path, monkeypatch):
    """No developer's own ~/.config/rudra/config.toml, and every warning fresh."""
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
    _reset_deprecation_warnings()
    yield
    _reset_deprecation_warnings()


def _write(tmp_path, body):
    d = tmp_path / ".rudra"
    d.mkdir()
    (d / "config.toml").write_text(body)
    return tmp_path


def _write_user(tmp_path, body):
    d = tmp_path / "xdg" / "rudra"
    d.mkdir(parents=True)
    (d / "config.toml").write_text(body)


def test_decide_defaults(tmp_path):
    d = build_config(tmp_path).decide
    assert d.enabled is True
    assert d.backend == "auto"
    assert d.mlx_repo == "convaiinnovations/laya"
    assert d.torch_model == "convaiinnovations/laya"
    assert d.device == "auto"
    assert d.auto_fit is True
    assert d.calibration_dir is None


def test_decide_user_override(tmp_path):
    root = _write(
        tmp_path,
        '[decide]\nbackend = "torch"\ndevice = "cpu"\ntorch_model = "/models/yukti-rudra"\n',
    )
    d = build_config(root).decide
    assert (d.backend, d.device, d.torch_model) == ("torch", "cpu", "/models/yukti-rudra")


def test_auto_fit_can_be_switched_off(tmp_path):
    # OPEN-282: the documented switch was an unknown key, so setting it was fatal.
    root = _write(tmp_path, "[decide]\nauto_fit = false\n")
    assert build_config(root).decide.auto_fit is False


def test_unknown_decide_key_suggests_nearest(tmp_path):
    root = _write(tmp_path, "[decide]\nenabledd = true\n")
    with pytest.raises(ConfigError, match="Did you mean 'enabled'"):
        build_config(root)


def test_unknown_section_still_fatal(tmp_path):
    root = _write(tmp_path, "[decid]\nenabled = true\n")
    with pytest.raises(ConfigError, match="Did you mean 'decide'"):
        build_config(root)


# --- the old spellings (OPEN-281): `onnx_model` and `backend = "onnx"` ------


def test_onnx_model_is_the_old_spelling_of_torch_model(tmp_path):
    root = _write(tmp_path, '[decide]\nonnx_model = "org/old"\n')
    with pytest.warns(FutureWarning, match="onnx_model"):
        cfg = build_config(root)
    assert cfg.decide.torch_model == "org/old"
    assert cfg.provenance["decide.torch_model"] == "project"
    assert "decide.onnx_model" not in cfg.provenance


def test_both_spellings_in_one_file_is_an_error(tmp_path):
    root = _write(tmp_path, '[decide]\nonnx_model = "a"\ntorch_model = "b"\n')
    # Not the unknown-key error, which also names both keys ("Did you mean").
    with pytest.raises(ConfigError, match="old spelling") as err:
        build_config(root)
    assert "onnx_model" in str(err.value) and "torch_model" in str(err.value)
    assert str(root / ".rudra" / "config.toml") in str(err.value)


def test_a_later_layers_old_spelling_still_beats_an_earlier_layers_new_one(tmp_path):
    # Precedence stays in deep_merge: the old key is renamed inside its own
    # layer, before the merge, so the project file still overrides the user file.
    _write_user(tmp_path, '[decide]\ntorch_model = "user/m"\n')
    root = _write(tmp_path, '[decide]\nonnx_model = "project/m"\n')
    with pytest.warns(FutureWarning):
        cfg = build_config(root)
    assert cfg.decide.torch_model == "project/m"
    assert cfg.provenance["decide.torch_model"] == "project"


def test_an_earlier_layers_old_spelling_loses_to_a_later_layers_new_one(tmp_path):
    _write_user(tmp_path, '[decide]\nonnx_model = "user/m"\n')
    root = _write(tmp_path, '[decide]\ntorch_model = "project/m"\n')
    with pytest.warns(FutureWarning):
        cfg = build_config(root)
    assert cfg.decide.torch_model == "project/m"


def test_backend_onnx_is_the_old_name_of_torch(tmp_path):
    root = _write(tmp_path, '[decide]\nbackend = "onnx"\n')
    with pytest.warns(FutureWarning, match="onnx"):
        cfg = build_config(root)
    assert cfg.decide.backend == "torch"
