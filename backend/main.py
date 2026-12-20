from contextlib import asynccontextmanager
from typing import Any, Dict, List, Optional

from fastapi import FastAPI, HTTPException, Response
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
import uvicorn

from model_service import (
    UnknownModelError,
    compare_models,
    get_available_models,
    get_default_model_id,
    get_manifest_features,
    get_model_exports_dir,
    get_target_polarity,
    load_all_models,
    predict_heart_disease,
)


@asynccontextmanager
async def lifespan(app: FastAPI):
    try:
        models = load_all_models()
        print(
            f"[INFO] Loaded {len(models)} CardioScan models from {get_model_exports_dir()}: "
            f"{list(models.keys())} (default: {get_default_model_id()})"
        )
    except Exception as e:
        print(f"[WARN] Failed to load models at startup: {e}")
    yield


app = FastAPI(
    title="CardioScan Heart Disease Prediction API",
    description="Multi-model ML prediction service serving exported Scikit-learn Pipelines from model_exports/manifest.json",
    version="3.0.0",
    lifespan=lifespan,
    root_path="/api",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


class HeartDiseaseInput(BaseModel):
    age: float = Field(52.0, ge=18, le=120, description="Patient age in years")
    sex: Any = Field("Male", description="Biological sex ('Male', 'Female', 1, 0)")
    chest_pain_type: Any = Field("Typical angina", description="Chest pain type")
    resting_blood_pressure: float = Field(125.0, ge=60, le=250, description="Resting blood pressure in mm Hg")
    cholestoral: float = Field(212.0, ge=80, le=600, description="Serum cholestoral in mg/dl")
    fasting_blood_sugar: Any = Field("Lower than 120 mg/ml", description="Fasting blood sugar > 120 mg/dl")
    rest_ecg: Any = Field("Normal", description="Resting electrocardiographic results")
    Max_heart_rate: float = Field(168.0, ge=60, le=240, description="Maximum heart rate achieved (bpm)")
    exercise_induced_angina: Any = Field("No", description="Exercise induced angina")
    oldpeak: float = Field(1.0, ge=0.0, le=8.0, description="ST depression induced by exercise relative to rest")
    slope: Any = Field("Flat", description="Slope of the peak exercise ST segment")
    vessels_colored_by_flourosopy: Any = Field("Zero", description="Major vessels colored by fluoroscopy ('Zero' to 'Four')")
    thalassemia: Any = Field("Normal", description="Thalassemia status")
    model_id: Optional[str] = Field(
        default=None,
        description="Registered ML model identifier (defaults to manifest preferred model)",
    )


class CompareInput(HeartDiseaseInput):
    model_ids: Optional[List[str]] = Field(
        default=None,
        description="Optional subset of model IDs to compare; omits to compare all exported models",
    )


class ModelMetricsResponse(BaseModel):
    cv_auc: Optional[float] = None
    cv_acc: Optional[float] = None
    cv_roc_acc: Optional[float] = None
    test_auc: Optional[float] = None
    test_acc: Optional[float] = None
    test_f1: Optional[float] = None
    test_prec: Optional[float] = None
    test_rec: Optional[float] = None
    test_roc_acc: Optional[float] = None


class ModelInfoResponse(BaseModel):
    id: str
    model_id: str
    label: str
    name: str
    type: str
    classes: List[int]
    description: Optional[str] = None
    metrics: ModelMetricsResponse


class ModelsListResponse(BaseModel):
    default_model: str
    default_model_id: str
    features: List[str]
    target_polarity: Dict[str, str]
    models: List[ModelInfoResponse]


class PredictionResponse(BaseModel):
    model_id: str
    model_name: str
    model_type: str
    classes: List[int]
    prediction: int
    status: str
    probability: float
    probability_of_disease: float
    probability_percentage: float
    healthy_probability_percentage: float
    risk_level: str
    metrics: ModelMetricsResponse
    summary: str
    contributing_factors: List[str]
    normalized_features: Dict[str, Any]


class CompareResponse(BaseModel):
    default_model: str
    models_compared: int
    normalized_features: Dict[str, Any]
    results: List[PredictionResponse]


def _unknown_model_response(err: UnknownModelError) -> JSONResponse:
    return JSONResponse(
        status_code=400,
        content={
            "detail": str(err),
            "requested_model": err.model_id,
            "available_models": err.available_models,
        },
    )


@app.get("/")
def root():
    return {
        "message": "CardioScan Heart Disease Prediction API is running",
        "documentation": "/docs",
        "version": "3.0.0",
        "default_model": get_default_model_id(),
    }


@app.get("/health")
def health_check():
    try:
        models = load_all_models()
        return {
            "status": "healthy",
            "model_loaded": len(models) > 0,
            "models_loaded": len(models),
            "available_models": list(models.keys()),
            "default_model": get_default_model_id(),
            "model_exports_dir": get_model_exports_dir(),
            "pipeline_types": {k: type(v).__name__ for k, v in models.items()},
        }
    except Exception as e:
        return {
            "status": "degraded",
            "model_loaded": False,
            "models_loaded": 0,
            "error": str(e),
        }


@app.get("/models", response_model=ModelsListResponse)
def list_models(response: Response):
    """Return all exported CardioScan models, their type, classes, and CV/test metrics."""
    response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    response.headers["Pragma"] = "no-cache"
    default_model = get_default_model_id()
    return {
        "default_model": default_model,
        "default_model_id": default_model,
        "features": get_manifest_features(),
        "target_polarity": get_target_polarity(),
        "models": get_available_models(),
    }


@app.post("/predict", response_model=PredictionResponse)
def predict(payload: HeartDiseaseInput):
    """Accepts 13 clinical features and optional model_id, returning binary prediction (0 or 1) and disease probability."""
    try:
        data = payload.model_dump()
        selected_model_id = data.pop("model_id", None)
        return predict_heart_disease(data, model_id=selected_model_id)
    except UnknownModelError as e:
        return _unknown_model_response(e)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Prediction error: {str(e)}")


@app.post("/compare", response_model=CompareResponse)
def compare(payload: CompareInput):
    """Evaluate all (or a requested subset of) exported models on identical patient inputs."""
    try:
        data = payload.model_dump()
        data.pop("model_id", None)
        requested_ids = data.pop("model_ids", None)
        return compare_models(data, model_ids=requested_ids)
    except UnknownModelError as e:
        return _unknown_model_response(e)
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Comparison error: {str(e)}")


@app.get("/presets")
def get_presets():
    """Provides model-independent sample patient profiles for testing."""
    return {
        "healthy_profile": {
            "name": "Healthy Patient Profile",
            "description": "38yo female, typical angina, normal ECG, high max HR (188 bpm), zero vessels, favorable indicators",
            "data": {
                "age": 38,
                "sex": "Female",
                "chest_pain_type": "Typical angina",
                "resting_blood_pressure": 110,
                "cholestoral": 175,
                "fasting_blood_sugar": "Lower than 120 mg/ml",
                "rest_ecg": "Normal",
                "Max_heart_rate": 188,
                "exercise_induced_angina": "No",
                "oldpeak": 0.0,
                "slope": "Upsloping",
                "vessels_colored_by_flourosopy": "Zero",
                "thalassemia": "Normal",
            },
        },
        "moderate_risk": {
            "name": "Moderate Risk Profile",
            "description": "55yo male, atypical angina, ST-T abnormality, mild oldpeak, 1 vessel",
            "data": {
                "age": 55,
                "sex": "Male",
                "chest_pain_type": "Atypical angina",
                "resting_blood_pressure": 135,
                "cholestoral": 230,
                "fasting_blood_sugar": "Lower than 120 mg/ml",
                "rest_ecg": "ST-T wave abnormality",
                "Max_heart_rate": 145,
                "exercise_induced_angina": "No",
                "oldpeak": 1.2,
                "slope": "Flat",
                "vessels_colored_by_flourosopy": "One",
                "thalassemia": "Normal",
            },
        },
        "high_risk_profile": {
            "name": "High Risk Patient Profile",
            "description": "62yo male, asymptomatic, high BP, elevated fasting sugar, reversable defect, 3 vessels",
            "data": {
                "age": 62,
                "sex": "Male",
                "chest_pain_type": "Asymptomatic",
                "resting_blood_pressure": 150,
                "cholestoral": 280,
                "fasting_blood_sugar": "Greater than 120 mg/ml",
                "rest_ecg": "Left ventricular hypertrophy",
                "Max_heart_rate": 120,
                "exercise_induced_angina": "Yes",
                "oldpeak": 2.8,
                "slope": "Downsloping",
                "vessels_colored_by_flourosopy": "Three",
                "thalassemia": "Reversable Defect",
            },
        },
    }


if __name__ == "__main__":
    uvicorn.run("main:app", host="127.0.0.1", port=8000, reload=True)
