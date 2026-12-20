import json
import logging
import os
import sys
import warnings
from pathlib import Path
from typing import Dict, Any, List, Optional, Tuple

logger = logging.getLogger("cardioscan.model_service")

import joblib
import pandas as pd
from sklearn.linear_model import RidgeClassifier

# Suppress cross-version unpickle warnings for sklearn 1.7.2 -> 1.9.x artifacts
try:
    import sklearn._loss._loss as _sk_cy_loss  # type: ignore

    sys.modules.setdefault("_loss", _sk_cy_loss)
except Exception:
    pass

CURRENT_DIR = Path(__file__).resolve().parent

DEFAULT_MODEL_PREFERENCE = ("pruned_stacking", "pruned_voting", "voting")
DISEASE_CLASS_LABEL = 1  # manifest target_polarity: 1 = Heart Disease / Ischemic Risk, 0 = Healthy
DISEASE_THRESHOLD = 0.5

# Bidirectional canonical/alias normalization between manifest.json and API callers
MODEL_ID_ALIASES: Dict[str, Tuple[str, ...]] = {
    "logreg": ("log", "logistic_regression"),
    "log": ("logreg", "logistic_regression"),
    "logistic_regression": ("logreg", "log"),
    "svc": ("svm",),
    "svm": ("svc",),
    "random_forest": ("rf",),
    "rf": ("random_forest",),
}

LEGACY_ALIASES: Dict[str, Tuple[str, ...]] = {
    "random_forest": ("rf",),
    "logreg": ("pruned_voting", "voting"),
    "logistic_regression": ("pruned_voting", "voting"),
    "svc": ("voting", "pruned_voting"),
    "svm": ("voting", "pruned_voting"),
}

MODEL_DISPLAY_INFO: Dict[str, Dict[str, str]] = {
    "adaboost": {
        "label": "AdaBoost Classifier",
        "description": "Boosted decision stump ensemble achieving the highest individual CV ROC-AUC",
    },
    "complement_nb": {
        "label": "Complement Naive Bayes",
        "description": "Balanced probabilistic Naive Bayes classifier tuned with MinMaxScaler",
    },
    "bernoulli_nb": {
        "label": "Bernoulli Naive Bayes",
        "description": "Binary-feature probabilistic classifier with strong test-set discrimination",
    },
    "extra_trees": {
        "label": "Extra Trees Classifier",
        "description": "Extremely randomized tree ensemble capturing non-linear clinical interactions",
    },
    "rf": {
        "label": "Random Forest Classifier",
        "description": "Bagged decision forest balancing variance and non-linear feature splits",
    },
    "voting": {
        "label": "Soft Voting Ensemble (All 20)",
        "description": "Broad soft-voting ensemble combining 20 diverse classifiers for stable probability averaging",
    },
    "pruned_voting": {
        "label": "Pruned Soft Voting Ensemble",
        "description": "Streamlined soft-voting ensemble combining Logistic Regression, AdaBoost, Extra Trees, and Random Forest",
    },
    "pruned_stacking": {
        "label": "Pruned Stacking Ensemble",
        "description": "Stacked meta-classifier built on pruned high-performing base learners",
    },
}

DEFAULT_FEATURES = [
    "age",
    "sex",
    "chest_pain_type",
    "resting_blood_pressure",
    "cholestoral",
    "fasting_blood_sugar",
    "rest_ecg",
    "Max_heart_rate",
    "exercise_induced_angina",
    "oldpeak",
    "slope",
    "vessels_colored_by_flourosopy",
    "thalassemia",
]

METRIC_KEYS = (
    "cv_auc",
    "cv_acc",
    "cv_roc_acc",
    "test_auc",
    "test_acc",
    "test_f1",
    "test_prec",
    "test_rec",
    "test_roc_acc",
)

_models: Dict[str, Any] = {}
_model_metadata: Dict[str, Dict[str, Any]] = {}
_manifest: Dict[str, Any] = {}
_model_exports_dir: Optional[Path] = None


class UnknownModelError(ValueError):
    """Raised when a requested model_id is not registered."""

    def __init__(self, model_id: Any, available_models: List[str]):
        self.model_id = model_id
        self.available_models = available_models
        valid_ids = ", ".join(available_models)
        super().__init__(
            f"Unknown model_id '{model_id}'. Available models: {valid_ids}"
        )


