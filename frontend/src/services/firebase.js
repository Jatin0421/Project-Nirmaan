/**
 * Firebase service for Project Nirmaan.
 * Provides Firebase Authentication and Firestore integration.
 *
 * REQUIRED ENVIRONMENT VARIABLES (see .env.example):
 *   VITE_FIREBASE_API_KEY
 *   VITE_FIREBASE_AUTH_DOMAIN
 *   VITE_FIREBASE_PROJECT_ID
 *   VITE_FIREBASE_STORAGE_BUCKET
 *   VITE_FIREBASE_MESSAGING_SENDER_ID
 *   VITE_FIREBASE_APP_ID
 *
 * Firebase web config values are NOT secrets — they are safe to expose
 * to the browser as part of normal Firebase Web SDK configuration.
 * Firebase Admin credentials (private keys) must NEVER be placed here.
 */

import { initializeApp, getApps } from 'firebase/app';
import {
  getAuth,
  signInWithEmailAndPassword,
  signOut,
  onAuthStateChanged,
  getIdToken,
  connectAuthEmulator,
} from 'firebase/auth';
import {
  getFirestore,
  doc,
  getDoc,
  setDoc,
  updateDoc,
  onSnapshot,
  collection,
  query,
  where,
  serverTimestamp,
  connectFirestoreEmulator,
} from 'firebase/firestore';

const useEmulator = import.meta.env.VITE_USE_FIREBASE_EMULATOR === 'true';

// ── Firebase Web Configuration ──────────────────────────────────────────────
// Values come from VITE_ environment variables. Never hardcode real credentials.
const firebaseConfig = useEmulator
  ? {
      apiKey: import.meta.env.VITE_FIREBASE_API_KEY || 'demo-nirmaan-emulator-key',
      authDomain: import.meta.env.VITE_FIREBASE_AUTH_DOMAIN || 'demo-nirmaan-dev.firebaseapp.com',
      projectId: import.meta.env.VITE_FIREBASE_PROJECT_ID || 'demo-nirmaan-dev',
      storageBucket: import.meta.env.VITE_FIREBASE_STORAGE_BUCKET || 'demo-nirmaan-dev.appspot.com',
      messagingSenderId: import.meta.env.VITE_FIREBASE_MESSAGING_SENDER_ID || '000000000000',
      appId: import.meta.env.VITE_FIREBASE_APP_ID || '1:000000000000:web:emulator',
    }
  : {
      apiKey: import.meta.env.VITE_FIREBASE_API_KEY,
      authDomain: import.meta.env.VITE_FIREBASE_AUTH_DOMAIN,
      projectId: import.meta.env.VITE_FIREBASE_PROJECT_ID,
      storageBucket: import.meta.env.VITE_FIREBASE_STORAGE_BUCKET,
      messagingSenderId: import.meta.env.VITE_FIREBASE_MESSAGING_SENDER_ID,
      appId: import.meta.env.VITE_FIREBASE_APP_ID,
    };

// ── Verify Configuration ─────────────────────────────────────────────────────
export const firebaseConfigured = useEmulator || !!(
  firebaseConfig.apiKey &&
  firebaseConfig.authDomain &&
  firebaseConfig.projectId
);

// ── Initialize Firebase (singleton guard) ────────────────────────────────────
let app = null;
let auth = null;
let db = null;

if (firebaseConfigured) {
  const isNewApp = getApps().length === 0;
  app = isNewApp ? initializeApp(firebaseConfig) : getApps()[0];
  auth = getAuth(app);
  db = getFirestore(app);
  if (useEmulator && isNewApp) {
    const authEmuUrl = import.meta.env.VITE_FIREBASE_AUTH_EMULATOR_URL || 'http://127.0.0.1:9099';
    const fsEmuHost = import.meta.env.VITE_FIRESTORE_EMULATOR_HOST || '127.0.0.1';
    const fsEmuPort = Number(import.meta.env.VITE_FIRESTORE_EMULATOR_PORT || 8080);
    connectAuthEmulator(auth, authEmuUrl, { disableWarnings: true });
    connectFirestoreEmulator(db, fsEmuHost, fsEmuPort);
  }
} else {
  console.warn(
    '[Nirmaan Firebase] Firebase is not configured. ' +
    'Please copy .env.example to .env and fill in your Firebase project credentials. ' +
    'Authentication will not work until Firebase is configured.'
  );
}

export { auth, db };

// ── Auth Helpers ─────────────────────────────────────────────────────────────

/**
 * Sign in with email and password via Firebase Authentication.
 * Returns the Firebase User object on success.
 * Throws on failure — error message is caught by AuthContext.
 */
export async function firebaseSignIn(email, password) {
  if (!auth) {
    throw new Error(
      'Firebase is not configured. Please contact your administrator to set up authentication.'
    );
  }
  const credential = await signInWithEmailAndPassword(auth, email, password);
  return credential.user;
}

/**
 * Sign out the current Firebase user.
 */
export async function firebaseSignOut() {
  if (!auth) return;
  await signOut(auth);
}

/**
 * Get the current Firebase ID token (refreshed if expired).
 * This token is sent as a Bearer token to FastAPI for verification.
 */
