/**
 * AuthContext — Project Nirmaan
 *
 * Secure Firebase-backed authentication context.
 * - Firebase Authentication performs actual credential verification.
 * - Firebase ID token is sent as Bearer token to FastAPI for verification.
 * - Role is obtained from FastAPI /api/auth/me (which trusts Firebase claims/Firestore).
 * - Session is restored via Firebase onAuthStateChanged (survives page refresh).
 * - No demo users, no hardcoded passwords, no quick-login bypasses.
 */

import React, { createContext, useContext, useState, useEffect, useRef } from 'react';
import {
  firebaseSignIn,
  firebaseSignOut,
  getFirebaseIdToken,
  onFirebaseAuthStateChanged,
  subscribeToUserProfile,
  firebaseConfigured,
} from '../services/firebase';
import { setAuthToken, clearAuthToken, fetchCurrentUser, activateChildAccount, logoutUser } from '../services/api';
import { eventStream } from '../services/eventStream';

const AuthContext = createContext();

export function AuthProvider({ children }) {
  const [currentUser, setCurrentUser] = useState(null);
  const [isLoading, setIsLoading] = useState(true);
  const [selectedChildId, setSelectedChildId] = useState(null);
  const [highContrast, setHighContrast] = useState(false);
  const [fontSize, setFontSize] = useState('normal'); // 'normal' | 'large' | 'xl'
  const [soundEnabled, setSoundEnabled] = useState(true);
  const [sessionMinutes, setSessionMinutes] = useState(0);
  const [sessionBreakPrompt, setSessionBreakPrompt] = useState(false);

  const indianVoiceRef = useRef(null);

  // ── Voice Helpers ──────────────────────────────────────────────────────────

  const findIndianVoice = (voices) => {
    if (!voices || voices.length === 0) return null;
    const preferredNames = ['neerja', 'heera', 'ravi', 'veena', 'prabhat', 'google en-in', 'google english (india)'];
    for (const name of preferredNames) {
      const match = voices.find((v) => v.name.toLowerCase().includes(name));
      if (match) return match;
    }
    const inVoice = voices.find(
      (v) => v.lang === 'en-IN' || v.lang === 'en_IN' || v.lang.toLowerCase().startsWith('en-in')
    );
    if (inVoice) return inVoice;
    const indiaNameVoice = voices.find((v) => v.name.toLowerCase().includes('india'));
    if (indiaNameVoice) return indiaNameVoice;
    return voices.find((v) => v.lang.startsWith('en')) || null;
  };

  // Pre-load Indian English voice
  useEffect(() => {
    if (typeof window === 'undefined' || !window.speechSynthesis) return;
    const loadVoices = () => {
      const voices = window.speechSynthesis.getVoices();
      indianVoiceRef.current = findIndianVoice(voices);
    };
    loadVoices();
    if (window.speechSynthesis.onvoiceschanged !== undefined) {
      window.speechSynthesis.onvoiceschanged = loadVoices;
    }
  }, []);

  // ── Session Restoration via Firebase ────────────────────────────────────────
  useEffect(() => {
    let isMounted = true;

    let unsubProfile = null;

    // onAuthStateChanged fires on page load and after sign-in/sign-out.
    // When Firebase reports a logged-in user, we fetch the ID token and
    // use it to load the Nirmaan profile from FastAPI (which verifies it).
    const unsubscribe = onFirebaseAuthStateChanged(async (firebaseUser) => {
      if (unsubProfile) {
        unsubProfile();
        unsubProfile = null;
      }
      if (!isMounted) return;

      if (!firebaseUser) {
        // Signed out state
        eventStream.disconnect();
        clearAuthToken();
        if (isMounted) {
          setCurrentUser(null);
          setIsLoading(false);
        }
        return;
      }

      // Real-time Firestore profile sync
      unsubProfile = subscribeToUserProfile(firebaseUser.uid, (firestoreProfile) => {
        if (firestoreProfile && isMounted) {
          setCurrentUser((prev) => (prev ? { ...prev, ...firestoreProfile } : prev));
        }
      });

      try {
        // Get fresh Firebase ID token and set it for API calls
        const idToken = await getFirebaseIdToken(false);
        if (!idToken) {
          clearAuthToken();
          if (isMounted) {
            setCurrentUser(null);
            setIsLoading(false);
          }
          return;
        }

        setAuthToken(idToken);

        // Fetch Nirmaan profile from FastAPI (validates token via Firebase Admin SDK)
        const result = await fetchCurrentUser();
        if (isMounted) {
          if (result && result.user) {
            const user = result.user;
            if (user.role === 'child' && result.auth_provisioning_state === 'PENDING_ACTIVATION') {
              await activateChildAccount();
            }
            setCurrentUser(user);
            if (user.role === 'child') {
              setSelectedChildId(user.user_id);
            }
          } else {
            // Token valid but no Nirmaan profile — clear state
            clearAuthToken();
            setCurrentUser(null);
          }
          setIsLoading(false);
        }
      } catch (err) {
        console.warn('[Nirmaan Auth] Session restoration error:', err);
        clearAuthToken();
        if (isMounted) {
          setCurrentUser(null);
          setIsLoading(false);
        }
      }
    });

    return () => {
      isMounted = false;
      if (unsubProfile) unsubProfile();
      unsubscribe();
    };
  }, []);

  // ── Token Refresh ─────────────────────────────────────────────────────────
  // Firebase ID tokens expire after 1 hour. Set up a periodic refresh so API
  // calls continue to work during long sessions.
  useEffect(() => {
    if (!currentUser) return;

    // Refresh token every 50 minutes (before 60-minute expiry)
    const refreshInterval = setInterval(async () => {
      const newToken = await getFirebaseIdToken(true); // force refresh
      if (newToken) {
        setAuthToken(newToken);
      }
    }, 50 * 60 * 1000);

    return () => clearInterval(refreshInterval);
  }, [currentUser]);

  // ── Login ─────────────────────────────────────────────────────────────────
  /**
   * Sign in via Firebase Authentication (email + password).
   * On success: stores ID token, loads Nirmaan profile from FastAPI.
   * On failure: throws with a safe user-facing message.
   */
  const login = async (email, password) => {
    // Firebase performs the actual credential verification
    let firebaseUser;
    try {
      firebaseUser = await firebaseSignIn(email, password);
    } catch (firebaseErr) {
      // Map Firebase error codes to safe user-facing messages
      // Never reveal whether the account exists or exact Firebase internals
      const code = firebaseErr?.code || '';
      if (
        code === 'auth/user-not-found' ||
        code === 'auth/wrong-password' ||
        code === 'auth/invalid-credential' ||
        code === 'auth/invalid-email' ||
        code === 'auth/user-disabled'
      ) {
        throw new Error('Unable to sign in. Please check your credentials and try again.');
      }
      if (code === 'auth/too-many-requests') {
        throw new Error('Too many failed sign-in attempts. Please wait and try again.');
      }
      throw new Error('Unable to sign in. Please check your credentials and try again.');
    }

    // Get ID token to send to FastAPI
    const idToken = await getFirebaseIdToken(false);
    if (!idToken) {
      throw new Error('Authentication error. Please try again.');
    }

    setAuthToken(idToken);

    // Load Nirmaan profile (role, name, etc.) from FastAPI via Firebase-verified token
    const result = await fetchCurrentUser();
    if (!result || !result.user) {
      // Firebase auth succeeded but no Nirmaan profile found
      clearAuthToken();
      await firebaseSignOut();
      throw new Error(
        'Your account is not yet configured in Nirmaan. Please contact your administrator.'
      );
    }

    const user = result.user;
    if (user.role === 'child' && result.auth_provisioning_state === 'PENDING_ACTIVATION') {
      await activateChildAccount();
    }
    setCurrentUser(user);
    if (user.role === 'child') {
      setSelectedChildId(user.user_id);
    }

    // Friendly welcome greeting
    speakText(`Welcome ${user.full_name}`);
    return user;
  };

  // ── Logout ────────────────────────────────────────────────────────────────
  const logout = async () => {
    try {
      await logoutUser(); // Notify FastAPI (clears any server-side session state)
    } catch (_) {
      // Non-critical — proceed with client-side logout regardless
    }
    eventStream.disconnect();
    clearAuthToken();
    await firebaseSignOut();
    setCurrentUser(null);
    setSelectedChildId(null);
    setSessionMinutes(0);
    setSessionBreakPrompt(false);
  };

  // ── Register newly created child ──────────────────────────────────────────
  // (Used when teacher/admin creates a new child profile in the backend)
  const registerChildUser = (child) => {
    // No-op in Firebase mode; child registration is handled by Firebase Admin SDK
    // This hook is kept for API compatibility with existing dashboard components
  };

  // ── Digital Wellbeing Timer ───────────────────────────────────────────────
  useEffect(() => {
    if (!currentUser || currentUser.role !== 'child') return;
    const interval = setInterval(() => {
      setSessionMinutes((prev) => {
        const next = prev + 1;
        if (next === 15) setSessionBreakPrompt(true);
        return next;
      });
    }, 60000);
    return () => clearInterval(interval);
  }, [currentUser]);

  // ── High Contrast ─────────────────────────────────────────────────────────
  useEffect(() => {
    if (highContrast) {
      document.documentElement.classList.add('high-contrast');
    } else {
      document.documentElement.classList.remove('high-contrast');
    }
  }, [highContrast]);

  // ── TTS Utility ──────────────────────────────────────────────────────────
  const speakText = (text) => {
    if (!soundEnabled || typeof window === 'undefined' || !window.speechSynthesis) return;
    try {
      window.speechSynthesis.cancel();
      const utterance = new SpeechSynthesisUtterance(text);
      let voice = indianVoiceRef.current;
      if (!voice) {
        const voices = window.speechSynthesis.getVoices();
        voice = findIndianVoice(voices);
        indianVoiceRef.current = voice;
      }
      if (voice) utterance.voice = voice;
      utterance.lang = 'en-IN';
      utterance.rate = 0.88;
      utterance.pitch = 1.0;
      window.speechSynthesis.speak(utterance);
    } catch (e) {
      console.warn('SpeechSynthesis error:', e);
    }
  };

  return (
    <AuthContext.Provider
      value={{
        currentUser,
        setCurrentUser,
        isLoading,
        login,
        logout,
        registerChildUser,
        selectedChildId,
        setSelectedChildId,
        highContrast,
        setHighContrast,
        fontSize,
        setFontSize,
        soundEnabled,
        setSoundEnabled,
        sessionMinutes,
        sessionBreakPrompt,
        setSessionBreakPrompt,
        speakText,
        findIndianVoice,
        getIndianVoice: () => indianVoiceRef.current,
        firebaseConfigured,
      }}
    >
      <div
        className={`min-h-screen transition-colors duration-200 ${
          fontSize === 'large' ? 'text-lg' : fontSize === 'xl' ? 'text-xl' : 'text-base'
        }`}
      >
        {children}
      </div>
    </AuthContext.Provider>
  );
}

export function useAuth() {
  const context = useContext(AuthContext);
  if (!context) throw new Error('useAuth must be used within an AuthProvider');
  return context;
}
