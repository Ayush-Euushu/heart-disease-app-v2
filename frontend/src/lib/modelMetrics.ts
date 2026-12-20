import { ModelInfo } from '../types/prediction';

const MODEL_ID_CANONICAL_MAP: Record<string, string> = {
  logreg: 'log',
  logistic_regression: 'log',
  log: 'log',
  svc: 'svm',
  svm: 'svm',
  random_forest: 'rf',
  rf: 'rf',
};

const MODEL_ID_EQUIVALENTS: Record<string, string[]> = {
  log: ['log', 'logreg', 'logistic_regression'],
  logreg: ['logreg', 'log', 'logistic_regression'],
  logistic_regression: ['logistic_regression', 'logreg', 'log'],
  svm: ['svm', 'svc'],
  svc: ['svc', 'svm'],
  rf: ['rf', 'random_forest'],
  random_forest: ['random_forest', 'rf'],
};

/**
 * Normalize a model identifier for consistent matching against /api/models.
 */
export function normalizeModelId(id?: string | null): string {
  if (!id) return '';
  const trimmed = id.trim().toLowerCase();
  return MODEL_ID_CANONICAL_MAP[trimmed] ?? trimmed;
}

/**
 * Strictly match an active model entry from /api/models by normalized id.
 * Never falls back to a different model's metrics or a hardcoded map.
 */
export function findModelById(
  models: ModelInfo[],
  id?: string | null
): ModelInfo | undefined {
  if (!id || models.length === 0) return undefined;
  const rawLower = id.trim().toLowerCase();
  const exact = models.find(
    (m) => (m.id || m.model_id || '').trim().toLowerCase() === rawLower
  );
  if (exact) return exact;

  const equivalents = MODEL_ID_EQUIVALENTS[rawLower] ?? [normalizeModelId(id)];
  return models.find((m) => {
    const candidate = (m.id || m.model_id || '').trim().toLowerCase();
    return (
      equivalents.includes(candidate) ||
      normalizeModelId(candidate) === normalizeModelId(id)
    );
  });
}

/**
 * Normalize a 0..1 decimal metric to 0..100 percentage.
 * Returns null if the metric is missing or non-numeric.
 */
export function toPercent(val?: number | null): number | null {
  if (val === null || val === undefined || Number.isNaN(val)) return null;
  const scaled = val <= 1 ? val * 100 : val;
  return Math.min(100, Math.max(0, scaled));
}

export function formatPercent(val?: number | null, decimals = 2): string {
  const pct = toPercent(val);
  if (pct === null) return '—';
  return `${pct.toFixed(decimals)}%`;
}

export function formatDecimal(val?: number | null, decimals = 4): string {
  if (val === null || val === undefined || Number.isNaN(val)) return '—';
  return val.toFixed(decimals);
}

/**
 * Extract the primary accuracy metric (CV Acc, or CV ROC-ACC if CV Acc is absent)
 * strictly from the matched model's manifest metrics.
 */
export function getPrimaryAccuracyMetric(model?: ModelInfo): {
  label: 'CV Acc' | 'CV ROC-ACC';
  percent: number | null;
  raw: number | null;
} {
  const cvAcc = model?.metrics?.cv_acc;
  if (cvAcc !== null && cvAcc !== undefined && !Number.isNaN(cvAcc)) {
    return { label: 'CV Acc', percent: toPercent(cvAcc), raw: cvAcc };
  }
  const cvRocAcc = model?.metrics?.cv_roc_acc;
  if (cvRocAcc !== null && cvRocAcc !== undefined && !Number.isNaN(cvRocAcc)) {
    return { label: 'CV ROC-ACC', percent: toPercent(cvRocAcc), raw: cvRocAcc };
  }
  return { label: 'CV Acc', percent: null, raw: null };
}
