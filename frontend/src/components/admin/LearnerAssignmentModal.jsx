import React, { useState, useEffect, useMemo } from 'react';
import { updateChildAssignments } from '../../services/api';
import { UserCog, X, AlertCircle, ArrowRight, Loader2 } from 'lucide-react';

export default function LearnerAssignmentModal({
  isOpen,
  learner = null,
  users = [],
  onClose,
  onSuccess,
}) {
  const [teacherId, setTeacherId] = useState('');
  const [therapistId, setTherapistId] = useState('');
  const [parentId, setParentId] = useState('');
  const [reason, setReason] = useState('');
  const [submitting, setSubmitting] = useState(false);
  const [errorMsg, setErrorMsg] = useState('');

  useEffect(() => {
    if (!isOpen || !learner) return;
    setErrorMsg('');
    setTeacherId(learner.teacher_id || '');
    setTherapistId(learner.therapist_id || '');
    setParentId(learner.parent_id || '');
    setReason('');
  }, [isOpen, learner]);

  const teachers = useMemo(() => users.filter((u) => u.role === 'teacher'), [users]);
  const therapists = useMemo(() => users.filter((u) => u.role === 'therapist'), [users]);
  const parents = useMemo(() => users.filter((u) => u.role === 'parent'), [users]);

  const resolveName = (uid) => {
    if (!uid) return 'Unassigned';
    const match = users.find((u) => u.user_id === uid);
    return match ? `${match.full_name} (${uid})` : uid;
  };

  if (!isOpen || !learner) return null;

  const hasChanges =
    (teacherId && teacherId !== (learner.teacher_id || '')) ||
    (therapistId && therapistId !== (learner.therapist_id || '')) ||
    (parentId && parentId !== (learner.parent_id || ''));

  const handleSubmit = async (e) => {
    e.preventDefault();
    setErrorMsg('');

    const payload = { reason: reason.trim() || null };
    if (teacherId && teacherId !== (learner.teacher_id || '')) {
      payload.teacher_id = teacherId;
    }
    if (therapistId && therapistId !== (learner.therapist_id || '')) {
      payload.therapist_id = therapistId;
    }
    if (parentId && parentId !== (learner.parent_id || '')) {
      payload.parent_id = parentId;
    }

    if (!payload.teacher_id && !payload.therapist_id && !payload.parent_id) {
      setErrorMsg('Select at least one new role assignment to update.');
      return;
    }

    setSubmitting(true);
    try {
      const updated = await updateChildAssignments(learner.child_id, payload);
      if (onSuccess) onSuccess(updated);
      onClose();
    } catch (err) {
      setErrorMsg(err.message || 'Unable to update assignments.');
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="fixed inset-0 z-50 bg-black/50 backdrop-blur-xs flex items-center justify-center p-4">
      <div className="bg-white rounded-3xl max-w-xl w-full p-6 sm:p-8 shadow-2xl border border-slate-200 max-h-[90vh] overflow-y-auto">
        <div className="flex items-center justify-between mb-4 pb-3 border-b border-slate-100">
          <div className="flex items-center space-x-2 text-indigo-700 font-black text-lg">
            <UserCog className="w-5 h-5" />
            <span>Manage Assignments • {learner.name}</span>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="p-1.5 rounded-xl text-slate-400 hover:text-slate-600 hover:bg-slate-100"
            aria-label="Close modal"
          >
            <X className="w-5 h-5" />
          </button>
        </div>

        <p className="text-xs text-slate-500 mb-4">
          Permanent ID: <span className="font-mono font-bold text-slate-700">{learner.child_id}</span>.
          Reassignments take effect immediately across educator, therapist, and parent rosters and are logged to the operational audit trail.
        </p>

        {errorMsg && (
          <div className="mb-4 bg-rose-50 border border-rose-200 text-rose-800 px-4 py-3 rounded-2xl text-xs font-semibold flex items-start space-x-2.5">
            <AlertCircle className="w-4 h-4 text-rose-600 shrink-0 mt-0.5" />
            <span>{errorMsg}</span>
          </div>
        )}

        <form onSubmit={handleSubmit} className="space-y-4">
          {/* Teacher */}
          <div className="p-3.5 rounded-2xl bg-slate-50 border border-slate-200 space-y-2">
            <div className="flex items-center justify-between text-xs">
              <span className="font-bold uppercase text-slate-600">Special Educator (Teacher)</span>
              <span className="text-slate-500">Current: {resolveName(learner.teacher_id)}</span>
            </div>
            <select
              value={teacherId}
              onChange={(e) => setTeacherId(e.target.value)}
              className="w-full p-2.5 rounded-xl border border-slate-300 text-xs font-semibold text-slate-900 bg-white focus:ring-2 focus:ring-indigo-500 focus:outline-none"
            >
              <option value="">-- Select Teacher --</option>
              {teachers.map((u) => (
                <option key={u.user_id} value={u.user_id}>
                  {u.full_name} ({u.user_id})
                </option>
              ))}
            </select>
            {teacherId && teacherId !== (learner.teacher_id || '') && (
              <div className="text-[11px] font-semibold text-indigo-700 flex items-center space-x-1">
                <span>{learner.teacher_id || 'Unassigned'}</span>
                <ArrowRight className="w-3 h-3" />
                <span>{teacherId}</span>
              </div>
            )}
          </div>

          {/* Therapist */}
          <div className="p-3.5 rounded-2xl bg-slate-50 border border-slate-200 space-y-2">
            <div className="flex items-center justify-between text-xs">
              <span className="font-bold uppercase text-slate-600">Therapist</span>
              <span className="text-slate-500">Current: {resolveName(learner.therapist_id)}</span>
            </div>
            <select
              value={therapistId}
              onChange={(e) => setTherapistId(e.target.value)}
              className="w-full p-2.5 rounded-xl border border-slate-300 text-xs font-semibold text-slate-900 bg-white focus:ring-2 focus:ring-indigo-500 focus:outline-none"
            >
              <option value="">-- Select Therapist --</option>
              {therapists.map((u) => (
                <option key={u.user_id} value={u.user_id}>
                  {u.full_name} ({u.user_id})
                </option>
              ))}
            </select>
            {therapistId && therapistId !== (learner.therapist_id || '') && (
              <div className="text-[11px] font-semibold text-indigo-700 flex items-center space-x-1">
                <span>{learner.therapist_id || 'Unassigned'}</span>
                <ArrowRight className="w-3 h-3" />
                <span>{therapistId}</span>
              </div>
            )}
          </div>

          {/* Parent */}
          <div className="p-3.5 rounded-2xl bg-slate-50 border border-slate-200 space-y-2">
            <div className="flex items-center justify-between text-xs">
              <span className="font-bold uppercase text-slate-600">Parent / Guardian Account</span>
              <span className="text-slate-500">Current: {resolveName(learner.parent_id)}</span>
            </div>
            <select
              value={parentId}
              onChange={(e) => setParentId(e.target.value)}
              className="w-full p-2.5 rounded-xl border border-slate-300 text-xs font-semibold text-slate-900 bg-white focus:ring-2 focus:ring-indigo-500 focus:outline-none"
            >
              <option value="">-- Select Parent --</option>
              {parents.map((u) => (
                <option key={u.user_id} value={u.user_id}>
                  {u.full_name} ({u.user_id})
                </option>
              ))}
            </select>
            {parentId && parentId !== (learner.parent_id || '') && (
              <div className="text-[11px] font-semibold text-indigo-700 flex items-center space-x-1">
                <span>{learner.parent_id || 'Unassigned'}</span>
                <ArrowRight className="w-3 h-3" />
                <span>{parentId}</span>
              </div>
            )}
          </div>

          <div>
            <label className="block text-xs font-bold uppercase text-slate-600 mb-1">
              Operational Reason Code (Optional, logged in audit trail)
            </label>
            <select
              value={reason}
              onChange={(e) => setReason(e.target.value)}
              className="w-full p-3 rounded-2xl border border-slate-300 text-xs font-semibold text-slate-900 bg-white focus:ring-2 focus:ring-indigo-500 focus:outline-none"
            >
              <option value="">Select operational reason (optional)</option>
              <option value="STAFF_REASSIGNED">Staff Reassigned</option>
              <option value="TERM_REALLOCATION">Term Reallocation</option>
              <option value="CASELOAD_BALANCING">Caseload Balancing</option>
              <option value="CORRECTION">Administrative Correction</option>
            </select>
          </div>

          <div className="pt-2 flex items-center space-x-3">
            <button
              type="button"
              onClick={onClose}
              disabled={submitting}
              className="flex-1 py-3 bg-slate-100 hover:bg-slate-200 text-slate-700 font-bold rounded-2xl text-sm"
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={submitting || !hasChanges}
              className="flex-1 py-3 bg-indigo-600 hover:bg-indigo-700 text-white font-black rounded-2xl text-sm shadow-md inline-flex items-center justify-center space-x-2 disabled:opacity-50"
            >
              {submitting && <Loader2 className="w-4 h-4 animate-spin" />}
              <span>{submitting ? 'Updating...' : 'Save Assignments'}</span>
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}

