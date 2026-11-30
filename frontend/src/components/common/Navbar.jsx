import React from 'react';
import { useAuth } from '../../context/AuthContext';
import { Volume2, VolumeX, Eye, Clock, LogOut, User } from 'lucide-react';

export default function Navbar({ onNavigate }) {
  const {
    currentUser,
    logout,
    highContrast,
    setHighContrast,
    fontSize,
    setFontSize,
    soundEnabled,
    setSoundEnabled,
    sessionMinutes,
  } = useAuth();

  const isChild = currentUser?.role === 'child';

  const roleBadgeStyles = {
    child: 'bg-emerald-100 text-emerald-800 border-emerald-200',
    teacher: 'bg-blue-100 text-blue-800 border-blue-200',
    therapist: 'bg-purple-100 text-purple-800 border-purple-200',
    parent: 'bg-amber-100 text-amber-800 border-amber-200',
    admin: 'bg-slate-200 text-slate-800 border-slate-300',
  };

  return (
    <header className="bg-white border-b border-slate-200 sticky top-0 z-40 shadow-xs">
      <div className="max-w-7xl mx-auto px-4 sm:px-6 lg:px-8">
        <div className="flex items-center justify-between h-18">
          
          {/* Brand Logo & Name */}
          <div
            className="flex items-center space-x-3 cursor-pointer select-none"
            onClick={() => onNavigate && onNavigate('home')}
          >
            <div className="w-11 h-11 rounded-2xl bg-blue-600 flex items-center justify-center text-white font-bold text-xl shadow-sm">
              N
            </div>
            <div>
              <div className="flex items-center space-x-2">
                <span className="font-extrabold text-2xl tracking-tight text-slate-900">
                  NIRMAAN
                </span>
                <span className="text-[10px] font-semibold uppercase tracking-wider bg-blue-100 text-blue-800 px-2 py-0.5 rounded-full">
                  Adaptive Platform
                </span>
              </div>
              <p className="text-xs text-slate-500 hidden md:block">
                Educational & Rehabilitation Support for Children with Developmental & Learning Needs
              </p>
            </div>
          </div>

          {/* Accessibility Controls & Authenticated User Info */}
          <div className="flex items-center space-x-2 sm:space-x-3">
            
            {/* Session Timer (Digital Wellbeing) */}
            {isChild && (
              <div className="flex items-center space-x-1.5 bg-amber-50 text-amber-800 px-3 py-1.5 rounded-xl border border-amber-200 text-sm font-medium">
                <Clock className="w-4 h-4 text-amber-600" />
                <span>{sessionMinutes}m / 15m</span>
              </div>
            )}

            {/* Audio Read-Aloud Toggle */}
            <button
              type="button"
              onClick={() => setSoundEnabled(!soundEnabled)}
              title={soundEnabled ? 'Mute Spoken Instructions' : 'Enable Spoken Instructions'}
              aria-label={soundEnabled ? 'Mute Spoken Instructions' : 'Enable Spoken Instructions'}
              className={`p-2.5 rounded-xl border text-sm font-semibold transition-all touch-target-child ${
                soundEnabled
                  ? 'bg-blue-50 border-blue-200 text-blue-700'
                  : 'bg-slate-100 border-slate-200 text-slate-500'
              }`}
            >
              {soundEnabled ? <Volume2 className="w-5 h-5" /> : <VolumeX className="w-5 h-5" />}
            </button>

            {/* High Contrast Mode Toggle */}
            <button
              type="button"
              onClick={() => setHighContrast(!highContrast)}
              title="Toggle High Contrast"
              aria-label="Toggle High Contrast"
              className={`p-2.5 rounded-xl border text-sm font-semibold transition-all touch-target-child ${
                highContrast
                  ? 'bg-black border-white text-yellow-300'
                  : 'bg-slate-100 border-slate-200 text-slate-700 hover:bg-slate-200'
              }`}
            >
              <Eye className="w-5 h-5" />
            </button>

            {/* Font Size Selector */}
            <button
              type="button"
              onClick={() => {
                if (fontSize === 'normal') setFontSize('large');
                else if (fontSize === 'large') setFontSize('xl');
                else setFontSize('normal');
              }}
              title="Change Text Size"
              aria-label="Change Text Size"
              className="px-3 py-2 rounded-xl border border-slate-200 bg-slate-50 text-slate-800 font-bold text-sm hover:bg-slate-100 touch-target-child"
            >
              {fontSize === 'normal' ? 'A' : fontSize === 'large' ? 'A+' : 'A++'}
            </button>

            {/* Authenticated User Status & Logout */}
            {currentUser && (
              <div className="flex items-center space-x-2 border-l border-slate-200 pl-3">
                <div className="hidden sm:flex flex-col items-end">
                  <span className="text-sm font-bold text-slate-800 leading-tight">
                    {currentUser.full_name}
                  </span>
                  <span
                    className={`text-[10px] font-bold uppercase tracking-wider px-2 py-0.2 border rounded-md mt-0.5 ${
                      roleBadgeStyles[currentUser.role] || 'bg-slate-100 text-slate-700 border-slate-200'
                    }`}
                  >
                    {currentUser.role}
                  </span>
                </div>

                <button
                  type="button"
                  onClick={logout}
                  title="Sign out of Nirmaan"
                  aria-label="Sign out of Nirmaan"
                  className="flex items-center space-x-1.5 px-3 py-2 rounded-xl border border-rose-200 bg-rose-50 text-rose-700 font-bold text-xs hover:bg-rose-100 transition-colors touch-target-child cursor-pointer"
                >
                  <LogOut className="w-4 h-4" />
                  <span className="hidden md:inline">Log Out</span>
                </button>
              </div>
            )}

          </div>

        </div>
      </div>
    </header>
  );
}
