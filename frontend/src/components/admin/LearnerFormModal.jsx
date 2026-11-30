import React, { useState, useEffect, useMemo } from 'react';
import { createChild, updateChildProfile } from '../../services/api';
import { UserPlus, Edit3, X, AlertCircle, Calendar, Loader2 } from 'lucide-react';

const SUPPORT_CONTEXT_OPTIONS = [
  'Autism Spectrum Disorder',
  'ADHD',
  'Down Syndrome',
  'Dyslexia',
  'Dysgraphia',
  'Dyscalculia',
  'Amblyopia / Visual-Motor',
];

function computePreviewAge(dobStr) {
  if (!dobStr || !/^\d{4}-\d{2}-\d{2}$/.test(dobStr)) return null;
  const [y, m, d] = dobStr.split('-').map(Number);
  const today = new Date();
  let age = today.getFullYear() - y;
  if (today.getMonth() + 1 < m || (today.getMonth() + 1 === m && today.getDate() < d)) {
    age -= 1;
  }
  return age >= 0 ? age : null;
}

export default function LearnerFormModal({
  isOpen,
  mode = 'create',
  learner = null,
  users = [],
  onClose,
  onSuccess,
}) {
  const [fullName, setFullName] = useState('');
  const [dob, setDob] = useState('');
  const [supportContext, setSupportContext] = useState([]);
  const [teacherId, setTeacherId] = useState('');
  const [therapistId, setTherapistId] = useState('');
  const [parentId, setParentId] = useState('');
  const [guardianContact, setGuardianContact] = useState('');
  const [interestsText, setInterestsText] = useState('');
  const [initialObservations, setInitialObservations] = useState('');
  const [submitting, setSubmitting] = useState(false);
  const [errorMsg, setErrorMsg] = useState('');

  useEffect(() => {
    if (!isOpen) return;
    setErrorMsg('');
    if (mode === 'edit' && learner) {
      setFullName(learner.name || '');
      setDob(learner.dob || '');
      setSupportContext(Array.isArray(learner.support_context) ? learner.support_context : []);
      setTeacherId(learner.teacher_id || '');
      setTherapistId(learner.therapist_id || '');
      setParentId(learner.parent_id || '');
      setGuardianContact(learner.guardian_contact || '');
      setInterestsText(Array.isArray(learner.interests) ? learner.interests.join(', ') : '');
      setInitialObservations(learner.initial_observations || '');
    } else {
      setFullName('');
      setDob('');
      setSupportContext([]);
      setTeacherId('');
      setTherapistId('');
      setParentId('');
      setGuardianContact('');
      setInterestsText('');
      setInitialObservations('');
    }
  }, [isOpen, mode, learner]);

  const teachers = useMemo(() => users.filter((u) => u.role === 'teacher'), [users]);
  const therapists = useMemo(() => users.filter((u) => u.role === 'therapist'), [users]);
  const parents = useMemo(() => users.filter((u) => u.role === 'parent'), [users]);

  const previewAge = useMemo(() => computePreviewAge(dob), [dob]);
  const todayIso = useMemo(() => new Date().toISOString().slice(0, 10), []);

  if (!isOpen) return null;

  const toggleContext = (ctx) => {
    setSupportContext((prev) =>
      prev.includes(ctx) ? prev.filter((item) => item !== ctx) : [...prev, ctx]
    );
  };

  const handleSubmit = async (e) => {
    e.preventDefault();
    setErrorMsg('');

    const trimmedName = fullName.trim();
    if (!trimmedName) {
      setErrorMsg('Learner full name is required.');
      return;
    }
    if (mode === 'create' && !dob) {
      setErrorMsg('Date of birth is required.');
      return;
    }
    if (dob && dob > todayIso) {
      setErrorMsg('Date of birth cannot be in the future.');
      return;
    }

    const parsedInterests = interestsText
      .split(',')
      .map((s) => s.trim())
      .filter(Boolean);

    setSubmitting(true);
    try {
      let saved;
      if (mode === 'edit' && learner) {
        const payload = {
          full_name: trimmedName,
          support_context: supportContext,
          guardian_contact: guardianContact.trim() || null,
          interests: parsedInterests,
          initial_observations: initialObservations.trim() || null,
        };
        if (dob) {
          payload.dob = dob;
        }
        saved = await updateChildProfile(learner.child_id, payload);
      } else {
        const payload = {
          full_name: trimmedName,
          dob,
          support_context: supportContext,
          teacher_id: teacherId || null,
          therapist_id: therapistId || null,
          parent_id: parentId || null,
          guardian_contact: guardianContact.trim() || null,
          interests: parsedInterests,
          initial_observations: initialObservations.trim() || null,
        };
        saved = await createChild(payload);
      }
      if (onSuccess) {
        onSuccess(saved, mode);
      }
      onClose();
    } catch (err) {
      if (err.status === 409) {
        setErrorMsg(
          err.message ||
            'Duplicate learner detected: a learner with the same name and date of birth already exists.'
        );
      } else if (err.status === 400) {
        setErrorMsg(err.message || 'Validation error. Check date of birth and role assignments.');
      } else if (err.status === 403) {
        setErrorMsg(err.message || 'Only Administrators are permitted to perform this action.');
      } else {
        setErrorMsg(err.message || 'Unable to save learner profile.');
      }
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="fixed inset-0 z-50 bg-black/50 backdrop-blur-xs flex items-center justify-center p-4">
      <div className="bg-white rounded-3xl max-w-2xl w-full p-6 sm:p-8 shadow-2xl border border-slate-200 max-h-[92vh] overflow-y-auto">
        <div className="flex items-center justify-between mb-4 pb-3 border-b border-slate-100">
          <div className="flex items-center space-x-2 text-blue-700 font-black text-lg">
            {mode === 'edit' ? <Edit3 className="w-5 h-5" /> : <UserPlus className="w-5 h-5" />}
            <span>
              {mode === 'edit'
                ? `Edit Learner Profile • ${learner?.child_id}`
                : 'Register New Learner Profile'}
            </span>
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

        <p className="text-xs text-slate-500 mb-5">
          {mode === 'edit'
            ? 'Updates preserve the permanent Child ID and all longitudinal learning history. Staff/parent reassignments are managed in the Assignments modal.'
            : 'Creates a centrally managed learner profile with a permanent Child ID. Age is calculated automatically on the server from Date of Birth.'}
        </p>

        {errorMsg && (
          <div className="mb-4 bg-rose-50 border border-rose-200 text-rose-800 px-4 py-3 rounded-2xl text-xs font-semibold flex items-start space-x-2.5">
            <AlertCircle className="w-4 h-4 text-rose-600 shrink-0 mt-0.5" />
            <span>{errorMsg}</span>
          </div>
        )}

        <form onSubmit={handleSubmit} className="space-y-4">
          <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
            <div>
              <label className="block text-xs font-bold uppercase text-slate-600 mb-1">
                Full Name *
              </label>
              <input
                type="text"
                required
                value={fullName}
                onChange={(e) => setFullName(e.target.value)}
                placeholder="e.g. Kabir Verma"
                className="w-full p-3 rounded-2xl border border-slate-300 text-sm font-semibold text-slate-900 focus:ring-2 focus:ring-blue-500 focus:outline-none"
              />
            </div>

            <div>
              <label className="block text-xs font-bold uppercase text-slate-600 mb-1">
                Date of Birth {mode === 'create' ? '*' : '(Optional update)'}
              </label>
              <div className="relative">
                <input
                  type="date"
                  required={mode === 'create'}
                  max={todayIso}
                  value={dob}
                  onChange={(e) => setDob(e.target.value)}
                  className="w-full p-3 rounded-2xl border border-slate-300 text-sm font-semibold text-slate-900 focus:ring-2 focus:ring-blue-500 focus:outline-none"
                />
              </div>
              {previewAge !== null ? (
                <p className="text-[11px] text-blue-700 font-semibold mt-1 flex items-center space-x-1">
                  <Calendar className="w-3 h-3" />
                  <span>Preview age: {previewAge} yrs (server-authoritative on save)</span>
                </p>
              ) : (
                mode === 'edit' &&
                learner?.age !== undefined && (
                  <p className="text-[11px] text-slate-500 mt-1">
                    Current recorded age: {learner.age} yrs
                  </p>
                )
              )}
            </div>
          </div>

          {mode === 'create' && (
            <div className="grid grid-cols-1 sm:grid-cols-3 gap-3 pt-1">
              <div>
                <label className="block text-xs font-bold uppercase text-slate-600 mb-1">
                  Assigned Teacher
                </label>
                <select
                  value={teacherId}
                  onChange={(e) => setTeacherId(e.target.value)}
                  className="w-full p-2.5 rounded-2xl border border-slate-300 text-xs font-semibold text-slate-900 bg-white focus:ring-2 focus:ring-blue-500 focus:outline-none"
                >
                  <option value="">-- Unassigned --</option>
                  {teachers.map((u) => (
                    <option key={u.user_id} value={u.user_id}>
                      {u.full_name} ({u.user_id})
                    </option>
                  ))}
                </select>
              </div>

              <div>
                <label className="block text-xs font-bold uppercase text-slate-600 mb-1">
                  Assigned Therapist
                </label>
                <select
                  value={therapistId}
                  onChange={(e) => setTherapistId(e.target.value)}
                  className="w-full p-2.5 rounded-2xl border border-slate-300 text-xs font-semibold text-slate-900 bg-white focus:ring-2 focus:ring-blue-500 focus:outline-none"
                >
                  <option value="">-- Unassigned --</option>
                  {therapists.map((u) => (
                    <option key={u.user_id} value={u.user_id}>
                      {u.full_name} ({u.user_id})
                    </option>
                  ))}
                </select>
              </div>

              <div>
                <label className="block text-xs font-bold uppercase text-slate-600 mb-1">
                  Linked Parent
                </label>
                <select
                  value={parentId}
                  onChange={(e) => setParentId(e.target.value)}
                  className="w-full p-2.5 rounded-2xl border border-slate-300 text-xs font-semibold text-slate-900 bg-white focus:ring-2 focus:ring-blue-500 focus:outline-none"
                >
                  <option value="">-- Unassigned --</option>
                  {parents.map((u) => (
                    <option key={u.user_id} value={u.user_id}>
                      {u.full_name} ({u.user_id})
                    </option>
                  ))}
                </select>
              </div>
            </div>
          )}

          <div>
            <label className="block text-xs font-bold uppercase text-slate-600 mb-2">
              Support Contexts (Educational & Rehabilitation Support Areas)
            </label>
            <div className="grid grid-cols-1 sm:grid-cols-2 gap-2">
              {SUPPORT_CONTEXT_OPTIONS.map((ctx) => {
                const checked = supportContext.includes(ctx);
                return (
                  <label
                    key={ctx}
                    className={`flex items-center space-x-2.5 p-2.5 rounded-xl border text-xs font-semibold cursor-pointer transition-all ${
                      checked
                        ? 'bg-blue-50 border-blue-300 text-blue-900'
                        : 'bg-slate-50 border-slate-200 text-slate-700 hover:bg-slate-100'
                    }`}
                  >
                    <input
                      type="checkbox"
                      checked={checked}
                      onChange={() => toggleContext(ctx)}
                      className="rounded text-blue-600 focus:ring-0"
                    />
                    <span>{ctx}</span>
                  </label>
                );
              })}
            </div>
          </div>

          <div className="grid grid-cols-1 sm:grid-cols-2 gap-4">
            <div>
              <label className="block text-xs font-bold uppercase text-slate-600 mb-1">
                Guardian Contact (Optional)
              </label>
              <input
                type="text"
                value={guardianContact}
                onChange={(e) => setGuardianContact(e.target.value)}
                placeholder="Phone or email"
                className="w-full p-3 rounded-2xl border border-slate-300 text-xs font-semibold text-slate-900 focus:ring-2 focus:ring-blue-500 focus:outline-none"
              />
            </div>

            <div>
              <label className="block text-xs font-bold uppercase text-slate-600 mb-1">
                Interests (Optional, comma-separated)
              </label>
              <input
                type="text"
                value={interestsText}
                onChange={(e) => setInterestsText(e.target.value)}
                placeholder="e.g. Animals, Trains, Music"
                className="w-full p-3 rounded-2xl border border-slate-300 text-xs font-semibold text-slate-900 focus:ring-2 focus:ring-blue-500 focus:outline-none"
              />
            </div>
          </div>

          <div>
            <label className="block text-xs font-bold uppercase text-slate-600 mb-1">
              Initial Intake Notes (Optional)
            </label>
            <textarea
              rows={2}
              value={initialObservations}
              onChange={(e) => setInitialObservations(e.target.value)}
              placeholder="Non-diagnostic intake notes for educator and therapist awareness"
              className="w-full p-3 rounded-2xl border border-slate-300 text-xs font-medium text-slate-900 focus:ring-2 focus:ring-blue-500 focus:outline-none"
            />
          </div>

          <div className="pt-3 flex items-center space-x-3">
            <button
              type="button"
              onClick={onClose}
              disabled={submitting}
              className="flex-1 py-3 bg-slate-100 hover:bg-slate-200 text-slate-700 font-bold rounded-2xl text-sm transition-colors"
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={submitting}
              className="flex-1 py-3 bg-blue-600 hover:bg-blue-700 text-white font-black rounded-2xl text-sm shadow-md inline-flex items-center justify-center space-x-2 disabled:opacity-50"
            >
              {submitting && <Loader2 className="w-4 h-4 animate-spin" />}
              <span>
                {submitting
                  ? 'Saving...'
                  : mode === 'edit'
                  ? 'Save Changes'
                  : 'Create Learner Profile'}
              </span>
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}

