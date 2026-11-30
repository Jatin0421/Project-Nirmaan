import React, { useState, useEffect, useCallback } from 'react';
import {
  fetchProvisioningStatus,
  provisionChildAuth,
  reconcileChildAuth,
  setChildAuthSuspension,
  requestChildRecoveryEmail,
} from '../../services/api';
import {
  ShieldCheck,
  Mail,
  RefreshCw,
  PauseCircle,
  PlayCircle,
  AlertCircle,
  CheckCircle2,
  X,
  Loader2,
  KeyRound,
} from 'lucide-react';

const STATE_BADGE_MAP = {
  NOT_PROVISIONED: 'bg-slate-100 text-slate-700 border-slate-200',
  PROVISIONING: 'bg-blue-50 text-blue-700 border-blue-200',
  FIREBASE_USER_CREATED: 'bg-amber-50 text-amber-800 border-amber-200',
  CLAIMS_SYNCED: 'bg-amber-50 text-amber-800 border-amber-200',
  FIRESTORE_SYNCED: 'bg-amber-50 text-amber-800 border-amber-200',
  UID_MAPPING_PENDING: 'bg-amber-50 text-amber-800 border-amber-200',
  PENDING_ACTIVATION: 'bg-indigo-50 text-indigo-700 border-indigo-200',
  ACTIVE: 'bg-emerald-50 text-emerald-700 border-emerald-200',
  FAILED_RETRYABLE: 'bg-rose-50 text-rose-700 border-rose-200',
  SUSPENDED: 'bg-rose-100 text-rose-800 border-rose-300',
};

