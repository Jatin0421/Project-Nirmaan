import React, { useEffect, useState } from 'react';
import confetti from 'canvas-confetti';
import { Sparkles, ArrowRight, RotateCcw, Award, CheckCircle, Info, AlertTriangle } from 'lucide-react';
import { useAuth } from '../../context/AuthContext';

export function deriveFeedbackPresentation(result) {
  if (!result || typeof result !== 'object') {
    return null;
  }

  const backendResult = result.backendResult && typeof result.backendResult === 'object'
    ? result.backendResult
    : null;

  const submissionFailed = Boolean(
    result.submissionFailed ||
    result.isError ||
    result.error ||
    result.status === 'error' ||
    result.submissionStatus === 'error' ||
    result.ok === false ||
    result.success === false ||
    result.saved === false ||
    (backendResult && (
      backendResult.status === 'error' ||
      backendResult.ok === false ||
      backendResult.success === false ||
      backendResult.error
    ))
  );

  const hasAccuracy = typeof result.accuracy === 'number' && !Number.isNaN(result.accuracy);
  const accuracy = hasAccuracy ? result.accuracy : null;
  const isMastery = !submissionFailed && accuracy !== null && accuracy >= 0.8;
  const isSteady = !submissionFailed && accuracy !== null && accuracy >= 0.6 && accuracy < 0.8;

  const errorMessage = submissionFailed
    ? (
        result.errorMessage ||
        result.message ||
        (typeof result.error === 'string' ? result.error : result.error?.message) ||
        backendResult?.message ||
        'We could not save this session right now. Please try saving again.'
      )
    : null;

  return {
    submissionFailed,
    shouldTriggerConfetti: isMastery,
    speechText: submissionFailed
      ? 'We could not save your progress yet. Please try saving again.'
      : isMastery
      ? 'Wonderful job! You did fantastic work today.'
      : 'Good practice! You are learning and getting better.',
    title: submissionFailed
      ? 'Progress Not Saved Yet'
      : isMastery
      ? 'Outstanding Work!'
      : isSteady
      ? 'Great Practice!'
      : 'Nice Effort!',
    subtitle: submissionFailed
      ? 'Your practice attempt is still safe on this screen, and we did not mark this session as complete.'
      : 'You completed this supportive practice session.',
    errorMessage,
    hasAccuracy,
    accuracy,
    isMastery,
    isSteady,
  };
}

