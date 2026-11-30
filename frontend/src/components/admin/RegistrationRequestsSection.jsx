/**
 * RegistrationRequestsSection — Project Nirmaan (Phase 2)
 *
 * Displays pending self-registration requests for Teacher, Therapist, and Parent roles.
 * Allows platform administrators to review, approve, or reject applicants with confirmation.
 */

import React, { useState, useEffect, useCallback } from 'react';
import {
  fetchRegistrationRequests,
  approveRegistrationRequest,
  rejectRegistrationRequest,
} from '../../services/api';
import {
  UserCheck,
  CheckCircle2,
  XCircle,
  AlertCircle,
  Clock,
  RefreshCw,
  Loader2,
  ShieldAlert,
} from 'lucide-react';

const ROLE_STYLES = {
  teacher: 'bg-blue-50 text-blue-700 border-blue-200',
  therapist: 'bg-purple-50 text-purple-700 border-purple-200',
  parent: 'bg-emerald-50 text-emerald-700 border-emerald-200',
};

const STATUS_BADGES = {
  pending: {
    label: 'Pending Approval',
    style: 'bg-amber-50 text-amber-700 border-amber-200',
    icon: Clock,
  },
  approved: {
    label: 'Approved',
    style: 'bg-emerald-50 text-emerald-700 border-emerald-200',
    icon: CheckCircle2,
  },
  rejected: {
    label: 'Declined',
    style: 'bg-slate-100 text-slate-600 border-slate-200',
    icon: XCircle,
  },
};

