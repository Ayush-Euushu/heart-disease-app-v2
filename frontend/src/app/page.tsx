'use client';

import React, { useState, useRef, useEffect } from 'react';
import { motion, AnimatePresence } from 'framer-motion';
import {
  CompareResponse,
  HeartDiseaseInput,
  ModelInfo,
  ModelsResponse,
  PredictionResponse
} from '../types/prediction';
import { Header } from '../components/Header';
import { PresetSelector } from '../components/PresetSelector';
import { PredictionForm } from '../components/PredictionForm';
import { ResultCard } from '../components/ResultCard';
import { MedicalGuideModal } from '../components/MedicalGuideModal';
import { MedicalHeroGraphic } from '../components/MedicalHeroGraphic';
import { findModelById, formatDecimal, formatPercent, normalizeModelId } from '../lib/modelMetrics';
import {
  HeartPulse,
  AlertCircle,
  Shield,
  FileCheck2,
  Sparkles,
  Zap,
  CheckCircle2,
  GitCompareArrows,
  Loader2,
  WifiOff
} from 'lucide-react';

const DEFAULT_FORM_DATA: HeartDiseaseInput = {
  age: 38,
  sex: 'Female',
  chest_pain_type: 'Typical angina',
  resting_blood_pressure: 110,
  cholestoral: 175,
  fasting_blood_sugar: 'Lower than 120 mg/ml',
  rest_ecg: 'Normal',
  Max_heart_rate: 188,
  exercise_induced_angina: 'No',
  oldpeak: 0.0,
  slope: 'Upsloping',
  vessels_colored_by_flourosopy: 'Zero',
  thalassemia: 'Normal'
};

// Offline-only fallback used solely when GET /api/models is unreachable
const OFFLINE_FALLBACK_DEFAULT_MODEL = 'pruned_voting';
const OFFLINE_FALLBACK_MODELS: ModelInfo[] = [
  {
    id: 'adaboost',
    model_id: 'adaboost',
    label: 'AdaBoost Classifier',
    name: 'AdaBoost Classifier',
    type: 'individual',
    classes: [0, 1],
    description: 'Boosted decision stump ensemble achieving the highest individual CV ROC-AUC',
    metrics: { cv_auc: 0.9237, cv_acc: 0.8505, cv_roc_acc: 0.8871 }
  },
  {
    id: 'complement_nb',
    model_id: 'complement_nb',
    label: 'Complement Naive Bayes',
    name: 'Complement Naive Bayes',
    type: 'individual',
    classes: [0, 1],
    description: 'Balanced probabilistic Naive Bayes classifier tuned with MinMaxScaler',
    metrics: { cv_auc: 0.9201, cv_acc: 0.817, cv_roc_acc: 0.8686 }
  },
  {
    id: 'bernoulli_nb',
    model_id: 'bernoulli_nb',
    label: 'Bernoulli Naive Bayes',
    name: 'Bernoulli Naive Bayes',
    type: 'individual',
    classes: [0, 1],
    description: 'Binary-feature probabilistic classifier with strong test-set discrimination',
    metrics: { cv_auc: 0.9174, cv_acc: 0.8421, cv_roc_acc: 0.8797 }
  },
  {
    id: 'extra_trees',
    model_id: 'extra_trees',
    label: 'Extra Trees Classifier',
    name: 'Extra Trees Classifier',
    type: 'individual',
    classes: [0, 1],
    description: 'Extremely randomized tree ensemble capturing non-linear clinical interactions',
    metrics: { cv_auc: 0.917, cv_acc: 0.8297, cv_roc_acc: 0.8733 }
  },
  {
    id: 'rf',
    model_id: 'rf',
    label: 'Random Forest Classifier',
    name: 'Random Forest Classifier',
    type: 'individual',
    classes: [0, 1],
    description: 'Bagged decision forest balancing variance and non-linear feature splits',
    metrics: { cv_auc: 0.9157, cv_acc: 0.8422, cv_roc_acc: 0.8789 }
  },
  {
    id: 'voting',
    model_id: 'voting',
    label: 'Soft Voting Ensemble (All 20)',
    name: 'Soft Voting Ensemble (All 20)',
    type: 'ensemble',
    classes: [0, 1],
    description: 'Broad soft-voting ensemble combining 20 diverse classifiers for stable probability averaging',
    metrics: { cv_auc: 0.9161, cv_acc: 0.8504, cv_roc_acc: 0.8832 }
  },
  {
    id: 'pruned_voting',
    model_id: 'pruned_voting',
    label: 'Pruned Soft Voting Ensemble',
    name: 'Pruned Soft Voting Ensemble',
    type: 'ensemble',
    classes: [0, 1],
    description: 'Streamlined soft-voting ensemble combining Logistic Regression, AdaBoost, Extra Trees, and Random Forest',
    metrics: {}
  }
];