export default function ChildAuthStatusModal({
  isOpen,
  learner,
  parentEmail = '',
  onClose,
  onUpdated = null,
}) {
  const [statusData, setStatusData] = useState(null);
  const [guardianEmail, setGuardianEmail] = useState('');
  const [loading, setLoading] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [errorMsg, setErrorMsg] = useState('');
  const [successMsg, setSuccessMsg] = useState('');

  const loadStatus = useCallback(async () => {
    if (!learner?.child_id) return;
    setLoading(true);
    setErrorMsg('');
    try {
      const data = await fetchProvisioningStatus(learner.child_id);
      setStatusData(data);
      setGuardianEmail(
        data?.guardian_notification_email ||
          learner.guardian_notification_email ||
          data?.linked_parent_email ||
          parentEmail ||
          ''
      );
    } catch (err) {
      setErrorMsg(err.message || 'Unable to load learner authentication status.');
    } finally {
      setLoading(false);
    }
  }, [learner, parentEmail]);

  useEffect(() => {
    if (isOpen && learner) {
      setSuccessMsg('');
      setErrorMsg('');
      loadStatus();
    }
  }, [isOpen, learner, loadStatus]);

  if (!isOpen || !learner) return null;

  const state = statusData?.auth_provisioning_state || learner.auth_provisioning_state || 'NOT_PROVISIONED';
  const suspended = Boolean(statusData?.auth_suspended ?? learner.auth_suspended);
  const badgeStyle = STATE_BADGE_MAP[state] || STATE_BADGE_MAP.NOT_PROVISIONED;
  const needsReconcile = [
    'PROVISIONING',
    'FIREBASE_USER_CREATED',
    'CLAIMS_SYNCED',
    'FIRESTORE_SYNCED',
    'UID_MAPPING_PENDING',
    'FAILED_RETRYABLE',
  ].includes(state);

  const handleProvisionOrReconcile = async (reconcileOnly) => {
    setSubmitting(true);
    setErrorMsg('');
    setSuccessMsg('');
    try {
      const payload = {
        guardian_notification_email: guardianEmail.trim() || null,
      };
      const result = reconcileOnly
        ? await reconcileChildAuth(learner.child_id, payload)
        : await provisionChildAuth(learner.child_id, payload);
      setSuccessMsg(result.message || 'Learner Firebase access updated safely.');
      await loadStatus();
      if (onUpdated) await onUpdated();
    } catch (err) {
      setErrorMsg(err.message || 'Provisioning request failed.');
    } finally {
      setSubmitting(false);
    }
  };

  const handleToggleSuspension = async (nextSuspended) => {
    setSubmitting(true);
    setErrorMsg('');
    setSuccessMsg('');
    try {
      await setChildAuthSuspension(
        learner.child_id,
        nextSuspended,
        nextSuspended ? 'ADMINISTRATIVE_HOLD' : 'LEARNER_RETURNED'
      );
      setSuccessMsg(
        nextSuspended
          ? 'Learner sign-in suspended and active refresh tokens revoked.'
          : 'Learner sign-in restored successfully.'
      );
      await loadStatus();
      if (onUpdated) await onUpdated();
    } catch (err) {
      setErrorMsg(err.message || 'Failed to update learner sign-in suspension.');
    } finally {
      setSubmitting(false);
    }
  };

  const handleSendRecoveryEmail = async () => {
    setSubmitting(true);
    setErrorMsg('');
    setSuccessMsg('');
    try {
      const res = await requestChildRecoveryEmail(learner.child_id);
      setSuccessMsg(
        res.message ||
          'Activation/recovery notification dispatched securely to verified guardian email.'
      );
      await loadStatus();
    } catch (err) {
      setErrorMsg(err.message || 'Failed to dispatch recovery notification.');
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="fixed inset-0 z-50 bg-black/50 backdrop-blur-xs flex items-center justify-center p-4">
      <div className="bg-white rounded-3xl max-w-lg w-full p-6 shadow-2xl border border-slate-200 max-h-[90vh] overflow-y-auto">
        <div className="flex items-center justify-between mb-4 pb-3 border-b border-slate-100">
          <div>
            <h3 className="text-lg font-black text-slate-900 flex items-center space-x-2">
              <KeyRound className="w-5 h-5 text-indigo-600" />
              <span>Learner Firebase Access</span>
            </h3>
            <p className="text-xs text-slate-500 mt-0.5">
              {learner.name} • <span className="font-mono">{learner.child_id}</span>
            </p>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="text-slate-400 hover:text-slate-700 p-1 rounded-lg"
            aria-label="Close access modal"
          >
            <X className="w-5 h-5" />
          </button>
        </div>

        {/* Compliance notice */}
        <div className="mb-4 bg-indigo-50/70 border border-indigo-200 rounded-2xl p-3 text-xs text-indigo-900 flex items-start space-x-2">
          <ShieldCheck className="w-4 h-4 text-indigo-600 shrink-0 mt-0.5" />
          <span>
            Passwords and activation/reset links are never displayed in this console. Activation notices are sent exclusively to the verified parent/guardian email.
          </span>
        </div>

        {loading && !statusData ? (
          <div className="py-8 text-center text-slate-500 flex flex-col items-center space-y-2">
            <Loader2 className="w-6 h-6 animate-spin text-indigo-600" />
            <span className="text-xs font-semibold">Checking provisioning status...</span>
          </div>
        ) : (
          <div className="space-y-4">
            {/* Status summary card */}
            <div className="bg-slate-50 border border-slate-200 rounded-2xl p-4 space-y-2 text-xs">
              <div className="flex items-center justify-between">
                <span className="font-bold text-slate-500">Provisioning State:</span>
                <span className={`font-black px-2.5 py-0.5 rounded-full border ${badgeStyle}`}>
                  {state}
                </span>
              </div>
              <div className="flex items-center justify-between">
                <span className="font-bold text-slate-500">Sign-In Suspended:</span>
                <span className={`font-bold ${suspended ? 'text-rose-700' : 'text-emerald-700'}`}>
                  {suspended ? 'Yes (Blocked & Revoked)' : 'No'}
                </span>
              </div>
              {statusData?.learner_login_email && (
                <div className="flex items-center justify-between gap-2">
                  <span className="font-bold text-slate-500 shrink-0">Centre Login ID:</span>
                  <span className="font-mono text-slate-800 truncate">{statusData.learner_login_email}</span>
                </div>
              )}
              {statusData?.auth_sync_pending_reason && (
                <div className="mt-2 bg-amber-50 border border-amber-200 text-amber-800 p-2 rounded-xl text-[11px] font-semibold">
                  Pending Firebase Sync: {statusData.auth_sync_pending_reason}
                </div>
              )}
            </div>

            {errorMsg && (
              <div className="bg-rose-50 border border-rose-200 text-rose-800 px-3.5 py-2.5 rounded-2xl text-xs font-medium flex items-start space-x-2">
                <AlertCircle className="w-4 h-4 text-rose-600 shrink-0 mt-0.5" />
                <span>{errorMsg}</span>
              </div>
            )}

            {successMsg && (
              <div className="bg-emerald-50 border border-emerald-200 text-emerald-800 px-3.5 py-2.5 rounded-2xl text-xs font-medium flex items-start space-x-2">
                <CheckCircle2 className="w-4 h-4 text-emerald-600 shrink-0 mt-0.5" />
                <span>{successMsg}</span>
              </div>
            )}

            {/* Verified guardian notification email */}
            <div>
              <label className="block text-xs font-bold text-slate-700 mb-1">
                Verified Parent / Guardian Notification Email
              </label>
              <input
                type="email"
                value={guardianEmail}
                onChange={(e) => setGuardianEmail(e.target.value)}
                placeholder="guardian@example.org"
                className="w-full px-3.5 py-2.5 rounded-2xl border border-slate-200 text-xs font-semibold text-slate-900 focus:ring-2 focus:ring-indigo-500 focus:outline-none"
              />
              <p className="text-[11px] text-slate-500 mt-1">
                Receives activation/password setup notifications. Must not use a `.local` address.
              </p>
            </div>

            {/* Action buttons */}
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-2.5 pt-2">
              {(state === 'NOT_PROVISIONED' || needsReconcile) && (
                <button
                  type="button"
                  disabled={submitting || learner.is_active === false}
                  onClick={() => handleProvisionOrReconcile(needsReconcile)}
                  className="inline-flex items-center justify-center space-x-1.5 px-4 py-2.5 rounded-xl bg-indigo-600 hover:bg-indigo-700 text-white text-xs font-black disabled:opacity-50"
                >
                  {submitting ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <RefreshCw className="w-3.5 h-3.5" />}
                  <span>{needsReconcile ? 'Reconcile Access' : 'Provision Firebase Access'}</span>
                </button>
              )}

              {(state === 'PENDING_ACTIVATION' || state === 'ACTIVE') && (
                <button
                  type="button"
                  disabled={submitting || suspended}
                  onClick={handleSendRecoveryEmail}
                  className="inline-flex items-center justify-center space-x-1.5 px-4 py-2.5 rounded-xl bg-blue-50 hover:bg-blue-100 text-blue-800 border border-blue-200 text-xs font-bold disabled:opacity-50"
                >
                  <Mail className="w-3.5 h-3.5" />
                  <span>Send Guardian Reset Email</span>
                </button>
              )}

              {state !== 'NOT_PROVISIONED' && (
                <button
                  type="button"
                  disabled={submitting}
                  onClick={() => handleToggleSuspension(!suspended)}
                  className={`inline-flex items-center justify-center space-x-1.5 px-4 py-2.5 rounded-xl text-xs font-black border disabled:opacity-50 ${
                    suspended
                      ? 'bg-emerald-50 hover:bg-emerald-100 text-emerald-800 border-emerald-200'
                      : 'bg-rose-50 hover:bg-rose-100 text-rose-800 border-rose-200'
                  }`}
                >
                  {suspended ? <PlayCircle className="w-3.5 h-3.5" /> : <PauseCircle className="w-3.5 h-3.5" />}
                  <span>{suspended ? 'Unsuspend Sign-In' : 'Suspend Sign-In'}</span>
                </button>
              )}
            </div>
          </div>
        )}
      </div>
    </div>
  );
}