export async function getFirebaseIdToken(forceRefresh = false) {
  if (!auth || !auth.currentUser) return null;
  try {
    return await getIdToken(auth.currentUser, forceRefresh);
  } catch (err) {
    console.warn('[Nirmaan Firebase] Failed to get ID token:', err);
    return null;
  }
}

/**
 * Subscribe to Firebase auth state changes.
 * Returns an unsubscribe function.
 */
export function onFirebaseAuthStateChanged(callback) {
  if (!auth) {
    // Call callback with null user immediately if Firebase not configured
    callback(null);
    return () => {};
  }
  return onAuthStateChanged(auth, callback);
}

// ── Firestore Helpers ─────────────────────────────────────────────────────────

/**
 * Fetch the Nirmaan user profile from Firestore users/{uid}.
 * Returns the profile document data or null if not found.
 */
export async function fetchFirestoreUserProfile(uid) {
  if (!db) return null;
  try {
    const snap = await getDoc(doc(db, 'users', uid));
    if (snap.exists()) return snap.data();
    return null;
  } catch (err) {
    console.warn('[Nirmaan Firestore] Failed to fetch user profile:', err);
    return null;
  }
}

/**
 * Create or update the Nirmaan user profile in Firestore users/{uid}.
 * Merges fields — does not overwrite entire document.
 */
export async function upsertFirestoreUserProfile(uid, profileData) {
  if (!db) return;
  try {
    await setDoc(
      doc(db, 'users', uid),
      { ...profileData, updated_at: serverTimestamp() },
      { merge: true }
    );
  } catch (err) {
    console.warn('[Nirmaan Firestore] Failed to upsert user profile:', err);
  }
}

/**
 * Subscribe to real-time updates on a Firestore user profile document.
 * Returns an unsubscribe function.
 * Useful for: Profile updates, role changes by admin.
 */
export function subscribeToUserProfile(uid, callback) {
  if (!db) return () => {};
  return onSnapshot(
    doc(db, 'users', uid),
    (snap) => {
      if (snap.exists()) callback(snap.data());
    },
    (err) => {
      console.warn('[Nirmaan Firestore] User profile listener error:', err);
    }
  );
}

/**
 * Fetch child profile from Firestore children/{childId}.
 * Returns child data or null.
 */
export async function fetchFirestoreChildProfile(childId) {
  if (!db) return null;
  try {
    const snap = await getDoc(doc(db, 'children', childId));
    if (snap.exists()) return snap.data();
    return null;
  } catch (err) {
    console.warn('[Nirmaan Firestore] Failed to fetch child profile:', err);
    return null;
  }
}

/**
 * Subscribe to real-time assignment updates for a child.
 * Useful for: Child seeing new assignments from teacher/therapist.
 * Returns an unsubscribe function.
 */
export function subscribeToChildAssignments(childId, callback) {
  if (!db) return () => {};
  return onSnapshot(
    doc(db, 'children', childId),
    (snap) => {
      if (snap.exists()) {
        const data = snap.data();
        if (data.active_assignments) {
          callback(data.active_assignments);
        }
      }
    },
    (err) => {
      console.warn('[Nirmaan Firestore] Assignment listener error:', err);
    }
  );
}

/**
 * Store an activity attempt in Firestore for a child.
 * Path: children/{childId}/attempts/{attemptId}
 */
export async function storeAttemptInFirestore(childId, attemptId, attemptData) {
  if (!db) return;
  try {
    await setDoc(
      doc(db, 'children', childId, 'attempts', attemptId),
      { ...attemptData, stored_at: serverTimestamp() }
    );
  } catch (err) {
    console.warn('[Nirmaan Firestore] Failed to store attempt:', err);
  }
}

/**
 * Update progress summary for a child's skill in Firestore.
 * Path: children/{childId}/progress/{skill}
 */
export async function updateProgressInFirestore(childId, skill, progressData) {
  if (!db) return;
  try {
    await setDoc(
      doc(db, 'children', childId, 'progress', skill),
      { ...progressData, updated_at: serverTimestamp() },
      { merge: true }
    );
  } catch (err) {
    console.warn('[Nirmaan Firestore] Failed to update progress:', err);
  }
}

/**
 * Subscribe to real-time progress updates for a child's skill.
 * Useful for: Professional dashboards showing live child progress.
 * Returns an unsubscribe function.
 */
export function subscribeToChildProgress(childId, skill, callback) {
  if (!db) return () => {};
  return onSnapshot(
    doc(db, 'children', childId, 'progress', skill),
    (snap) => {
      if (snap.exists()) callback(snap.data());
    },
    (err) => {
      console.warn('[Nirmaan Firestore] Progress listener error:', err);
    }
  );
}

/**
 * Store an assignment update in Firestore.
 * Path: children/{childId}/assignments/{assignmentId}
 */
export async function storeAssignmentInFirestore(childId, assignmentId, assignmentData) {
  if (!db) return;
  try {
    await setDoc(
      doc(db, 'children', childId, 'assignments', assignmentId),
      { ...assignmentData, updated_at: serverTimestamp() }
    );
  } catch (err) {
    console.warn('[Nirmaan Firestore] Failed to store assignment:', err);
  }
}