def resolve_model_exports_dir() -> Path:
    """Resolve model_exports directory cleanly via env var or workspace layout."""
    env_dir = os.getenv("MODEL_EXPORTS_DIR")
    candidates: List[Path] = []
    if env_dir:
        candidates.append(Path(env_dir).expanduser())
    candidates.extend(
        [
            CURRENT_DIR / "model_exports",
            CURRENT_DIR.parent / "model_exports",
            CURRENT_DIR.parent.parent / "ML" / "model_exports",
        ]
    )

    for candidate in candidates:
        if (candidate / "manifest.json").exists():
            return candidate.resolve()

    raise FileNotFoundError(
        "Could not locate model_exports/manifest.json. Checked: "
        + ", ".join(str(c) for c in candidates)
    )


def _humanize_model_id(model_id: str) -> str:
    return model_id.replace("_", " ").title()


def _extract_metrics(row: Optional[Dict[str, Any]]) -> Dict[str, Optional[float]]:
    metrics: Dict[str, Optional[float]] = {}
    for key in METRIC_KEYS:
        val = row.get(key) if row else None
        metrics[key] = round(float(val), 4) if val is not None else None
    return metrics


def _patch_sklearn_compat(obj: Any) -> None:
    """Restore attributes missing when unpickling sklearn 1.7.2 estimators under 1.9.x."""
    if isinstance(obj, RidgeClassifier) and not hasattr(obj, "classes_"):
        lb = getattr(obj, "_label_binarizer", None)
        if lb is not None and hasattr(lb, "classes_"):
            obj.classes_ = lb.classes_
    if hasattr(obj, "calibrated_classifiers_"):
        for cc in obj.calibrated_classifiers_:
            if hasattr(cc, "estimator"):
                _patch_sklearn_compat(cc.estimator)
    if hasattr(obj, "estimators_"):
        estimators = obj.estimators_
        if isinstance(estimators, (list, tuple)):
            for est in estimators:
                _patch_sklearn_compat(est)
    if hasattr(obj, "steps"):
        for _, step in obj.steps:
            _patch_sklearn_compat(step)
    if hasattr(obj, "final_estimator_"):
        _patch_sklearn_compat(obj.final_estimator_)


def _load_manifest() -> Tuple[Path, Dict[str, Any]]:
    exports_dir = resolve_model_exports_dir()
    manifest_path = exports_dir / "manifest.json"
    with manifest_path.open("r", encoding="utf-8") as f:
        manifest = json.load(f)
    return exports_dir, manifest


def _resolve_artifact_path(exports_dir: Path, file_entry: str) -> Path:
    entry_path = Path(file_entry)
    candidates = [
        exports_dir / entry_path.name,
        exports_dir.parent / entry_path,
        exports_dir / entry_path,
    ]
    for candidate in candidates:
        if candidate.exists():
            return candidate
    raise FileNotFoundError(
        f"Model artifact '{file_entry}' not found under {exports_dir}"
    )


def _lookup_manifest_metrics_row(
    model_id: str,
    entry: Dict[str, Any],
    metrics_by_model: Dict[str, Dict[str, Any]],
) -> Optional[Dict[str, Any]]:
    """Find manifest metrics row for model_id using bidirectional alias normalization."""
    lower_id = model_id.strip().lower()
    if model_id in metrics_by_model:
        return metrics_by_model[model_id]
    if lower_id in metrics_by_model:
        return metrics_by_model[lower_id]

    for alias in MODEL_ID_ALIASES.get(lower_id, ()):
        if alias in metrics_by_model:
            return metrics_by_model[alias]

    if isinstance(entry.get("metrics"), dict):
        return entry["metrics"]

    if any(k in entry for k in METRIC_KEYS):
        return entry

    return None


def _build_metadata_from_manifest(
    exports_dir: Path, manifest: Dict[str, Any]
) -> Dict[str, Dict[str, Any]]:
    exported = manifest.get("exported_models", {})
    metrics_rows = manifest.get("metrics_table", [])
    metrics_by_model: Dict[str, Dict[str, Any]] = {}
    for row in metrics_rows:
        if isinstance(row, dict) and "model" in row:
            raw_name = str(row["model"]).strip()
            metrics_by_model[raw_name] = row
            metrics_by_model[raw_name.lower()] = row

    metadata: Dict[str, Dict[str, Any]] = {}
    for model_id, entry in exported.items():
        display = MODEL_DISPLAY_INFO.get(model_id, {})
        artifact_path = _resolve_artifact_path(exports_dir, entry["file"])
        metrics_row = _lookup_manifest_metrics_row(model_id, entry, metrics_by_model)
        if metrics_row is None:
            logger.warning(
                "Model '%s' is missing manifest metrics in %s; returning null metrics instead of falling back to another model.",
                model_id,
                exports_dir / "manifest.json",
            )
        metrics = _extract_metrics(metrics_row)
        model_type = entry.get("type", "individual")
        classes = [int(c) for c in entry.get("classes", [0, 1])]

        metadata[model_id] = {
            "id": model_id,
            "model_id": model_id,
            "label": display.get("label", _humanize_model_id(model_id)),
            "name": display.get("label", _humanize_model_id(model_id)),
            "type": model_type,
            "classes": classes,
            "file": entry["file"],
            "artifact_path": str(artifact_path),
            "positive_class_meaning": entry.get(
                "positive_class_meaning", "1 = Heart Disease / Ischemic Risk, 0 = Healthy"
            ),
            "description": display.get(
                "description",
                f"Exported {model_type} Scikit-learn pipeline ({model_id})",
            ),
            "metrics": metrics,
        }
    return metadata


