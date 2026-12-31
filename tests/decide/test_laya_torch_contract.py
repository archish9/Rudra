"""The real laya API the torch backend and the fit call (OPEN-281, OPEN-283).

Every other decide test stubs laya. A stub is only as good as its shape: the
one test_backends.py used gave `laya` an `onnx_agent` attribute that laya 0.6.0
does not have, so `_load_onnx` failed on every Linux run while its tests passed. These
check the installed package itself, and skip where it is not installed (the
MLX build, `laya-mlx`, imports as `laya_mlx`, not `laya`). No weights are
loaded.
"""

import inspect

import pytest

laya = pytest.importorskip("laya")

pytestmark = pytest.mark.real_laya


def test_laya_load_takes_a_model_and_a_device():
    params = inspect.signature(laya.load).parameters
    assert "model_id_or_path" in params
    assert "device" in params


def test_laya_decide_returns_values_and_takes_the_gate_arguments():
    params = inspect.signature(laya.decide).parameters
    for name in ("questions", "return_details", "min_confidence"):
        assert name in params


def test_the_torch_agent_has_what_the_backend_and_the_fit_call():
    for name in ("predict", "load_calibration", "fit_temperatures", "save_calibration"):
        assert callable(getattr(laya.Agent, name, None)), name


def test_laya_calibrate_has_what_the_fit_calls():
    import laya.calibrate as calibrate

    assert callable(calibrate.records_from_labeled)
    assert callable(calibrate.fit_abstention_thresholds)