export default function Home() {
  const [formData, setFormData] = useState<HeartDiseaseInput>(DEFAULT_FORM_DATA);
  const [availableModels, setAvailableModels] = useState<ModelInfo[]>([]);
  const [defaultModelId, setDefaultModelId] = useState<string>('');
  const [selectedModel, setSelectedModel] = useState<string>('');
  const [modelsOffline, setModelsOffline] = useState<boolean>(false);
  const [result, setResult] = useState<PredictionResponse | null>(null);
  const [comparisonResults, setComparisonResults] = useState<PredictionResponse[]>([]);
  const [loading, setLoading] = useState<boolean>(false);
  const [comparing, setComparing] = useState<boolean>(false);
  const [error, setError] = useState<string | null>(null);
  const [isGuideOpen, setIsGuideOpen] = useState<boolean>(false);
  const [presetToast, setPresetToast] = useState<string | null>(null);
  const resultsRef = useRef<HTMLDivElement>(null);
  const comparisonRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    let active = true;
    const fetchModels = async () => {
      try {
        const API_URL = process.env.NEXT_PUBLIC_API_URL || '';
        const res = await fetch(`${API_URL}/api/models`, { method: 'GET', cache: 'no-store' });
        if (!res.ok) throw new Error(`HTTP ${res.status}`);
        const data: ModelsResponse = await res.json();
        if (!active) return;

        if (Array.isArray(data.models) && data.models.length > 0) {
          const normalized = data.models.map((m) => ({
            ...m,
            id: m.id || m.model_id,
            model_id: m.model_id || m.id,
            label: m.label || m.name,
            name: m.name || m.label,
            type: m.type || 'individual',
            classes: m.classes || [0, 1],
            metrics: m.metrics || {}
          }));
          const preferred =
            data.default_model ||
            data.default_model_id ||
            normalized[0].id;

          setAvailableModels(normalized);
          setDefaultModelId(preferred);
          setSelectedModel((prev) =>
            prev && findModelById(normalized, prev)
              ? findModelById(normalized, prev)!.id
              : preferred
          );
          setModelsOffline(false);
          return;
        }
        throw new Error('Empty model registry');
      } catch {
        if (!active) return;
        setAvailableModels(OFFLINE_FALLBACK_MODELS);
        setDefaultModelId(OFFLINE_FALLBACK_DEFAULT_MODEL);
        setSelectedModel((prev) => prev || OFFLINE_FALLBACK_DEFAULT_MODEL);
        setModelsOffline(true);
      }
    };
    fetchModels();
    return () => {
      active = false;
    };
  }, []);

  const selectedModelInfo = findModelById(availableModels, selectedModel);

  const handleFieldChange = (field: keyof HeartDiseaseInput, value: any) => {
    setFormData((prev) => ({
      ...prev,
      [field]: value
    }));
    setComparisonResults([]);
  };

  // Presets are strictly model-independent: only update patient form inputs
  const handleSelectPreset = (presetData: HeartDiseaseInput) => {
    setFormData(presetData);
    setResult(null);
    setComparisonResults([]);
    setError(null);
    setPresetToast('Preset benchmark values loaded into form');
    setTimeout(() => setPresetToast(null), 3000);
  };

  const handleReset = () => {
    setFormData(DEFAULT_FORM_DATA);
    setResult(null);
    setComparisonResults([]);
    setError(null);
    setPresetToast('Form reset to default baseline');
    setTimeout(() => setPresetToast(null), 3000);
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setLoading(true);
    setError(null);

    try {
      const API_URL = process.env.NEXT_PUBLIC_API_URL || '';
      const response = await fetch(`${API_URL}/api/predict`, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json'
        },
        body: JSON.stringify({
          ...formData,
          model_id: selectedModel || defaultModelId || undefined
        })
      });

      if (!response.ok) {
        const errorData = await response.json().catch(() => ({}));
        const availableNote = Array.isArray(errorData.available_models)
          ? ` (available: ${errorData.available_models.join(', ')})`
          : '';
        throw new Error(
          `${errorData.detail || `Prediction server returned HTTP ${response.status}`}${availableNote}`
        );
      }

      const data: PredictionResponse = await response.json();
      setResult(data);
      setComparisonResults((prev) => {
        const filtered = prev.filter((item) => item.model_id !== data.model_id);
        return [...filtered, data];
      });

      setTimeout(() => {
        resultsRef.current?.scrollIntoView({ behavior: 'smooth', block: 'start' });
      }, 100);
    } catch (err: any) {
      console.error('Prediction request error:', err);
      setError(
        err.message ||
          'Unable to connect to FastAPI prediction backend. Verify the backend server is running on http://127.0.0.1:8000.'
      );
    } finally {
      setLoading(false);
    }
  };

  const handleCompareAll = async () => {
    setComparing(true);
    setError(null);

    try {
      const API_URL = process.env.NEXT_PUBLIC_API_URL || '';
      const response = await fetch(`${API_URL}/api/compare`, {
        method: 'POST',
        headers: {
          'Content-Type': 'application/json'
        },
        body: JSON.stringify(formData)
      });

      if (!response.ok) {
        const errorData = await response.json().catch(() => ({}));
        throw new Error(errorData.detail || `Comparison endpoint returned HTTP ${response.status}`);
      }

      const data: CompareResponse = await response.json();
      setComparisonResults(data.results);

      const activeMatch = data.results.find(
        (r) => normalizeModelId(r.model_id) === normalizeModelId(selectedModel)
      );
      if (activeMatch) {
        setResult(activeMatch);
      } else if (data.results.length > 0 && !result) {
        setResult(data.results[0]);
      }

      setTimeout(() => {
        comparisonRef.current?.scrollIntoView({ behavior: 'smooth', block: 'start' });
      }, 120);
    } catch (err: any) {
      console.error('Comparison request error:', err);
      setError(
        err.message ||
          'Unable to compare models right now. Verify the FastAPI backend is running on http://127.0.0.1:8000.'
      );
    } finally {
      setComparing(false);
    }
  };

  return (
    <div className="min-h-screen bg-slate-50 dark:bg-[#0b1120] text-slate-900 dark:text-slate-100 flex flex-col font-sans selection:bg-blue-100 dark:selection:bg-blue-900/60 selection:text-blue-900 dark:selection:text-blue-100 antialiased relative">
      {/* Subtle background ambient mesh glow */}
      <div className="absolute top-0 inset-x-0 h-96 bg-gradient-to-b from-blue-100/50 via-indigo-50/25 to-transparent dark:from-blue-950/35 dark:via-indigo-950/15 dark:to-transparent pointer-events-none -z-10" />

      {/* Header with live API heartbeat badge and guide trigger */}
      <Header onOpenGuide={() => setIsGuideOpen(true)} />

      {/* Toast notification for preset loading */}
      <AnimatePresence>
        {presetToast && (
          <motion.div
            initial={{ opacity: 0, y: -20, scale: 0.95 }}
            animate={{ opacity: 1, y: 0, scale: 1 }}
            exit={{ opacity: 0, y: -20, scale: 0.95 }}
            className="fixed top-20 right-6 z-50 px-4 py-2.5 rounded-2xl bg-slate-900 text-white text-xs font-semibold shadow-2xl border border-slate-700 flex items-center gap-2 pointer-events-none backdrop-blur-md"
          >
            <Sparkles className="w-4 h-4 text-cyan-400" />
            <span>{presetToast}</span>
          </motion.div>
        )}
      </AnimatePresence>

      {/* Main Clinical Workspace */}
      <main className="flex-1 max-w-7xl mx-auto px-4 sm:px-6 lg:px-8 py-8 sm:py-12 w-full">
        {/* Hero Section: 2-Column Responsive Layout with Medical Hero Illustration */}
        <div className="grid grid-cols-1 lg:grid-cols-12 gap-8 lg:gap-12 items-center mb-10 sm:mb-12">
          {/* Left Column: Heading, Badges & Narrative */}
          <motion.div
            initial={{ opacity: 0, y: 16 }}
            animate={{ opacity: 1, y: 0 }}
            transition={{ duration: 0.5, ease: 'easeOut' }}
            className="lg:col-span-7 flex flex-col items-start"
          >
            {/* Trust Badges */}
            <div className="flex flex-wrap items-center gap-2 mb-4">
              <div className="inline-flex items-center space-x-2 px-3 py-1 rounded-full bg-blue-100/80 dark:bg-blue-950/60 border border-blue-300 dark:border-blue-800/80 text-blue-800 dark:text-blue-300 text-xs font-semibold tracking-tight shadow-2xs">
                <HeartPulse className="w-3.5 h-3.5 text-blue-600 dark:text-blue-400 animate-pulse" />
                <span>Cleveland Clinic Clinical Validation Protocol</span>
              </div>
              <div className="inline-flex items-center space-x-1.5 px-2.5 py-1 rounded-full bg-emerald-100/80 dark:bg-emerald-950/60 border border-emerald-300 dark:border-emerald-800/80 text-emerald-800 dark:text-emerald-300 text-[11px] font-semibold">
                <CheckCircle2 className="w-3 h-3 text-emerald-600 dark:text-emerald-400" />
                <span>Exported Pipeline Registry</span>
              </div>
            </div>

            <h1 className="text-3xl sm:text-4xl lg:text-5xl font-extrabold tracking-tight text-slate-950 dark:text-slate-50 leading-[1.15]">
              Cardiovascular Disease{' '}
              <span className="bg-gradient-to-r from-blue-600 via-indigo-600 to-rose-600 dark:from-blue-400 dark:via-indigo-400 dark:to-rose-400 bg-clip-text text-transparent">
                Risk Intelligence
              </span>
            </h1>

            <p className="text-sm sm:text-base text-slate-600 dark:text-slate-300 font-normal max-w-2xl mt-3.5 leading-relaxed">
              Standardized clinical decision support engine. Compare ischemic heart disease risk across {availableModels.length || 'all'} exported CardioScan Scikit-learn pipelines (individual classifiers and soft-voting ensembles) over 13 diagnostic biomarkers.
            </p>

            {/* Quick Metrics Bar with colorful icon tags */}
            <div className="flex flex-wrap items-center gap-2.5 sm:gap-3 mt-5 pt-4 border-t border-slate-200/80 dark:border-slate-800 text-xs">
              <div className="flex items-center space-x-1.5 px-2.5 py-1 rounded-lg bg-blue-50 dark:bg-blue-950/50 border border-blue-200/70 dark:border-blue-800/70 text-blue-900 dark:text-blue-200 font-semibold">
                <Shield className="w-3.5 h-3.5 text-blue-600 dark:text-blue-400" />
                <span>Active: {selectedModelInfo?.label || 'Loading models...'}</span>
              </div>
              <div className="flex items-center space-x-1.5 px-2.5 py-1 rounded-lg bg-indigo-50 dark:bg-indigo-950/50 border border-indigo-200/70 dark:border-indigo-800/70 text-indigo-900 dark:text-indigo-200 font-semibold">
                <FileCheck2 className="w-3.5 h-3.5 text-indigo-600 dark:text-indigo-400" />
                <span>13 Biomarkers</span>
              </div>
              <div className="flex items-center space-x-1.5 px-2.5 py-1 rounded-lg bg-rose-50 dark:bg-rose-950/50 border border-rose-200/70 dark:border-rose-800/70 text-rose-900 dark:text-rose-200 font-semibold">
                <Zap className="w-3.5 h-3.5 text-rose-600 dark:text-rose-400" />
                <span>Target: 1 = Disease Risk</span>
              </div>
            </div>
          </motion.div>

          {/* Right Column: Medical Hero Telemetry Illustration */}
          <div className="lg:col-span-5">
            <MedicalHeroGraphic />
          </div>
        </div>

        {/* Offline Fallback Notice */}
        {modelsOffline && (
          <div className="mb-6 p-3.5 rounded-2xl bg-amber-50 dark:bg-amber-950/40 border border-amber-200 dark:border-amber-800/70 text-amber-950 dark:text-amber-200 text-xs flex items-center gap-2.5 shadow-2xs">
            <WifiOff className="w-4 h-4 text-amber-600 dark:text-amber-400 shrink-0" />
            <span>
              Backend model registry is temporarily unreachable. Showing offline fallback metadata for exported models until <code className="font-mono">/api/models</code> responds.
            </span>
          </div>
        )}

        {/* Error Notification Alert */}
        <AnimatePresence>
          {error && (
            <motion.div
              initial={{ opacity: 0, y: -10, scale: 0.98 }}
              animate={{ opacity: 1, y: 0, scale: 1 }}
              exit={{ opacity: 0, y: -10, scale: 0.98 }}
              transition={{ duration: 0.25 }}
              className="mb-6 p-4 rounded-2xl bg-rose-50 dark:bg-rose-950/45 border border-rose-200 dark:border-rose-800/70 text-rose-950 dark:text-rose-200 text-xs sm:text-sm flex items-start space-x-3.5 shadow-xs"
            >
              <AlertCircle className="w-5 h-5 text-rose-600 dark:text-rose-400 shrink-0 mt-0.5" />
              <div className="flex-1">
                <span className="font-bold">Backend Communication Notice: </span>
                <span className="font-normal">{error}</span>
              </div>
              <button
                type="button"
                onClick={() => setError(null)}
                className="text-rose-600 dark:text-rose-300 hover:text-rose-800 dark:hover:text-rose-100 text-xs font-semibold px-2.5 py-1 rounded-lg hover:bg-rose-100 dark:hover:bg-rose-900/50 transition"
              >
                Dismiss
              </button>
            </motion.div>
          )}
        </AnimatePresence>

        {/* Patient Presets Selector */}
        <motion.div
          initial={{ opacity: 0, y: 12 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ duration: 0.35, delay: 0.1 }}
        >
          <PresetSelector
            onSelectPreset={handleSelectPreset}
            onReset={handleReset}
          />
        </motion.div>

        {/* Clinical Prediction Form (Wizard & All-in-One) */}
        <motion.div
          initial={{ opacity: 0, y: 12 }}
          animate={{ opacity: 1, y: 0 }}
          transition={{ duration: 0.35, delay: 0.15 }}
        >
          <PredictionForm
            formData={formData}
            models={availableModels}
            defaultModelId={defaultModelId}
            selectedModel={selectedModel}
            onModelChange={setSelectedModel}
            onChange={handleFieldChange}
            onSubmit={handleSubmit}
            loading={loading || comparing}
          />
        </motion.div>

        {/* One-Click Side-by-Side Comparison Action Bar */}
        <div className="mt-5 flex flex-col sm:flex-row sm:items-center justify-between gap-3 bg-white/90 dark:bg-slate-900/90 rounded-2xl px-5 py-3.5 border border-slate-200/80 dark:border-slate-800 shadow-2xs">
          <div className="flex items-center gap-2.5 text-xs text-slate-600 dark:text-slate-300">
            <GitCompareArrows className="w-4 h-4 text-indigo-600 dark:text-indigo-400 shrink-0" />
            <span>
              Run all <strong className="text-slate-900 dark:text-slate-100">{availableModels.length}</strong> exported models side-by-side on the current patient form values.
            </span>
          </div>
          <button
            type="button"
            onClick={handleCompareAll}
            disabled={comparing || loading || availableModels.length === 0}
            className="inline-flex items-center justify-center gap-2 px-4 py-2 rounded-xl bg-slate-900 dark:bg-blue-600 hover:bg-slate-800 dark:hover:bg-blue-500 text-white text-xs font-semibold shadow-2xs transition cursor-pointer disabled:opacity-60 disabled:cursor-not-allowed shrink-0"
          >
            {comparing ? (
              <>
                <Loader2 className="w-3.5 h-3.5 animate-spin" />
                <span>Comparing Models...</span>
              </>
            ) : (
              <>
                <GitCompareArrows className="w-3.5 h-3.5 text-cyan-300" />
                <span>Compare All Exported Models</span>
              </>
            )}
          </button>
        </div>

        {/* Diagnostic Results Card Section */}
        <div ref={resultsRef}>
          <ResultCard
            result={result}
            formData={formData}
            onClear={() => {
              setResult(null);
              setComparisonResults([]);
            }}
          />

          {comparisonResults.length > 0 && (
            <div
              ref={comparisonRef}
              className="mt-6 bg-white/95 dark:bg-slate-900/95 rounded-3xl p-5 sm:p-6 border border-slate-200/80 dark:border-slate-800 shadow-xs"
            >
              <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2 pb-3.5 border-b border-slate-100 dark:border-slate-800">
                <div>
                  <h3 className="text-sm font-bold text-slate-900 dark:text-slate-100 tracking-tight">
                    Side-by-Side Model Comparison (Current Patient Inputs)
                  </h3>
                  <p className="text-xs text-slate-500 dark:text-slate-400 font-light">
                    Evaluations run on identical 13-biomarker values ordered by <code className="font-mono text-[11px]">manifest.json</code>. Click any row to inspect its full diagnostic card.
                  </p>
                </div>
                <span className="text-[11px] font-mono text-slate-500 dark:text-slate-400">
                  {comparisonResults.length} of {availableModels.length} models compared
                </span>
              </div>
              <div className="mt-3 overflow-x-auto">
                <table className="w-full text-left text-xs">
                  <thead className="text-[11px] uppercase tracking-wider text-slate-400 dark:text-slate-500 border-b border-slate-100 dark:border-slate-800">
                    <tr>
                      <th className="py-2.5 pr-4">Model</th>
                      <th className="py-2.5 px-3">Type</th>
                      <th className="py-2.5 px-3">CV AUC / Acc</th>
                      <th className="py-2.5 px-3">Prediction</th>
                      <th className="py-2.5 px-3">Disease Probability</th>
                      <th className="py-2.5 pl-3 text-right">Risk Tier</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100 dark:divide-slate-800/80">
                    {comparisonResults.map((item) => {
                      const isCurrent = normalizeModelId(result?.model_id) === normalizeModelId(item.model_id);
                      const isEnsemble = item.model_type === 'ensemble';
                      return (
                        <tr
                          key={item.model_id}
                          onClick={() => {
                            setResult(item);
                            setSelectedModel(item.model_id);
                          }}
                          className={`cursor-pointer transition ${
                            isCurrent
                              ? 'bg-blue-50/70 dark:bg-blue-950/40 font-medium'
                              : 'hover:bg-slate-50 dark:hover:bg-slate-800/60'
                          }`}
                        >
                          <td className="py-2.5 pr-4 text-slate-900 dark:text-slate-100">
                            <span className="font-semibold">{item.model_name}</span>{' '}
                            <span className="text-[10px] font-mono text-slate-400 dark:text-slate-500">({item.model_id})</span>
                          </td>
                          <td className="py-2.5 px-3">
                            <span
                              className={`inline-block px-1.5 py-0.5 rounded-md text-[10px] font-bold uppercase border ${
                                isEnsemble
                                  ? 'bg-purple-50 dark:bg-purple-950/60 text-purple-700 dark:text-purple-300 border-purple-200 dark:border-purple-800'
                                  : 'bg-slate-100 dark:bg-slate-800 text-slate-600 dark:text-slate-300 border-slate-200 dark:border-slate-700'
                              }`}
                            >
                              {item.model_type || 'individual'}
                            </span>
                          </td>
                          <td className="py-2.5 px-3 font-mono text-[11px] text-slate-600 dark:text-slate-300">
                            {formatDecimal(item.metrics?.cv_auc)} / {formatPercent(item.metrics?.cv_acc)}
                          </td>
                          <td className="py-2.5 px-3 text-slate-700 dark:text-slate-200">{item.status}</td>
                          <td className="py-2.5 px-3 font-mono text-slate-800 dark:text-slate-200">
                            <div className="flex items-center gap-2 min-w-[140px]">
                              <div className="flex-1 h-1.5 rounded-full bg-slate-100 dark:bg-slate-800 overflow-hidden">
                                <div
                                  className={`h-full rounded-full ${
                                    item.risk_level === 'High'
                                      ? 'bg-rose-500'
                                      : item.risk_level === 'Moderate'
                                      ? 'bg-amber-500'
                                      : 'bg-emerald-500'
                                  }`}
                                  style={{ width: `${Math.min(100, Math.max(0, item.probability_percentage))}%` }}
                                />
                              </div>
                              <span className="w-11 text-right">{item.probability_percentage.toFixed(1)}%</span>
                            </div>
                          </td>
                          <td className="py-2.5 pl-3 text-right">
                            <span
                              className={`inline-block px-2 py-0.5 rounded-full text-[10px] font-bold border ${
                                item.risk_level === 'High'
                                  ? 'bg-rose-100 dark:bg-rose-950/70 text-rose-800 dark:text-rose-300 border-rose-200 dark:border-rose-800'
                                  : item.risk_level === 'Moderate'
                                  ? 'bg-amber-100 dark:bg-amber-950/70 text-amber-800 dark:text-amber-300 border-amber-200 dark:border-amber-800'
                                  : 'bg-emerald-100 dark:bg-emerald-950/70 text-emerald-800 dark:text-emerald-300 border-emerald-200 dark:border-emerald-800'
                              }`}
                            >
                              {item.risk_level}
                            </span>
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            </div>
          )}
        </div>
      </main>

      {/* Clinical Footer */}
      <footer className="w-full border-t border-slate-200/80 dark:border-slate-800 bg-white dark:bg-slate-900/90 py-6 mt-16 text-center text-xs text-slate-500 dark:text-slate-400 font-light print:hidden">
        <div className="max-w-7xl mx-auto px-4 flex flex-col sm:flex-row items-center justify-between gap-3">
          <div className="flex items-center space-x-2">
            <span className="font-bold text-slate-800 dark:text-slate-200">CardioScan Intelligence</span>
            <span>&bull;</span>
            <span>Clinical Cardiovascular Decision Support System</span>
          </div>

          <div className="text-slate-400 text-[11px]">
            Trained on Cleveland Clinic Foundation Dataset &bull; FastAPI + Scikit-Learn Exported Pipelines + Next.js
          </div>
        </div>
      </footer>

      {/* Biomarker Reference Modal */}
      <MedicalGuideModal
        isOpen={isGuideOpen}
        onClose={() => setIsGuideOpen(false)}
      />
    </div>
  );
}
