import json
from pathlib import Path
import pytest
from fastapi.testclient import TestClient

from main import app

MANIFEST_PATH = Path(__file__).resolve().parent / "model_exports" / "manifest.json"
MANIFEST = json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))
EXPORTED_MODEL_IDS = list(MANIFEST["exported_models"].keys())
METRICS_BY_MODEL = {row["model"]: row for row in MANIFEST.get("metrics_table", [])}


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


def _expected_default_model() -> str:
    for preferred in ("pruned_stacking", "pruned_voting", "voting"):
        if preferred in EXPORTED_MODEL_IDS:
            return preferred
    return EXPORTED_MODEL_IDS[0]


def test_root(client):
    response = client.get("/")
    assert response.status_code == 200
    data = response.json()
    assert data["default_model"] == _expected_default_model()


def test_health(client):
    response = client.get("/health")
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "healthy"
    assert data["model_loaded"] is True
    assert data["models_loaded"] == len(EXPORTED_MODEL_IDS)
    assert set(data["available_models"]) == set(EXPORTED_MODEL_IDS)
    assert data["default_model"] == _expected_default_model()


def test_list_models_matches_manifest(client):
    response = client.get("/models")
    assert response.status_code == 200
    data = response.json()
    assert data["default_model"] == _expected_default_model()
    assert data["features"] == MANIFEST["features"]
    assert data["target_polarity"] == MANIFEST["target_polarity"]

    models = {m["id"]: m for m in data["models"]}
    assert set(models.keys()) == set(EXPORTED_MODEL_IDS)

    expected_metric_keys = {
        "cv_auc",
        "cv_acc",
        "cv_roc_acc",
        "test_auc",
        "test_acc",
        "test_f1",
        "test_prec",
        "test_rec",
    }
    for mid, spec in MANIFEST["exported_models"].items():
        m = models[mid]
        assert m["type"] == spec["type"]
        assert m["classes"] == spec["classes"]
        assert set(m["metrics"].keys()) == expected_metric_keys
        if mid in METRICS_BY_MODEL:
            row = METRICS_BY_MODEL[mid]
            for key in expected_metric_keys:
                assert m["metrics"][key] == pytest.approx(row[key])


def test_predict_default_model(client):
    presets = client.get("/presets").json()
    low_res = client.post("/predict", json=presets["healthy_profile"]["data"])
    high_res = client.post("/predict", json=presets["high_risk_profile"]["data"])

    assert low_res.status_code == 200
    assert high_res.status_code == 200

    low_data = low_res.json()
    high_data = high_res.json()

    assert low_data["model_id"] == _expected_default_model()
    assert low_data["model_type"] == MANIFEST["exported_models"][_expected_default_model()]["type"]
    assert low_data["prediction"] == 0
    assert low_data["probability_of_disease"] < high_data["probability_of_disease"]
    assert high_data["prediction"] == 1
    assert high_data["risk_level"] == "High"


@pytest.mark.parametrize("model_id", EXPORTED_MODEL_IDS)
def test_predict_risk_profiles_non_inverted_all_models(client, model_id):
    presets = client.get("/presets").json()

    low = client.post("/predict", json={**presets["healthy_profile"]["data"], "model_id": model_id})
    mod = client.post("/predict", json={**presets["moderate_risk"]["data"], "model_id": model_id})
    high = client.post("/predict", json={**presets["high_risk_profile"]["data"], "model_id": model_id})

    assert low.status_code == 200
    assert mod.status_code == 200
    assert high.status_code == 200

    ld, md, hd = low.json(), mod.json(), high.json()
    for d in (ld, md, hd):
        assert d["model_id"] == model_id
        assert d["model_type"] == MANIFEST["exported_models"][model_id]["type"]
        assert d["probability_percentage"] == pytest.approx(
            round(d["probability_of_disease"] * 100, 1), abs=0.1
        )
        assert "metrics" in d

    assert ld["prediction"] == 0
    assert hd["prediction"] == 1
    assert ld["probability_of_disease"] < md["probability_of_disease"] < hd["probability_of_disease"]


def test_predict_legacy_aliases(client):
    presets = client.get("/presets").json()
    payload = presets["healthy_profile"]["data"]

    rf_alias = client.post("/predict", json={**payload, "model_id": "random_forest"})
    assert rf_alias.status_code == 200
    assert rf_alias.json()["model_id"] == "rf"

    logreg_alias = client.post("/predict", json={**payload, "model_id": "logreg"})
    assert logreg_alias.status_code == 200
    assert logreg_alias.json()["model_id"] in EXPORTED_MODEL_IDS

    svc_alias = client.post("/predict", json={**payload, "model_id": "svc"})
    assert svc_alias.status_code == 200
    assert svc_alias.json()["model_id"] in EXPORTED_MODEL_IDS


def test_predict_unknown_model_returns_available_models(client):
    presets = client.get("/presets").json()
    response = client.post(
        "/predict",
        json={**presets["healthy_profile"]["data"], "model_id": "nonexistent_model"},
    )
    assert response.status_code in (400, 404)
    body = response.json()
    assert "available_models" in body
    assert set(body["available_models"]) == set(EXPORTED_MODEL_IDS)


def test_compare_all_and_subset(client):
    presets = client.get("/presets").json()
    res_all = client.post("/compare", json=presets["high_risk_profile"]["data"])
    assert res_all.status_code == 200
    data_all = res_all.json()
    assert data_all["default_model"] == _expected_default_model()
    assert data_all["models_compared"] == len(EXPORTED_MODEL_IDS)
    assert {r["model_id"] for r in data_all["results"]} == set(EXPORTED_MODEL_IDS)

    res_sub = client.post(
        "/compare",
        json={**presets["moderate_risk"]["data"], "model_ids": ["adaboost", "voting", "pruned_voting"]},
    )
    assert res_sub.status_code == 200
    assert [r["model_id"] for r in res_sub.json()["results"]] == [
        "adaboost",
        "voting",
        "pruned_voting",
    ]
    res_bad = client.post(
        "/compare",
        json={**presets["moderate_risk"]["data"], "model_ids": ["adaboost", "bad_model"]},
    )
    assert res_bad.status_code in (400, 404)
    assert set(res_bad.json()["available_models"]) == set(EXPORTED_MODEL_IDS)