def load_all_models(force_reload: bool = False) -> Dict[str, Any]:
    """Load manifest.json and all exported .joblib pipelines into memory once."""
    global _models, _model_metadata, _manifest, _model_exports_dir
    if _models and not force_reload:
        return _models

    exports_dir, manifest = _load_manifest()
    metadata = _build_metadata_from_manifest(exports_dir, manifest)

    loaded: Dict[str, Any] = {}
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        for model_id, info in metadata.items():
            pipe = joblib.load(info["artifact_path"])
            _patch_sklearn_compat(pipe)
            if hasattr(pipe, "classes_"):
                info["classes"] = [int(c) for c in list(pipe.classes_)]
            loaded[model_id] = pipe

    _model_exports_dir = exports_dir
    _manifest = manifest
    _model_metadata = metadata
    _models = loaded
    return _models


def get_manifest_features() -> List[str]:
    global _manifest, _model_exports_dir
    if not _manifest:
        _model_exports_dir, _manifest = _load_manifest()
    return list(_manifest.get("features", DEFAULT_FEATURES))


def get_target_polarity() -> Dict[str, str]:
    global _manifest, _model_exports_dir
    if not _manifest:
        _model_exports_dir, _manifest = _load_manifest()
    return dict(
        _manifest.get(
            "target_polarity",
            {"0": "Healthy", "1": "Heart Disease / Ischemic Risk"},
        )
    )


def get_model_exports_dir() -> Optional[str]:
    if _model_exports_dir is None:
        return None
    return str(_model_exports_dir)


def get_available_model_ids() -> List[str]:
    if not _model_metadata:
        load_all_models()
    return list(_model_metadata.keys())


def get_default_model_id() -> str:
    available = get_available_model_ids()
    for preferred in DEFAULT_MODEL_PREFERENCE:
        if preferred in available:
            return preferred
    if available:
        return available[0]
    raise RuntimeError("No models are registered in model_exports/manifest.json")


def resolve_model_id(requested_id: Optional[str]) -> str:
    """Resolve requested model ID (including legacy aliases) or raise UnknownModelError."""
    if not _model_metadata:
        load_all_models()

    if requested_id is None or (isinstance(requested_id, str) and not requested_id.strip()):
        return get_default_model_id()

    if not isinstance(requested_id, str):
        raise UnknownModelError(requested_id, list(_model_metadata.keys()))

    normalized = requested_id.strip()
    if normalized in _model_metadata:
        return normalized

    lower = normalized.lower()
    if lower in _model_metadata:
        return lower

    for alias in MODEL_ID_ALIASES.get(lower, ()):
        if alias in _model_metadata:
            return alias

    if lower in LEGACY_ALIASES:
        for target in LEGACY_ALIASES[lower]:
            if target in _model_metadata:
                return target

    raise UnknownModelError(requested_id, list(_model_metadata.keys()))


def get_available_models() -> List[Dict[str, Any]]:
    """Return public metadata list for all registered models."""
    if not _model_metadata:
        load_all_models()

    public_models: List[Dict[str, Any]] = []
    for info in _model_metadata.values():
        public_models.append(
            {
                "id": info["id"],
                "model_id": info["model_id"],
                "label": info["label"],
                "name": info["name"],
                "type": info["type"],
                "classes": info["classes"],
                "description": info["description"],
                "metrics": info["metrics"],
            }
        )
    return public_models


def get_model(model_id: Optional[str] = None) -> Tuple[str, Any]:
    """Retrieve a loaded Pipeline and its resolved canonical ID."""
    resolved_id = resolve_model_id(model_id)
    if resolved_id not in _models:
        load_all_models()
    return resolved_id, _models[resolved_id]


