import React, { useState } from 'react';
import { AuthProvider, useAuth } from './context/AuthContext';
import Navbar from './components/common/Navbar';
import LoginPage from './components/auth/LoginPage';
import RegisterPage from './components/auth/RegisterPage';
import DigitalWellbeingModal from './components/common/DigitalWellbeingModal';

// Stakeholder Dashboards
import ChildDashboard from './components/child/ChildDashboard';
import TeacherDashboard from './components/teacher/TeacherDashboard';
import TherapistDashboard from './components/therapist/TherapistDashboard';
import ParentDashboard from './components/parent/ParentDashboard';
import AdminDashboard from './components/admin/AdminDashboard';

// Activities
import CountingActivity from './activities/CountingActivity';
import MoneyChangeActivity from './activities/MoneyChangeActivity';
import PhonicsActivity from './activities/PhonicsActivity';
import TracingActivity from './activities/TracingActivity';
import FishTappingActivity from './activities/FishTappingActivity';
import MemoryCardsActivity from './activities/MemoryCardsActivity';

function MainLayout() {
  const { currentUser, isLoading } = useAuth();
  const [activeActivity, setActiveActivity] = useState(null); // { id, level, subLevel, assignmentId }
  const [showRegister, setShowRegister] = useState(false);

  const handleLaunchActivity = (
    activityId,
    level = 'Level 1',
    subLevel = null,
    assignmentId = null
  ) => {
    setActiveActivity({ id: activityId, level, subLevel, assignmentId });
  };

  const handleBackToDashboard = () => {
    setActiveActivity(null);
  };

  // Session verification loading state
  if (isLoading) {
    return (
      <div className="min-h-screen bg-slate-50 flex items-center justify-center p-4">
        <div className="text-center">
          <div className="w-12 h-12 border-4 border-blue-600 border-t-transparent rounded-full animate-spin mx-auto mb-4" />
          <p className="text-slate-600 font-semibold text-sm">
            Verifying secure session...
          </p>
        </div>
      </div>
    );
  }

  // Unauthenticated users are gated behind LoginPage or RegisterPage
  if (!currentUser) {
    if (showRegister) {
      return <RegisterPage onBackToLogin={() => setShowRegister(false)} />;
    }
    return <LoginPage onRegister={() => setShowRegister(true)} />;
  }

  return (
    <div className="flex flex-col min-h-screen bg-slate-50">
      <Navbar onNavigate={() => setActiveActivity(null)} />
      <DigitalWellbeingModal />

      <main className="flex-1 pb-16">
        {activeActivity ? (
          <div>
            {activeActivity.id === 'math_counting' && (
              <CountingActivity
                onBack={handleBackToDashboard}
                level={activeActivity.level}
                subLevel={activeActivity.subLevel}
                assignmentId={activeActivity.assignmentId}
              />
            )}
            {activeActivity.id === 'math_money' && (
              <MoneyChangeActivity
                onBack={handleBackToDashboard}
                level={activeActivity.level}
                subLevel={activeActivity.subLevel}
                assignmentId={activeActivity.assignmentId}
              />
            )}
            {activeActivity.id === 'lit_phonics' && (
              <PhonicsActivity
                onBack={handleBackToDashboard}
                level={activeActivity.level}
                subLevel={activeActivity.subLevel}
                assignmentId={activeActivity.assignmentId}
              />
            )}
            {activeActivity.id === 'motor_trace' && (
              <TracingActivity
                onBack={handleBackToDashboard}
                level={activeActivity.level}
                subLevel={activeActivity.subLevel}
                assignmentId={activeActivity.assignmentId}
              />
            )}
            {activeActivity.id === 'vm_fish_tap' && (
              <FishTappingActivity
                onBack={handleBackToDashboard}
                level={activeActivity.level}
                subLevel={activeActivity.subLevel}
                assignmentId={activeActivity.assignmentId}
              />
            )}
            {activeActivity.id === 'mem_cards' && (
              <MemoryCardsActivity
                onBack={handleBackToDashboard}
                level={activeActivity.level}
                subLevel={activeActivity.subLevel}
                assignmentId={activeActivity.assignmentId}
              />
            )}
          </div>
        ) : (
          <div>
            {currentUser.role === 'child' && (
              <ChildDashboard onLaunchActivity={handleLaunchActivity} />
            )}
            {currentUser.role === 'teacher' && <TeacherDashboard />}
            {currentUser.role === 'therapist' && <TherapistDashboard />}
            {currentUser.role === 'parent' && <ParentDashboard />}
            {currentUser.role === 'admin' && <AdminDashboard />}
          </div>
        )}
      </main>

      {/* Accessible Footer with Compliance & Brand Disclaimers */}
      <footer className="bg-white border-t border-slate-200 py-6 text-center text-xs text-slate-500">
        <div className="max-w-7xl mx-auto px-4 space-y-2">
          <p className="font-extrabold text-slate-800 tracking-wide text-sm">
            NIRMAAN — Adaptive Educational & Rehabilitation Web Platform
          </p>
          <p className="max-w-3xl mx-auto readable-text">
            Designed for special schools and rehabilitation centres. Supportive educational and visual-motor practice operating under professional supervision. Not a medical diagnostic or curative system.
          </p>
          <div className="flex flex-wrap justify-center gap-3 pt-2 font-semibold text-[11px] text-slate-400">
            <span>• Rule-Based Transparent Recommendations</span>
            <span>• OpenCV Geometric Path Analysis</span>
            <span>• Tablet-First Accessible Design</span>
            <span>• Visual Palette: Pending Brand Approval</span>
          </div>
        </div>
      </footer>
    </div>
  );
}

export default function App() {
  return (
    <AuthProvider>
      <MainLayout />
    </AuthProvider>
  );
}