export default function RegistrationRequestsSection({ onUserApproved }) {
  const [requests, setRequests] = useState([]);
  const [isLoading, setIsLoading] = useState(true);
  const [errorMsg, setErrorMsg] = useState('');
  const [successMsg, setSuccessMsg] = useState('');
  const [actionLoadingUid, setActionLoadingUid] = useState(null);

  // Modal confirmation state: { type: 'approve' | 'reject', request: {...} } | null
  const [activeModal, setActiveModal] = useState(null);
  const [rejectReason, setRejectReason] = useState('');

  const loadRequests = useCallback(async () => {
    setIsLoading(true);
    setErrorMsg('');
    try {
      const data = await fetchRegistrationRequests();
      setRequests(data || []);
    } catch (err) {
      setErrorMsg(err.message || 'Unable to load registration requests.');
    } finally {
      setIsLoading(false);
    }
  }, []);

  useEffect(() => {
    loadRequests();
  }, [loadRequests]);

  const handleConfirmApprove = async () => {
    if (!activeModal || activeModal.type !== 'approve') return;
    const { uid, full_name, requested_role } = activeModal.request;

    setActionLoadingUid(uid);
    setErrorMsg('');
    setSuccessMsg('');
    setActiveModal(null);

    try {
      const res = await approveRegistrationRequest(uid);
      setSuccessMsg(
        `Successfully approved ${full_name} as ${requested_role}. Account activated.`
      );
      await loadRequests();
      if (onUserApproved) onUserApproved();
    } catch (err) {
      setErrorMsg(err.message || 'Approval failed. Please try again.');
    } finally {
      setActionLoadingUid(null);
    }
  };

  const handleConfirmReject = async () => {
    if (!activeModal || activeModal.type !== 'reject') return;
    const { uid, full_name } = activeModal.request;

    setActionLoadingUid(uid);
    setErrorMsg('');
    setSuccessMsg('');
    const reason = rejectReason.trim();
    setActiveModal(null);
    setRejectReason('');

    try {
      await rejectRegistrationRequest(uid, reason);
      setSuccessMsg(`Registration request for ${full_name} has been rejected.`);
      await loadRequests();
    } catch (err) {
      setErrorMsg(err.message || 'Rejection failed. Please try again.');
    } finally {
      setActionLoadingUid(null);
    }
  };

  const pendingCount = requests.filter((r) => r.account_status === 'pending').length;

  return (
    <div className="bg-white p-6 sm:p-8 rounded-3xl border border-slate-200 shadow-2xs mb-8">
      {/* Header */}
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-4 mb-6 pb-4 border-b border-slate-100">
        <div>
          <h2 className="text-xl font-black text-slate-900 flex items-center space-x-2">
            <UserCheck className="w-5 h-5 text-blue-600" />
            <span>Registration Requests</span>
            {pendingCount > 0 && (
              <span className="ml-2 bg-amber-100 text-amber-800 text-xs font-black px-2.5 py-0.5 rounded-full">
                {pendingCount} Pending
              </span>
            )}
          </h2>
          <p className="text-xs text-slate-500 mt-1">
            Review self-registration requests from special educators, therapists, and parents.
          </p>
        </div>

        <button
          type="button"
          onClick={loadRequests}
          disabled={isLoading}
          className="inline-flex items-center space-x-1.5 text-xs font-bold text-slate-600 bg-slate-100 hover:bg-slate-200 px-3 py-2 rounded-xl transition-colors disabled:opacity-50 self-start sm:self-center"
          title="Refresh registration requests"
        >
          <RefreshCw className={`w-3.5 h-3.5 ${isLoading ? 'animate-spin' : ''}`} />
          <span>Refresh</span>
        </button>
      </div>

      {/* Notifications */}
      {errorMsg && (
        <div className="mb-4 bg-rose-50 border border-rose-200 text-rose-800 px-4 py-3 rounded-2xl text-xs font-medium flex items-start space-x-2.5">
          <AlertCircle className="w-4 h-4 text-rose-600 shrink-0 mt-0.5" />
          <span>{errorMsg}</span>
        </div>
      )}

      {successMsg && (
        <div className="mb-4 bg-emerald-50 border border-emerald-200 text-emerald-800 px-4 py-3 rounded-2xl text-xs font-medium flex items-start space-x-2.5">
          <CheckCircle2 className="w-4 h-4 text-emerald-600 shrink-0 mt-0.5" />
          <span>{successMsg}</span>
        </div>
      )}

      {/* Content */}
      {isLoading && requests.length === 0 ? (
        <div className="py-12 text-center text-slate-400 flex flex-col items-center justify-center space-y-2">
          <Loader2 className="w-6 h-6 animate-spin text-blue-600" />
          <span className="text-xs font-semibold">Loading registration requests...</span>
        </div>
      ) : requests.length === 0 ? (
        <div className="py-10 text-center text-slate-400 bg-slate-50 rounded-2xl border border-dashed border-slate-200">
          <CheckCircle2 className="w-8 h-8 mx-auto text-emerald-500 mb-2 opacity-80" />
          <p className="text-sm font-bold text-slate-700">No Registration Requests</p>
          <p className="text-xs text-slate-500 mt-0.5">
            There are currently no new registration requests awaiting administrator action.
          </p>
        </div>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full text-left text-sm">
            <thead className="border-b border-slate-200 text-xs font-black uppercase text-slate-400">
              <tr>
                <th className="pb-3">Applicant Name</th>
                <th className="pb-3">Email Address</th>
                <th className="pb-3">Requested Role</th>
                <th className="pb-3">Submitted</th>
                <th className="pb-3">Status</th>
                <th className="pb-3 text-right">Actions</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {requests.map((req) => {
                const isPending = req.account_status === 'pending';
                const statusMeta = STATUS_BADGES[req.account_status] || STATUS_BADGES.pending;
                const StatusIcon = statusMeta.icon;
                const roleBadgeClass =
                  ROLE_STYLES[req.requested_role] || 'bg-slate-100 text-slate-700 border-slate-200';
                const isOperating = actionLoadingUid === req.uid;

                let formattedDate = 'Recent';
                if (req.created_at) {
                  try {
                    formattedDate = new Date(req.created_at * 1000).toLocaleDateString(undefined, {
                      month: 'short',
                      day: 'numeric',
                      year: 'numeric',
                    });
                  } catch (_) {}
                }

                return (
                  <tr key={req.uid} className={isPending ? 'bg-amber-50/20' : ''}>
                    <td className="py-3.5 font-bold text-slate-900">{req.full_name}</td>
                    <td className="py-3.5 text-slate-500 font-mono text-xs">{req.email}</td>
                    <td className="py-3.5">
                      <span
                        className={`text-xs font-extrabold uppercase px-2.5 py-0.5 rounded-full border ${roleBadgeClass}`}
                      >
                        {req.requested_role}
                      </span>
                    </td>
                    <td className="py-3.5 text-xs text-slate-500">{formattedDate}</td>
                    <td className="py-3.5">
                      <span
                        className={`inline-flex items-center space-x-1 text-xs font-bold px-2.5 py-0.5 rounded-full border ${statusMeta.style}`}
                      >
                        <StatusIcon className="w-3.5 h-3.5" />
                        <span>{statusMeta.label}</span>
                      </span>
                    </td>
                    <td className="py-3.5 text-right">
                      {isPending ? (
                        <div className="inline-flex items-center space-x-2">
                          <button
                            type="button"
                            disabled={isOperating}
                            onClick={() => setActiveModal({ type: 'approve', request: req })}
                            className="bg-emerald-600 hover:bg-emerald-700 text-white font-bold text-xs px-3 py-1.5 rounded-xl shadow-xs transition-colors disabled:opacity-50 inline-flex items-center space-x-1"
                          >
                            {isOperating ? (
                              <Loader2 className="w-3.5 h-3.5 animate-spin" />
                            ) : (
                              <CheckCircle2 className="w-3.5 h-3.5" />
                            )}
                            <span>Approve</span>
                          </button>
                          <button
                            type="button"
                            disabled={isOperating}
                            onClick={() => {
                              setRejectReason('');
                              setActiveModal({ type: 'reject', request: req });
                            }}
                            className="bg-slate-100 hover:bg-rose-50 text-slate-600 hover:text-rose-700 font-bold text-xs px-3 py-1.5 rounded-xl border border-slate-200 hover:border-rose-200 transition-colors disabled:opacity-50 inline-flex items-center space-x-1"
                          >
                            <XCircle className="w-3.5 h-3.5" />
                            <span>Reject</span>
                          </button>
                        </div>
                      ) : (
                        <span className="text-xs text-slate-400 font-semibold italic">
                          Processed
                        </span>
                      )}
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}

      {/* Confirmation Modals */}
      {activeModal && (
        <div className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-slate-900/40 backdrop-blur-xs">
          <div className="bg-white rounded-3xl p-6 max-w-md w-full shadow-xl border border-slate-200 animate-in fade-in zoom-in-95 duration-150">
            {activeModal.type === 'approve' ? (
              <div>
                <div className="w-12 h-12 rounded-2xl bg-emerald-100 text-emerald-600 flex items-center justify-center mb-4">
                  <CheckCircle2 className="w-6 h-6" />
                </div>
                <h3 className="text-lg font-black text-slate-900">
                  Approve Registration Request
                </h3>
                <p className="text-sm text-slate-600 mt-2">
                  Are you sure you want to approve{' '}
                  <strong className="text-slate-900">{activeModal.request.full_name}</strong> for
                  the role of{' '}
                  <span className="font-bold text-blue-700 uppercase">
                    {activeModal.request.requested_role}
                  </span>
                  ?
                </p>
                <p className="text-xs text-slate-500 mt-2 bg-slate-50 p-3 rounded-xl border border-slate-100">
                  This will generate their NIRMAAN profile and authorize access to role-scoped
                  dashboards and learners.
                </p>
                <div className="mt-6 flex justify-end space-x-3">
                  <button
                    type="button"
                    onClick={() => setActiveModal(null)}
                    className="px-4 py-2 text-xs font-bold text-slate-600 hover:bg-slate-100 rounded-xl transition-colors"
                  >
                    Cancel
                  </button>
                  <button
                    type="button"
                    onClick={handleConfirmApprove}
                    className="px-4 py-2 text-xs font-bold text-white bg-emerald-600 hover:bg-emerald-700 rounded-xl shadow-xs transition-colors"
                  >
                    Confirm Approval
                  </button>
                </div>
              </div>
            ) : (
              <div>
                <div className="w-12 h-12 rounded-2xl bg-rose-100 text-rose-600 flex items-center justify-center mb-4">
                  <ShieldAlert className="w-6 h-6" />
                </div>
                <h3 className="text-lg font-black text-slate-900">
                  Decline Registration Request
                </h3>
                <p className="text-sm text-slate-600 mt-2">
                  Are you sure you want to decline the registration request for{' '}
                  <strong className="text-slate-900">{activeModal.request.full_name}</strong> (
                  {activeModal.request.email})?
                </p>
                <div className="mt-4">
                  <label className="block text-xs font-bold text-slate-700 mb-1">
                    Reason for decline (optional audit note):
                  </label>
                  <textarea
                    rows={2}
                    value={rejectReason}
                    onChange={(e) => setRejectReason(e.target.value)}
                    placeholder="e.g. Identity could not be verified by institutional coordinator."
                    className="w-full text-xs p-3 rounded-xl border border-slate-200 focus:outline-none focus:ring-2 focus:ring-rose-500/20 focus:border-rose-500"
                  />
                </div>
                <div className="mt-6 flex justify-end space-x-3">
                  <button
                    type="button"
                    onClick={() => {
                      setActiveModal(null);
                      setRejectReason('');
                    }}
                    className="px-4 py-2 text-xs font-bold text-slate-600 hover:bg-slate-100 rounded-xl transition-colors"
                  >
                    Cancel
                  </button>
                  <button
                    type="button"
                    onClick={handleConfirmReject}
                    className="px-4 py-2 text-xs font-bold text-white bg-rose-600 hover:bg-rose-700 rounded-xl shadow-xs transition-colors"
                  >
                    Confirm Decline
                  </button>
                </div>
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
