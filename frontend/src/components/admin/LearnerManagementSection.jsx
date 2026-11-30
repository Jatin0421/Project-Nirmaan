import React, { useState, useEffect, useMemo, useCallback } from 'react';
import { fetchChildren, updateChildStatus } from '../../services/api';
import LearnerFormModal from './LearnerFormModal';
import LearnerAssignmentModal from './LearnerAssignmentModal';
import ChildAuthStatusModal from './ChildAuthStatusModal';
import LearnerAssignmentsPanel from '../common/LearnerAssignmentsPanel';
import {
  Users,
  UserPlus,
  Search,
  Edit3,
  UserCog,
  Power,
  RefreshCw,
  CheckCircle2,
  XCircle,
  AlertCircle,
  Loader2,
  FileText,
  KeyRound,
  Gamepad2,
  X,
} from 'lucide-react';

export default function LearnerManagementSection({
  users = [],
  onRosterUpdated = null,
  onViewAuditForChild = null,
}) {
  const [learners, setLearners] = useState([]);
  const [includeInactive, setIncludeInactive] = useState(true);
  const [searchQuery, setSearchQuery] = useState('');
  const [statusFilter, setStatusFilter] = useState('all'); // 'all' | 'active' | 'inactive'
  const [loading, setLoading] = useState(true);
  const [errorMsg, setErrorMsg] = useState('');
  const [successMsg, setSuccessMsg] = useState('');

  // Modal states
  const [formModal, setFormModal] = useState({ isOpen: false, mode: 'create', learner: null });
  const [assignModal, setAssignModal] = useState({ isOpen: false, learner: null });
  const [activityModal, setActivityModal] = useState({ isOpen: false, learner: null });
  const [authModal, setAuthModal] = useState({ isOpen: false, learner: null });
  const [statusModal, setStatusModal] = useState({ isOpen: false, learner: null, targetActive: false });
  const [statusReason, setStatusReason] = useState('');
  const [statusSubmitting, setStatusSubmitting] = useState(false);

  const loadLearners = useCallback(async () => {
    setLoading(true);
    setErrorMsg('');
    try {
      const data = await fetchChildren('', '', includeInactive);
      setLearners(Array.isArray(data) ? data : []);
    } catch (err) {
      setErrorMsg(err.message || 'Unable to load learner profiles.');
    } finally {
      setLoading(false);
    }
  }, [includeInactive]);

  useEffect(() => {
    loadLearners();
  }, [loadLearners]);

  const userNameMap = useMemo(() => {
    const map = {};
    users.forEach((u) => {
      map[u.user_id] = u.full_name;
    });
    return map;
  }, [users]);

  const formatStaffLabel = (uid) => {
    if (!uid) return 'Unassigned';
    return userNameMap[uid] ? `${userNameMap[uid]} (${uid})` : uid;
  };

  const filteredLearners = useMemo(() => {
    const q = searchQuery.trim().toLowerCase();
    return learners.filter((child) => {
      if (statusFilter === 'active' && child.is_active === false) return false;
      if (statusFilter === 'inactive' && child.is_active !== false) return false;
      if (!q) return true;
      const haystack = [
        child.name,
        child.child_id,
        child.teacher_id,
        child.therapist_id,
        child.parent_id,
        ...(child.support_context || []),
      ]
        .filter(Boolean)
        .join(' ')
        .toLowerCase();
      return haystack.includes(q);
    });
  }, [learners, searchQuery, statusFilter]);

  const handleFormSuccess = async (saved, mode) => {
    setSuccessMsg(
      mode === 'edit'
        ? `Updated profile for ${saved.name} (${saved.child_id}).`
        : `Registered learner ${saved.name} with permanent ID ${saved.child_id}.`
    );
    await loadLearners();
    if (onRosterUpdated) onRosterUpdated();
  };

  const handleAssignmentSuccess = async (updated) => {
    setSuccessMsg(`Updated staff/parent assignments for ${updated.name} (${updated.child_id}).`);
    await loadLearners();
    if (onRosterUpdated) onRosterUpdated();
  };

  const handleConfirmStatusChange = async (e) => {
    e.preventDefault();
    if (!statusModal.learner) return;
    setStatusSubmitting(true);
    setErrorMsg('');
    setSuccessMsg('');
    try {
      const updated = await updateChildStatus(statusModal.learner.child_id, {
        is_active: statusModal.targetActive,
        reason: statusReason.trim() || null,
      });
      setSuccessMsg(
        updated.is_active
          ? `Reactivated learner ${updated.name} (${updated.child_id}). Access restored.`
          : `Deactivated learner ${updated.name} (${updated.child_id}). Historical records preserved.`
      );
      setStatusModal({ isOpen: false, learner: null, targetActive: false });
      setStatusReason('');
      await loadLearners();
      if (onRosterUpdated) onRosterUpdated();
    } catch (err) {
      setErrorMsg(err.message || 'Unable to update learner status.');
    } finally {
      setStatusSubmitting(false);
    }
  };

  const activeCount = learners.filter((c) => c.is_active !== false).length;
  const inactiveCount = learners.filter((c) => c.is_active === false).length;

  return (
    <div className="bg-white p-6 sm:p-8 rounded-3xl border border-slate-200 shadow-2xs mb-8">
      {/* Header */}
      <div className="flex flex-col lg:flex-row lg:items-center justify-between gap-4 mb-6 pb-4 border-b border-slate-100">
        <div>
          <h2 className="text-xl font-black text-slate-900 flex items-center space-x-2">
            <Users className="w-5 h-5 text-emerald-600" />
            <span>Central Learner Management</span>
            <span className="ml-2 bg-emerald-50 text-emerald-700 border border-emerald-200 text-xs font-extrabold px-2.5 py-0.5 rounded-full">
              {activeCount} Active
            </span>
            {inactiveCount > 0 && (
              <span className="bg-slate-100 text-slate-600 border border-slate-200 text-xs font-extrabold px-2.5 py-0.5 rounded-full">
                {inactiveCount} Inactive
              </span>
            )}
          </h2>
          <p className="text-xs text-slate-500 mt-1">
            Admin-controlled learner registration, DOB age computation, role-validated assignments, and lifecycle controls.
          </p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <button
            type="button"
            onClick={loadLearners}
            disabled={loading}
            className="inline-flex items-center space-x-1.5 text-xs font-bold text-slate-600 bg-slate-100 hover:bg-slate-200 px-3 py-2.5 rounded-xl transition-colors disabled:opacity-50"
          >
            <RefreshCw className={`w-3.5 h-3.5 ${loading ? 'animate-spin' : ''}`} />
            <span>Refresh</span>
          </button>
          <button
            type="button"
            onClick={() => setFormModal({ isOpen: true, mode: 'create', learner: null })}
            className="inline-flex items-center space-x-1.5 text-xs font-black text-white bg-blue-600 hover:bg-blue-700 px-4 py-2.5 rounded-xl shadow-xs transition-colors"
          >
            <UserPlus className="w-4 h-4" />
            <span>Register New Learner</span>
          </button>
        </div>
      </div>

      {/* Filters */}
      <div className="flex flex-col md:flex-row md:items-center justify-between gap-3 mb-5">
        <div className="relative flex-1 max-w-md">
          <Search className="w-4 h-4 text-slate-400 absolute left-3.5 top-1/2 -translate-y-1/2" />
          <input
            type="text"
            value={searchQuery}
            onChange={(e) => setSearchQuery(e.target.value)}
            placeholder="Search by learner name, Child ID, staff ID, or support context..."
            className="w-full pl-10 pr-4 py-2.5 rounded-2xl border border-slate-200 text-xs font-semibold text-slate-900 bg-slate-50 focus:bg-white focus:ring-2 focus:ring-blue-500 focus:outline-none"
          />
        </div>

        <div className="flex flex-wrap items-center gap-3">
          <div className="inline-flex rounded-xl bg-slate-100 p-1 text-xs font-bold">
            {['all', 'active', 'inactive'].map((f) => (
              <button
                key={f}
                type="button"
                onClick={() => setStatusFilter(f)}
                className={`px-3 py-1.5 rounded-lg capitalize transition-colors ${
                  statusFilter === f
                    ? 'bg-white text-slate-900 shadow-2xs'
                    : 'text-slate-500 hover:text-slate-700'
                }`}
              >
                {f}
              </button>
            ))}
          </div>

          <label className="inline-flex items-center space-x-2 text-xs font-semibold text-slate-600 cursor-pointer">
            <input
              type="checkbox"
              checked={includeInactive}
              onChange={(e) => setIncludeInactive(e.target.checked)}
              className="rounded text-blue-600 focus:ring-0"
            />
            <span>Include deactivated</span>
          </label>
        </div>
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

      {/* Roster Table */}
      {loading && learners.length === 0 ? (
        <div className="py-12 text-center text-slate-400 flex flex-col items-center space-y-2">
          <Loader2 className="w-6 h-6 animate-spin text-blue-600" />
          <span className="text-xs font-semibold">Loading learner profiles...</span>
        </div>
      ) : filteredLearners.length === 0 ? (
        <div className="py-10 text-center text-slate-500 bg-slate-50 rounded-2xl border border-dashed border-slate-200">
          <Users className="w-8 h-8 mx-auto text-slate-400 mb-2" />
          <p className="text-sm font-bold text-slate-700">No Matching Learner Profiles</p>
          <p className="text-xs text-slate-500 mt-0.5">
            Adjust filters or register a new learner using the button above.
          </p>
        </div>
      ) : (
        <div className="overflow-x-auto">
          <table className="w-full text-left text-xs">
            <thead className="border-b border-slate-200 font-black uppercase text-slate-400">
              <tr>
                <th className="pb-3 pr-3">Learner</th>
                <th className="pb-3 pr-3">Age / DOB</th>
                <th className="pb-3 pr-3">Support Context</th>
                <th className="pb-3 pr-3">Assignments</th>
                <th className="pb-3 pr-3">Status</th>
                <th className="pb-3 text-right">Actions</th>
              </tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {filteredLearners.map((child) => {
                const isActive = child.is_active !== false;
                return (
                  <tr key={child.child_id} className={!isActive ? 'bg-slate-50/70 opacity-80' : ''}>
                    <td className="py-3.5 pr-3">
                      <div className="font-bold text-sm text-slate-900">{child.name}</div>
                      <div className="font-mono text-[11px] text-slate-500">{child.child_id}</div>
                    </td>
                    <td className="py-3.5 pr-3 whitespace-nowrap">
                      <div className="font-bold text-slate-800">{child.age} yrs</div>
                      <div className="text-[11px] text-slate-500">{child.dob || 'DOB not set'}</div>
                    </td>
                    <td className="py-3.5 pr-3">
                      <div className="flex flex-wrap gap-1 max-w-xs">
                        {Array.isArray(child.support_context) && child.support_context.length > 0 ? (
                          child.support_context.map((ctx) => (
                            <span
                              key={ctx}
                              className="bg-blue-50 text-blue-700 border border-blue-100 font-semibold px-2 py-0.5 rounded-full text-[11px]"
                            >
                              {ctx}
                            </span>
                          ))
                        ) : (
                          <span className="text-slate-400">None listed</span>
                        )}
                      </div>
                    </td>
                    <td className="py-3.5 pr-3 space-y-1 text-[11px]">
                      <div>
                        <span className="font-bold text-slate-500">Teacher:</span>{' '}
                        <span className="text-slate-800 font-medium">
                          {formatStaffLabel(child.teacher_id)}
                        </span>
                      </div>
                      <div>
                        <span className="font-bold text-slate-500">Therapist:</span>{' '}
                        <span className="text-slate-800 font-medium">
                          {formatStaffLabel(child.therapist_id)}
                        </span>
                      </div>
                      <div>
                        <span className="font-bold text-slate-500">Parent:</span>{' '}
                        <span className="text-slate-800 font-medium">
                          {formatStaffLabel(child.parent_id)}
                        </span>
                      </div>
                    </td>
                    <td className="py-3.5 pr-3 whitespace-nowrap">
                      <div className="flex flex-col gap-1 items-start">
                        {isActive ? (
                          <span className="inline-flex items-center space-x-1 bg-emerald-50 text-emerald-700 border border-emerald-200 font-bold px-2.5 py-0.5 rounded-full">
                            <CheckCircle2 className="w-3.5 h-3.5" />
                            <span>Active</span>
                          </span>
                        ) : (
                          <span className="inline-flex items-center space-x-1 bg-slate-100 text-slate-600 border border-slate-300 font-bold px-2.5 py-0.5 rounded-full">
                            <XCircle className="w-3.5 h-3.5" />
                            <span>Deactivated</span>
                          </span>
                        )}
                        <span
                          className={`text-[10px] font-bold px-2 py-0.5 rounded-full border ${
                            child.auth_suspended
                              ? 'bg-rose-50 text-rose-700 border-rose-200'
                              : child.auth_provisioning_state === 'ACTIVE'
                              ? 'bg-indigo-50 text-indigo-700 border-indigo-200'
                              : child.auth_provisioning_state === 'PENDING_ACTIVATION'
                              ? 'bg-blue-50 text-blue-700 border-blue-200'
                              : 'bg-slate-50 text-slate-600 border-slate-200'
                          }`}
                        >
                          {child.auth_suspended
                            ? 'Sign-In Suspended'
                            : `Auth: ${child.auth_provisioning_state || 'NOT_PROVISIONED'}`}
                        </span>
                      </div>
                    </td>
                    <td className="py-3.5 text-right whitespace-nowrap">
                      <div className="inline-flex items-center space-x-1.5">
                        <button
                          type="button"
                          onClick={() => setAuthModal({ isOpen: true, learner: child })}
                          className="p-2 rounded-xl bg-slate-100 hover:bg-indigo-50 text-slate-700 hover:text-indigo-700 transition-colors"
                          title="Manage Firebase learner sign-in & activation"
                        >
                          <KeyRound className="w-3.5 h-3.5" />
                        </button>
                        <button
                          type="button"
                          onClick={() =>
                            setFormModal({ isOpen: true, mode: 'edit', learner: child })
                          }
                          className="p-2 rounded-xl bg-slate-100 hover:bg-blue-50 text-slate-700 hover:text-blue-700 transition-colors"
                          title="Edit learner profile"
                        >
                          <Edit3 className="w-3.5 h-3.5" />
                        </button>
                        <button
                          type="button"
                          onClick={() => setAssignModal({ isOpen: true, learner: child })}
                          className="p-2 rounded-xl bg-slate-100 hover:bg-indigo-50 text-slate-700 hover:text-indigo-700 transition-colors"
                          title="Manage staff & parent assignments"
                        >
                          <UserCog className="w-3.5 h-3.5" />
                        </button>
                        <button
                          type="button"
                          onClick={() => setActivityModal({ isOpen: true, learner: child })}
                          className="p-2 rounded-xl bg-slate-100 hover:bg-amber-50 text-slate-700 hover:text-amber-700 transition-colors"
                          title="Manage learning & practice assignments"
                        >
                          <Gamepad2 className="w-3.5 h-3.5" />
                        </button>
                        <button
                          type="button"
                          onClick={() => {
                            setStatusReason('');
                            setStatusModal({
                              isOpen: true,
                              learner: child,
                              targetActive: !isActive,
                            });
                          }}
                          className={`p-2 rounded-xl transition-colors ${
                            isActive
                              ? 'bg-slate-100 hover:bg-rose-50 text-slate-700 hover:text-rose-700'
                              : 'bg-emerald-50 hover:bg-emerald-100 text-emerald-700'
                          }`}
                          title={isActive ? 'Deactivate learner' : 'Reactivate learner'}
                        >
                          <Power className="w-3.5 h-3.5" />
                        </button>
                        {onViewAuditForChild && (
                          <button
                            type="button"
                            onClick={() => onViewAuditForChild(child.child_id)}
                            className="p-2 rounded-xl bg-slate-100 hover:bg-slate-200 text-slate-600 transition-colors"
                            title="Filter audit logs for this learner"
                          >
                            <FileText className="w-3.5 h-3.5" />
                          </button>
                        )}
                      </div>
                    </td>
                  </tr>
                );
              })}
            </tbody>
          </table>
        </div>
      )}

      {/* Modals */}
      <LearnerFormModal
        isOpen={formModal.isOpen}
        mode={formModal.mode}
        learner={formModal.learner}
        users={users}
        onClose={() => setFormModal({ isOpen: false, mode: 'create', learner: null })}
        onSuccess={handleFormSuccess}
      />

      <LearnerAssignmentModal
        isOpen={assignModal.isOpen}
        learner={assignModal.learner}
        users={users}
        onClose={() => setAssignModal({ isOpen: false, learner: null })}
        onSuccess={handleAssignmentSuccess}
      />

      <ChildAuthStatusModal
        isOpen={authModal.isOpen}
        learner={authModal.learner}
        parentEmail={authModal.learner?.guardian_notification_email || ''}
        onClose={() => setAuthModal({ isOpen: false, learner: null })}
        onUpdated={async () => {
          await loadLearners();
          if (onRosterUpdated) onRosterUpdated();
        }}
      />

      {/* Deactivate / Reactivate Confirmation Modal */}
      {statusModal.isOpen && statusModal.learner && (
        <div className="fixed inset-0 z-50 bg-black/50 backdrop-blur-xs flex items-center justify-center p-4">
          <div className="bg-white rounded-3xl max-w-md w-full p-6 shadow-2xl border border-slate-200">
            <div className="flex items-center justify-between mb-3">
              <h3
                className={`font-black text-base flex items-center space-x-2 ${
                  statusModal.targetActive ? 'text-emerald-700' : 'text-rose-700'
                }`}
              >
                <Power className="w-5 h-5" />
                <span>
                  {statusModal.targetActive ? 'Reactivate Learner' : 'Deactivate Learner'}
                </span>
              </h3>
              <button
                type="button"
                onClick={() => setStatusModal({ isOpen: false, learner: null, targetActive: false })}
                className="p-1 rounded-xl text-slate-400 hover:text-slate-600"
              >
                <X className="w-5 h-5" />
              </button>
            </div>

            <p className="text-xs text-slate-600 mb-4">
              {statusModal.targetActive
                ? `Reactivating ${statusModal.learner.name} (${statusModal.learner.child_id}) will restore access for assigned teachers, therapists, parents, and the learner account.`
                : `Deactivating ${statusModal.learner.name} (${statusModal.learner.child_id}) blocks active access across child, teacher, therapist, and parent dashboards. All historical attempts, assessments, and recommendations are strictly preserved.`}
            </p>

            <form onSubmit={handleConfirmStatusChange} className="space-y-4">
              <div>
                <label className="block text-xs font-bold uppercase text-slate-600 mb-1">
                  Operational Reason Code (Optional, logged in audit trail)
                </label>
                <select
                  value={statusReason}
                  onChange={(e) => setStatusReason(e.target.value)}
                  className="w-full p-3 rounded-2xl border border-slate-300 text-xs font-semibold text-slate-900 bg-white focus:ring-2 focus:ring-blue-500 focus:outline-none"
                >
                  <option value="">Select operational reason (optional)</option>
                  {statusModal.targetActive ? (
                    <>
                      <option value="LEARNER_RETURNED">Learner Returned</option>
                      <option value="CORRECTION">Administrative Correction</option>
                    </>
                  ) : (
                    <>
                      <option value="TEMPORARY_LEAVE">Temporary Leave</option>
                      <option value="PROGRAM_COMPLETED">Program Completed</option>
                      <option value="ADMINISTRATIVE_HOLD">Administrative Hold</option>
                      <option value="CORRECTION">Administrative Correction</option>
                    </>
                  )}
                </select>
              </div>

              <div className="flex items-center space-x-3">
                <button
                  type="button"
                  onClick={() =>
                    setStatusModal({ isOpen: false, learner: null, targetActive: false })
                  }
                  className="flex-1 py-2.5 bg-slate-100 hover:bg-slate-200 text-slate-700 font-bold rounded-2xl text-xs"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  disabled={statusSubmitting}
                  className={`flex-1 py-2.5 text-white font-black rounded-2xl text-xs shadow-sm inline-flex items-center justify-center space-x-1.5 disabled:opacity-50 ${
                    statusModal.targetActive
                      ? 'bg-emerald-600 hover:bg-emerald-700'
                      : 'bg-rose-600 hover:bg-rose-700'
                  }`}
                >
                  {statusSubmitting && <Loader2 className="w-3.5 h-3.5 animate-spin" />}
                  <span>
                    {statusSubmitting
                      ? 'Updating...'
                      : statusModal.targetActive
                      ? 'Confirm Reactivation'
                      : 'Confirm Deactivation'}
                  </span>
                </button>
              </div>
            </form>
          </div>
        </div>
      )}
      {/* Activity Assignments Modal */}
      {activityModal.isOpen && activityModal.learner && (
        <div className="fixed inset-0 z-50 flex items-center justify-center p-4 bg-slate-900/60 backdrop-blur-xs">
          <div className="bg-white rounded-3xl max-w-4xl w-full max-h-[90vh] overflow-y-auto p-6 shadow-2xl border border-slate-200">
            <div className="flex items-center justify-between pb-4 border-b border-slate-100 mb-6">
              <div>
                <span className="text-xs font-bold text-amber-700 uppercase tracking-wider">
                  Practice & Curriculum Management
                </span>
                <h3 className="text-xl font-black text-slate-900">
                  Activity Assignments — {activityModal.learner.name}
                </h3>
                <p className="text-xs text-slate-500 font-mono mt-0.5">
                  Learner ID: {activityModal.learner.child_id}
                </p>
              </div>
              <button
                type="button"
                onClick={() => setActivityModal({ isOpen: false, learner: null })}
                className="p-2 rounded-xl bg-slate-100 hover:bg-slate-200 text-slate-600 transition-colors"
                title="Close assignments dialog"
              >
                <X className="w-5 h-5" />
              </button>
            </div>

            <LearnerAssignmentsPanel
              child={activityModal.learner}
              onAssignmentsUpdated={async () => {
                await loadLearners();
                if (onRosterUpdated) onRosterUpdated();
              }}
            />
          </div>
        </div>
      )}
    </div>
  );
}

