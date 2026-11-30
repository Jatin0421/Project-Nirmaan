import React, { useState, useEffect, useCallback } from 'react';
import {
  fetchAssignableActivities,
  fetchChildAssignments,
  assignChildActivity,
  updateChildAssignment,
  removeChildAssignment,
  fetchAssignmentHistory,
  addChildGoal,
  updateChildGoal,
} from '../../services/api';
import {
  Gamepad2,
  Plus,
  Pause,
  Play,
  Trash2,
  Target,
  History,
  CheckCircle2,
  AlertCircle,
  Loader2,
  ChevronDown,
  ChevronUp,
} from 'lucide-react';

const LEVEL_OPTIONS = ['Level 1', 'Level 2', 'Level 3'];

export default function LearnerAssignmentsPanel({
  child,
  readOnly = false,
  refreshTrigger = 0,
  onAssignmentsUpdated = null,
}) {
  const [assignableGames, setAssignableGames] = useState([]);
  const [assignments, setAssignments] = useState([]);
  const [history, setHistory] = useState([]);
  const [goals, setGoals] = useState([]);
  const [loading, setLoading] = useState(true);
  const [showHistory, setShowHistory] = useState(false);
  const [errorMsg, setErrorMsg] = useState('');
  const [successMsg, setSuccessMsg] = useState('');

  // Assign Activity Form State
  const [selectedActivityId, setSelectedActivityId] = useState('math_counting');
  const [selectedLevel, setSelectedLevel] = useState('Level 1');
  const [selectedSubLevel, setSelectedSubLevel] = useState('');
  const [selectedGoalId, setSelectedGoalId] = useState('');
  const [submittingAssign, setSubmittingAssign] = useState(false);

  // Add Goal Form State
  const [showGoalForm, setShowGoalForm] = useState(false);
  const [goalTitle, setGoalTitle] = useState('');
  const [goalCategory, setGoalCategory] = useState('mathematics');
  const [goalTargetDate, setGoalTargetDate] = useState('2026-12-31');
  const [submittingGoal, setSubmittingGoal] = useState(false);

  const loadData = useCallback(async () => {
    if (!child?.child_id) return;
    setLoading(true);
    setErrorMsg('');
    try {
      const [gamesData, assignData, histData] = await Promise.all([
        readOnly ? Promise.resolve([]) : fetchAssignableActivities(),
        fetchChildAssignments(child.child_id),
        fetchAssignmentHistory(child.child_id),
      ]);
      setAssignableGames(gamesData);
      if (gamesData.length > 0 && !gamesData.some((g) => g.activity_id === selectedActivityId)) {
        setSelectedActivityId(gamesData[0].activity_id);
      }
      setAssignments(assignData);
      setHistory(histData);
      setGoals(Array.isArray(child.goals) ? child.goals : []);
    } catch (err) {
      setErrorMsg(err.message || 'Unable to load assignments.');
    } finally {
      setLoading(false);
    }
  }, [child, readOnly, selectedActivityId]);

  useEffect(() => {
    loadData();
  }, [loadData, refreshTrigger]);

  const notifyParent = async () => {
    await loadData();
    if (onAssignmentsUpdated) await onAssignmentsUpdated();
  };

  const handleCreateAssignment = async (e) => {
    e.preventDefault();
    if (readOnly || !child?.child_id) return;
    setSubmittingAssign(true);
    setErrorMsg('');
    setSuccessMsg('');
    try {
      await assignChildActivity(child.child_id, {
        activity_id: selectedActivityId,
        level: selectedLevel,
        sub_level: selectedSubLevel.trim() || null,
        goal_id: selectedGoalId || null,
      });
      setSuccessMsg('Practice assignment updated.');
      setSelectedSubLevel('');
      await notifyParent();
    } catch (err) {
      setErrorMsg(err.message || 'Failed to assign activity.');
    } finally {
      setSubmittingAssign(false);
    }
  };

  const handleToggleStatus = async (assignment) => {
    if (readOnly) return;
    const nextStatus = assignment.status === 'ACTIVE' ? 'PAUSED' : 'ACTIVE';
    setErrorMsg('');
    setSuccessMsg('');
    try {
      await updateChildAssignment(child.child_id, assignment.assignment_id, { status: nextStatus });
      setSuccessMsg(`Assignment ${nextStatus.toLowerCase()}.`);
      await notifyParent();
    } catch (err) {
      setErrorMsg(err.message || 'Failed to update assignment status.');
    }
  };

  const handleChangeLevel = async (assignment, nextLevel) => {
    if (readOnly) return;
    setErrorMsg('');
    try {
      await updateChildAssignment(child.child_id, assignment.assignment_id, { level: nextLevel });
      await notifyParent();
    } catch (err) {
      setErrorMsg(err.message || 'Failed to change level.');
    }
  };

  const handleChangeSubLevel = async (assignment, nextSubLevel) => {
    if (readOnly) return;
    setErrorMsg('');
    try {
      await updateChildAssignment(child.child_id, assignment.assignment_id, {
        sub_level: nextSubLevel || null,
      });
      await notifyParent();
    } catch (err) {
      setErrorMsg(err.message || 'Failed to change sub-level.');
    }
  };

  const selectedGame = assignableGames.find((g) => g.activity_id === selectedActivityId) || null;
  const availableSubLevels = Array.isArray(selectedGame?.sub_levels) ? selectedGame.sub_levels : [];

  const handleRemove = async (assignment) => {
    if (readOnly) return;
    setErrorMsg('');
    setSuccessMsg('');
    try {
      await removeChildAssignment(child.child_id, assignment.assignment_id);
      setSuccessMsg('Assignment removed (past attempts and audit history preserved).');
      await notifyParent();
    } catch (err) {
      setErrorMsg(err.message || 'Failed to remove assignment.');
    }
  };

  const handleCreateGoal = async (e) => {
    e.preventDefault();
    if (readOnly || !goalTitle.trim()) return;
    setSubmittingGoal(true);
    setErrorMsg('');
    setSuccessMsg('');
    try {
      const created = await addChildGoal(child.child_id, {
        title: goalTitle.trim(),
        category: goalCategory,
        target_date: goalTargetDate,
      });
      setGoals((prev) => [...prev, created]);
      setGoalTitle('');
      setShowGoalForm(false);
      setSuccessMsg(`Added learning goal "${created.title}".`);
      await notifyParent();
    } catch (err) {
      setErrorMsg(err.message || 'Failed to add learning goal.');
    } finally {
      setSubmittingGoal(false);
    }
  };

  const handleToggleGoalStatus = async (goal) => {
    if (readOnly) return;
    const nextStatus = goal.status === 'ACHIEVED' ? 'IN_PROGRESS' : 'ACHIEVED';
    try {
      const updated = await updateChildGoal(child.child_id, goal.goal_id, { status: nextStatus });
      setGoals((prev) => prev.map((g) => (g.goal_id === goal.goal_id ? updated : g)));
      await notifyParent();
    } catch (err) {
      setErrorMsg(err.message || 'Failed to update goal.');
    }
  };

  if (!child) return null;

  return (
    <div className="bg-white p-6 rounded-3xl border border-slate-200 shadow-2xs space-y-5">
      <div className="flex flex-col sm:flex-row sm:items-center justify-between gap-2 pb-3 border-b border-slate-100">
        <div>
          <h3 className="text-lg font-black text-slate-900 flex items-center space-x-2">
            <Gamepad2 className="w-5 h-5 text-blue-600" />
            <span>
              {readOnly ? 'Assigned Practice Plan & Goals (Read-Only)' : 'Assigned Activities & Goals'}
            </span>
          </h3>
          <p className="text-xs text-slate-500 mt-0.5">
            {readOnly
              ? 'Personalized activities and goals supervised by the educator and therapist.'
              : 'Assign from the 6 validated NIRMAAN games, set level/sub-level, and track goal linkage.'}
          </p>
        </div>

        <button
          type="button"
          onClick={() => setShowHistory((v) => !v)}
          className="inline-flex items-center space-x-1.5 text-xs font-bold text-slate-700 bg-slate-100 hover:bg-slate-200 px-3 py-2 rounded-xl"
        >
          <History className="w-3.5 h-3.5" />
          <span>History ({history.length})</span>
          {showHistory ? <ChevronUp className="w-3.5 h-3.5" /> : <ChevronDown className="w-3.5 h-3.5" />}
        </button>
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

      {/* Goals Summary */}
      <div className="bg-slate-50 rounded-2xl p-4 border border-slate-200/80 space-y-2.5">
        <div className="flex items-center justify-between">
          <span className="text-xs font-black uppercase text-slate-600 flex items-center space-x-1.5">
            <Target className="w-4 h-4 text-purple-600" />
            <span>Learning & Rehabilitation Goals ({goals.length})</span>
          </span>
          {!readOnly && (
            <button
              type="button"
              onClick={() => setShowGoalForm((v) => !v)}
              className="text-xs font-bold text-purple-700 bg-purple-50 hover:bg-purple-100 px-2.5 py-1 rounded-lg border border-purple-200"
            >
              {showGoalForm ? 'Cancel' : '+ Add Goal'}
            </button>
          )}
        </div>

        {showGoalForm && !readOnly && (
          <form onSubmit={handleCreateGoal} className="grid grid-cols-1 sm:grid-cols-4 gap-2 pt-2">
            <input
              type="text"
              required
              minLength={2}
              value={goalTitle}
              onChange={(e) => setGoalTitle(e.target.value)}
              placeholder="Goal title..."
              className="sm:col-span-2 px-3 py-2 rounded-xl border border-slate-200 text-xs font-semibold bg-white"
            />
            <select
              value={goalCategory}
              onChange={(e) => setGoalCategory(e.target.value)}
              className="px-2.5 py-2 rounded-xl border border-slate-200 text-xs font-semibold bg-white"
            >
              <option value="mathematics">Mathematics</option>
              <option value="literacy">Literacy</option>
              <option value="motor_control">Motor Control</option>
              <option value="visual_motor">Visual-Motor</option>
              <option value="memory">Memory</option>
            </select>
            <div className="flex space-x-1.5">
              <input
                type="date"
                value={goalTargetDate}
                onChange={(e) => setGoalTargetDate(e.target.value)}
                className="w-full px-2 py-2 rounded-xl border border-slate-200 text-xs font-semibold bg-white"
              />
              <button
                type="submit"
                disabled={submittingGoal}
                className="px-3 py-2 bg-purple-600 hover:bg-purple-700 text-white rounded-xl text-xs font-black shrink-0"
              >
                Save
              </button>
            </div>
          </form>
        )}

        {goals.length === 0 ? (
          <p className="text-xs text-slate-500">No active goals configured yet.</p>
        ) : (
          <div className="flex flex-wrap gap-2">
            {goals.map((g) => (
              <div
                key={g.goal_id}
                className="inline-flex items-center space-x-2 bg-white border border-slate-200 px-3 py-1.5 rounded-xl text-xs"
              >
                <span className={`font-bold ${g.status === 'ACHIEVED' ? 'line-through text-slate-400' : 'text-slate-800'}`}>
                  {g.title}
                </span>
                <span className="text-[10px] font-bold uppercase text-purple-700 bg-purple-50 px-2 py-0.5 rounded-full">
                  {g.status}
                </span>
                {!readOnly && (
                  <button
                    type="button"
                    onClick={() => handleToggleGoalStatus(g)}
                    className="text-[10px] font-bold text-slate-500 hover:text-emerald-700 underline"
                  >
                    {g.status === 'ACHIEVED' ? 'Reopen' : 'Mark Achieved'}
                  </button>
                )}
              </div>
            ))}
          </div>
        )}
      </div>

      {/* Assign Form (Staff/Admin only) */}
      {!readOnly && (
        <form onSubmit={handleCreateAssignment} className="grid grid-cols-1 sm:grid-cols-6 gap-2.5 bg-blue-50/50 p-4 rounded-2xl border border-blue-100">
          <div className="sm:col-span-2">
            <label className="block text-[11px] font-bold text-slate-600 mb-1">Implemented Activity (6 Allowed)</label>
            <select
              aria-label="Implemented Activity"
              value={selectedActivityId}
              onChange={(e) => {
                setSelectedActivityId(e.target.value);
                setSelectedSubLevel('');
              }}
              className="w-full px-3 py-2 rounded-xl border border-slate-200 text-xs font-bold bg-white"
            >
              {assignableGames.map((g) => (
                <option key={g.activity_id} value={g.activity_id}>
                  {g.title} ({g.category})
                </option>
              ))}
            </select>
          </div>
          <div>
            <label className="block text-[11px] font-bold text-slate-600 mb-1">Level</label>
            <select
              aria-label="Assignment Level"
              value={selectedLevel}
              onChange={(e) => setSelectedLevel(e.target.value)}
              className="w-full px-3 py-2 rounded-xl border border-slate-200 text-xs font-bold bg-white"
            >
              {LEVEL_OPTIONS.map((lvl) => (
                <option key={lvl} value={lvl}>
                  {lvl}
                </option>
              ))}
            </select>
          </div>
          <div>
            <label className="block text-[11px] font-bold text-slate-600 mb-1">Sub-level</label>
            <select
              aria-label="Assignment Sub-level"
              value={selectedSubLevel}
              onChange={(e) => setSelectedSubLevel(e.target.value)}
              className="w-full px-3 py-2 rounded-xl border border-slate-200 text-xs font-bold bg-white"
            >
              <option value="">None</option>
              {availableSubLevels.map((sub) => (
                <option key={sub} value={sub}>
                  Sub-level {sub}
                </option>
              ))}
            </select>
          </div>
          <div>
            <label className="block text-[11px] font-bold text-slate-600 mb-1">Linked Goal (Optional)</label>
            <select
              aria-label="Linked Goal"
              value={selectedGoalId}
              onChange={(e) => setSelectedGoalId(e.target.value)}
              className="w-full px-3 py-2 rounded-xl border border-slate-200 text-xs font-semibold bg-white"
            >
              <option value="">None</option>
              {goals.map((g) => (
                <option key={g.goal_id} value={g.goal_id}>
                  {g.title}
                </option>
              ))}
            </select>
          </div>
          <div className="flex items-end">
            <button
              type="submit"
              disabled={submittingAssign || assignableGames.length === 0}
              className="w-full inline-flex items-center justify-center space-x-1.5 px-4 py-2 rounded-xl bg-blue-600 hover:bg-blue-700 text-white text-xs font-black disabled:opacity-50"
            >
              {submittingAssign ? <Loader2 className="w-3.5 h-3.5 animate-spin" /> : <Plus className="w-3.5 h-3.5" />}
              <span>Assign</span>
            </button>
          </div>
        </form>
      )}

      {/* Assignments List */}
      {loading ? (
        <div className="py-6 text-center text-slate-400 text-xs font-semibold">
          Loading assigned activities...
        </div>
      ) : assignments.length === 0 ? (
        <p className="text-xs text-slate-500 py-3 text-center bg-slate-50 rounded-2xl border border-dashed border-slate-200">
          No activities are currently assigned to {child.name}.
        </p>
      ) : (
        <div className="space-y-2.5">
          {assignments.map((asgn) => (
            <div
              key={asgn.assignment_id}
              className="p-3.5 rounded-2xl border border-slate-200 bg-white flex flex-col sm:flex-row sm:items-center justify-between gap-3"
            >
              <div>
                <div className="flex flex-wrap items-center gap-2">
                  <span className="font-black text-sm text-slate-900">
                    {asgn.activity_title || asgn.activity_id}
                  </span>
                  <span
                    className={`text-[10px] font-black px-2 py-0.5 rounded-full border ${
                      asgn.status === 'ACTIVE'
                        ? 'bg-emerald-50 text-emerald-700 border-emerald-200'
                        : 'bg-amber-50 text-amber-800 border-amber-200'
                    }`}
                  >
                    {asgn.status}
                  </span>
                  {asgn.source === 'ADAPTIVE_APPROVED' && (
                    <span className="text-[10px] font-bold bg-indigo-50 text-indigo-700 px-2 py-0.5 rounded-full border border-indigo-200">
                      Adaptive Approved
                    </span>
                  )}
                </div>
                <p className="text-xs text-slate-500 mt-0.5">
                  Level: <span className="font-bold text-slate-700">{asgn.level}</span>
                  {asgn.sub_level ? ` • Sub-level: ${asgn.sub_level}` : ''}
                </p>
              </div>

              {!readOnly && (() => {
                const gameMeta = assignableGames.find((g) => g.activity_id === asgn.activity_id);
                const rowSubLevels = Array.isArray(gameMeta?.sub_levels) ? gameMeta.sub_levels : [];
                return (
                <div className="flex items-center space-x-2">
                  <select
                    value={asgn.level}
                    onChange={(e) => handleChangeLevel(asgn, e.target.value)}
                    className="px-2.5 py-1.5 rounded-lg border border-slate-200 text-xs font-bold bg-slate-50"
                    aria-label={`Change level for ${asgn.activity_id}`}
                  >
                    {LEVEL_OPTIONS.map((lvl) => (
                      <option key={lvl} value={lvl}>
                        {lvl}
                      </option>
                    ))}
                  </select>
                  {rowSubLevels.length > 0 && (
                    <select
                      value={asgn.sub_level || ''}
                      onChange={(e) => handleChangeSubLevel(asgn, e.target.value)}
                      className="px-2.5 py-1.5 rounded-lg border border-slate-200 text-xs font-bold bg-slate-50"
                      aria-label={`Change sub-level for ${asgn.activity_id}`}
                    >
                      <option value="">No sub-level</option>
                      {rowSubLevels.map((sub) => (
                        <option key={sub} value={sub}>
                          Sub-level {sub}
                        </option>
                      ))}
                    </select>
                  )}
                  <button
                    type="button"
                    onClick={() => handleToggleStatus(asgn)}
                    className="p-1.5 rounded-lg bg-slate-100 hover:bg-amber-50 text-slate-700 hover:text-amber-800"
                    title={asgn.status === 'ACTIVE' ? 'Pause assignment' : 'Resume assignment'}
                  >
                    {asgn.status === 'ACTIVE' ? <Pause className="w-3.5 h-3.5" /> : <Play className="w-3.5 h-3.5" />}
                  </button>
                  <button
                    type="button"
                    onClick={() => handleRemove(asgn)}
                    className="p-1.5 rounded-lg bg-slate-100 hover:bg-rose-50 text-slate-700 hover:text-rose-700"
                    title="Remove assignment"
                  >
                    <Trash2 className="w-3.5 h-3.5" />
                  </button>
                </div>
                );
              })()}
            </div>
          ))}
        </div>
      )}

      {/* Collapsible Assignment History */}
      {showHistory && (
        <div className="pt-3 border-t border-slate-100 space-y-2">
          <h4 className="text-xs font-black uppercase text-slate-500">Assignment Change Audit Trail</h4>
          {history.length === 0 ? (
            <p className="text-xs text-slate-400">No assignment changes recorded yet.</p>
          ) : (
            <div className="max-h-48 overflow-y-auto space-y-1.5 pr-1">
              {[...history].reverse().map((h) => (
                <div
                  key={h.history_id}
                  className="text-[11px] bg-slate-50 border border-slate-200/80 rounded-xl px-3 py-2 flex items-center justify-between gap-2"
                >
                  <div>
                    <span className="font-bold text-slate-800">{h.activity_id}</span>{' '}
                    <span className="font-semibold text-indigo-700">[{h.event_type}]</span>{' '}
                    <span className="text-slate-600">
                      {h.previous_level || '—'} → {h.new_level || 'REMOVED'}
                    </span>
                  </div>
                  <span className="text-slate-400 shrink-0">{h.actor_role}</span>
                </div>
              ))}
            </div>
          )}
        </div>
      )}
    </div>
  );
}