export default function FeedbackModal({
  isOpen,
  result,
  onClose,
  onRetry,
  onRetrySubmission,
  isRetryingSubmission = false,
}) {
  const { speakText } = useAuth();
  const [localRetrying, setLocalRetrying] = useState(false);

  const presentation = deriveFeedbackPresentation(result);
  const retryingSave = Boolean(isRetryingSubmission || localRetrying);

  useEffect(() => {
    setLocalRetrying(false);
  }, [isOpen, result]);

  useEffect(() => {
    if (isOpen && presentation) {
      if (presentation.shouldTriggerConfetti) {
        try {
          confetti({ particleCount: 60, spread: 60, origin: { y: 0.6 } });
        } catch (e) {}
      }
      speakText(presentation.speechText);
    }
  }, [isOpen, result]);

  if (!isOpen || !presentation) return null;

  const handleRetrySaveClick = async () => {
    if (!onRetrySubmission || retryingSave) {
      return;
    }
    setLocalRetrying(true);
    try {
      await onRetrySubmission();
    } finally {
      setLocalRetrying(false);
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-slate-900/60 backdrop-blur-xs p-4">
      <div
        className={`bg-white rounded-3xl max-w-lg w-full p-6 sm:p-8 text-center shadow-2xl border-4 animate-in fade-in zoom-in duration-200 ${
          presentation.submissionFailed ? 'border-rose-200' : 'border-blue-100'
        }`}
      >
        {/* Visual Badge */}
        <div
          className={`w-20 h-20 rounded-full flex items-center justify-center mx-auto mb-4 ${
            presentation.submissionFailed
              ? 'bg-rose-100 text-rose-600'
              : presentation.isMastery
              ? 'bg-emerald-100 text-emerald-600'
              : presentation.isSteady
              ? 'bg-blue-100 text-blue-600'
              : 'bg-amber-100 text-amber-600'
          }`}
        >
          {presentation.submissionFailed ? (
            <AlertTriangle className="w-12 h-12" />
          ) : presentation.isMastery ? (
            <Award className="w-12 h-12" />
          ) : (
            <CheckCircle className="w-12 h-12" />
          )}
        </div>

        {/* Title */}
        <h2 className="text-2xl sm:text-3xl font-black text-slate-900 mb-1">
          {presentation.title}
        </h2>
        <p className="text-slate-500 font-medium mb-6">
          {presentation.subtitle}
        </p>

        {presentation.submissionFailed && (
          <div
            role="alert"
            className="bg-rose-50 border border-rose-200 rounded-2xl p-4 mb-6 text-left"
          >
            <p className="text-sm font-bold text-rose-900 mb-1">
              Submission Failed
            </p>
            <p className="text-sm text-rose-800 readable-text">
              {presentation.errorMessage}
            </p>
          </div>
        )}

        {/* Objective Metrics Grid */}
        {(presentation.hasAccuracy ||
          result.time_spent_seconds !== undefined ||
          (result.path_accuracy !== undefined && result.path_accuracy !== null)) && (
          <div className="grid grid-cols-2 gap-3 mb-6">
            {presentation.hasAccuracy && (
              <div className="bg-slate-50 p-4 rounded-2xl border border-slate-200">
                <span className="text-xs font-semibold uppercase text-slate-400">Accuracy</span>
                <p className="text-2xl font-black text-slate-800">
                  {Math.round(presentation.accuracy * 100)}%
                </p>
              </div>
            )}
            {result.time_spent_seconds !== undefined && result.time_spent_seconds !== null && (
              <div className="bg-slate-50 p-4 rounded-2xl border border-slate-200">
                <span className="text-xs font-semibold uppercase text-slate-400">Time Spent</span>
                <p className="text-2xl font-black text-slate-800">
                  {Math.round(result.time_spent_seconds || 0)}s
                </p>
              </div>
            )}
            {result.path_accuracy !== undefined && result.path_accuracy !== null && (
              <div className="col-span-2 bg-blue-50 p-3 rounded-2xl border border-blue-200 text-left flex items-center space-x-3">
                <Sparkles className="w-6 h-6 text-blue-600 shrink-0" />
                <div>
                  <span className="text-xs font-bold uppercase text-blue-800">OpenCV Path Accuracy</span>
                  <p className="text-sm font-semibold text-blue-900">
                    {Math.round(result.path_accuracy * 100)}% on contour line (Deviation: {result.deviation_score || 0}px)
                  </p>
                </div>
              </div>
            )}
          </div>
        )}

        {/* Explainable Adaptive Recommendation (Rule-Based) */}
        {!presentation.submissionFailed && result.recommendation && (
          <div className="bg-amber-50 border border-amber-200 rounded-2xl p-4 mb-6 text-left">
            <div className="flex items-center space-x-2 text-amber-900 font-bold text-sm mb-1">
              <Info className="w-4 h-4 text-amber-700" />
              <span>Adaptive Next Step (Rule-Based)</span>
            </div>
            <p className="text-sm font-semibold text-slate-800 mb-1">
              Action: <span className="text-blue-700">{result.recommendation.recommended_action.replace(/_/g, ' ')}</span>
              {result.recommendation.target_level && ` → ${result.recommendation.target_level}`}
              {result.recommendation.target_sub_level && ` Sub-level ${result.recommendation.target_sub_level}`}
            </p>
            <p className="text-xs text-slate-600 readable-text">
              {result.recommendation.reason}
            </p>
          </div>
        )}

        {/* Actions */}
        <div className="flex flex-col sm:flex-row gap-3 justify-center">
          {presentation.submissionFailed && onRetrySubmission && (
            <button
              type="button"
              onClick={handleRetrySaveClick}
              disabled={retryingSave}
              className="flex-1 py-3.5 px-5 bg-rose-600 hover:bg-rose-700 disabled:opacity-60 text-white font-bold rounded-2xl shadow-md transition-all flex items-center justify-center space-x-2 touch-target-child"
            >
              <RotateCcw className="w-5 h-5" />
              <span>{retryingSave ? 'Retrying Save...' : 'Try Saving Again'}</span>
            </button>
          )}
          {onRetry && (
            <button
              type="button"
              onClick={onRetry}
              className="flex-1 py-3.5 px-5 bg-slate-100 hover:bg-slate-200 text-slate-800 font-bold rounded-2xl transition-all flex items-center justify-center space-x-2 touch-target-child"
            >
              <RotateCcw className="w-5 h-5" />
              <span>Practice Again</span>
            </button>
          )}
          <button
            type="button"
            onClick={onClose}
            className="flex-1 py-3.5 px-5 bg-blue-600 hover:bg-blue-700 text-white font-bold rounded-2xl shadow-md transition-all flex items-center justify-center space-x-2 touch-target-child"
          >
            <span>My Activities</span>
            <ArrowRight className="w-5 h-5" />
          </button>
        </div>

      </div>
    </div>
  );
}