def normalize_input(data: Dict[str, Any]) -> pd.DataFrame:
    """Validate, normalize, and construct the single-row DataFrame ordered by manifest features."""
    age = float(data.get("age", 50))

    sex_raw = str(data.get("sex", "")).strip().lower()
    if sex_raw in ["1", "male", "m", "true"]:
        sex = "Male"
    elif sex_raw in ["0", "female", "f", "false"]:
        sex = "Female"
    else:
        sex = "Male" if "mal" in sex_raw and "fe" not in sex_raw else "Female"

    cp_raw = str(data.get("chest_pain_type", "")).strip().lower()
    if "asymptomatic" in cp_raw or cp_raw == "3":
        cp = "Asymptomatic"
    elif "atypical" in cp_raw or cp_raw == "1":
        cp = "Atypical angina"
    elif "non-anginal" in cp_raw or "non anginal" in cp_raw or cp_raw == "2":
        cp = "Non-anginal pain"
    elif "typical" in cp_raw or cp_raw == "0":
        cp = "Typical angina"
    else:
        cp = "Typical angina"

    trestbps = float(data.get("resting_blood_pressure", 120))
    chol = float(data.get("cholestoral", 200))

    fbs_raw = str(data.get("fasting_blood_sugar", "")).strip().lower()
    if "greater" in fbs_raw or ">" in fbs_raw or fbs_raw in ["1", "true", "yes"]:
        fbs = "Greater than 120 mg/ml"
    else:
        fbs = "Lower than 120 mg/ml"

    ecg_raw = str(data.get("rest_ecg", "")).strip().lower()
    if "hypertrophy" in ecg_raw or "lvh" in ecg_raw or ecg_raw == "2":
        ecg = "Left ventricular hypertrophy"
    elif "st-t" in ecg_raw or "abnormality" in ecg_raw or ecg_raw == "1":
        ecg = "ST-T wave abnormality"
    else:
        ecg = "Normal"

    thalach = float(data.get("Max_heart_rate", 150))

    exang_raw = str(data.get("exercise_induced_angina", "")).strip().lower()
    if exang_raw in ["1", "yes", "y", "true"]:
        exang = "Yes"
    else:
        exang = "No"

    oldpeak = float(data.get("oldpeak", 0.0))

    slope_raw = str(data.get("slope", "")).strip().lower()
    if "down" in slope_raw or slope_raw == "2":
        slope = "Downsloping"
    elif "flat" in slope_raw or slope_raw == "1":
        slope = "Flat"
    elif "up" in slope_raw or slope_raw == "0":
        slope = "Upsloping"
    else:
        slope = "Flat"

    ca_raw = str(data.get("vessels_colored_by_flourosopy", "")).strip().lower()
    ca_map = {
        "0": "Zero", "zero": "Zero",
        "1": "One", "one": "One",
        "2": "Two", "two": "Two",
        "3": "Three", "three": "Three",
        "4": "Four", "four": "Four",
    }
    ca = ca_map.get(ca_raw, "Zero")

    thal_raw = str(data.get("thalassemia", "")).strip().lower()
    if "fixed" in thal_raw or thal_raw == "2":
        thal = "Fixed Defect"
    elif "revers" in thal_raw or thal_raw == "3":
        thal = "Reversable Defect"
    elif "norm" in thal_raw or thal_raw == "1":
        thal = "Normal"
    elif thal_raw in ["0", "no", "none"] or "no defect" in thal_raw:
        thal = "No"
    else:
        thal = "Normal"

    row = {
        "age": age,
        "sex": sex,
        "chest_pain_type": cp,
        "resting_blood_pressure": trestbps,
        "cholestoral": chol,
        "fasting_blood_sugar": fbs,
        "rest_ecg": ecg,
        "Max_heart_rate": thalach,
        "exercise_induced_angina": exang,
        "oldpeak": oldpeak,
        "slope": slope,
        "vessels_colored_by_flourosopy": ca,
        "thalassemia": thal,
    }

    features = get_manifest_features()
    return pd.DataFrame([row])[features]


def generate_insights(df: pd.DataFrame, probability: float) -> Tuple[str, List[str]]:
    factors = []
    row = df.iloc[0]

    if row["thalassemia"] == "Reversable Defect":
        factors.append("Reversible myocardial perfusion defect identified during thalassemia evaluation.")
    if row["oldpeak"] >= 2.0:
        factors.append(f"Significant exercise-induced ST depression ({row['oldpeak']} mm).")
    elif row["oldpeak"] >= 1.0:
        factors.append(f"Moderate ST depression ({row['oldpeak']} mm) observed on stress testing.")
    if row["exercise_induced_angina"] == "Yes":
        factors.append("Presence of exercise-induced angina symptoms.")
    if row["vessels_colored_by_flourosopy"] in ["One", "Two", "Three", "Four"]:
        factors.append(f"Fluoroscopy indicates {row['vessels_colored_by_flourosopy'].lower()} major vessel(s) colored.")
    if row["cholestoral"] >= 240:
        factors.append(f"Elevated total serum cholesterol ({int(row['cholestoral'])} mg/dl).")
    if row["resting_blood_pressure"] >= 140:
        factors.append(f"Stage 2 hypertension / elevated resting BP ({int(row['resting_blood_pressure'])} mmHg).")
    if row["Max_heart_rate"] < 120 and row["age"] < 65:
        factors.append(f"Lower than expected maximum heart rate ({int(row['Max_heart_rate'])} bpm).")

    if not factors:
        if probability >= 0.5:
            factors.append("Aggregate cardiovascular marker profile indicates elevated statistical risk.")
        else:
            factors.append("Resting blood pressure and serum cholesterol within favorable ranges.")
            factors.append("Normal cardiac perfusion and baseline electrocardiogram metrics.")

    if probability >= 0.7:
        summary = "High clinical probability of coronary artery disease detected. Immediate comprehensive cardiology follow-up is recommended."
    elif probability >= 0.5:
        summary = "Elevated risk profile detected. Further non-invasive diagnostic testing and lifestyle modification recommended."
    elif probability >= 0.3:
        summary = "Borderline / moderate risk detected. Routine clinical monitoring and preventive heart health practices advised."
    else:
        summary = "Healthy cardiovascular profile. The machine learning pipeline indicates low likelihood of coronary heart disease."

    return summary, factors


def _predict_with_pipeline(
    resolved_id: str, pipeline: Any, df: pd.DataFrame
) -> Dict[str, Any]:
    model_info = _model_metadata[resolved_id]
    metrics = model_info["metrics"]
    if not any(v is not None for v in metrics.values()):
        logger.warning(
            "Prediction for model '%s' has no manifest metrics; returning null metrics.",
            resolved_id,
        )

    proba_row = pipeline.predict_proba(df)[0]
    classes = [int(c) for c in list(getattr(pipeline, "classes_", [0, 1]))]
    if DISEASE_CLASS_LABEL not in classes:
        raise RuntimeError(
            f"Model '{resolved_id}' does not expose positive class {DISEASE_CLASS_LABEL} in classes_={classes}"
        )
    disease_idx = classes.index(DISEASE_CLASS_LABEL)
    prob_disease = float(proba_row[disease_idx])

    pred = 1 if prob_disease >= DISEASE_THRESHOLD else 0
    prob_rounded = round(prob_disease, 4)
    prob_pct = round(prob_rounded * 100, 1)

    if prob_disease >= 0.65:
        risk_level = "High"
    elif prob_disease >= 0.40:
        risk_level = "Moderate"
    else:
        risk_level = "Low"

    status = "Heart Disease Risk" if pred == 1 else "Healthy"
    summary, contributing_factors = generate_insights(df, prob_disease)

    return {
        "model_id": resolved_id,
        "model_name": model_info["label"],
        "model_type": model_info["type"],
        "classes": classes,
        "prediction": pred,
        "status": status,
        "probability": prob_rounded,
        "probability_of_disease": prob_rounded,
        "probability_percentage": prob_pct,
        "healthy_probability_percentage": round((1.0 - prob_disease) * 100, 1),
        "risk_level": risk_level,
        "metrics": model_info["metrics"],
        "summary": summary,
        "contributing_factors": contributing_factors,
        "normalized_features": df.to_dict(orient="records")[0],
    }


def predict_heart_disease(
    data: Dict[str, Any], model_id: Optional[str] = None
) -> Dict[str, Any]:
    resolved_id, pipeline = get_model(model_id)
    df = normalize_input(data)
    return _predict_with_pipeline(resolved_id, pipeline, df)


def compare_models(
    data: Dict[str, Any], model_ids: Optional[List[str]] = None
) -> Dict[str, Any]:
    """Run multiple (or all) exported pipelines on the exact same normalized patient row."""
    if not _model_metadata:
        load_all_models()

    if model_ids:
        target_ids: List[str] = []
        seen = set()
        for mid in model_ids:
            resolved = resolve_model_id(mid)
            if resolved not in seen:
                seen.add(resolved)
                target_ids.append(resolved)
    else:
        target_ids = list(_model_metadata.keys())

    df = normalize_input(data)
    results = [
        _predict_with_pipeline(mid, _models[mid], df)
        for mid in target_ids
    ]

    return {
        "default_model": get_default_model_id(),
        "models_compared": len(results),
        "normalized_features": df.to_dict(orient="records")[0],
        "results": results,
    }
