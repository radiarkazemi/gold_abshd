import { createContext, useContext, useEffect, useState } from "react";
import { getToken, setToken, clearToken, fetchMe } from "../api";

const AuthContext = createContext(null);
const ME_CACHE_KEY = "goldapp_me";

function readCachedUser() {
  try {
    const raw = localStorage.getItem(ME_CACHE_KEY);
    return raw ? JSON.parse(raw) : null;
  } catch {
    return null;
  }
}

function writeCachedUser(user) {
  try {
    if (user) localStorage.setItem(ME_CACHE_KEY, JSON.stringify(user));
    else localStorage.removeItem(ME_CACHE_KEY);
  } catch {
    /* private mode */
  }
}

export function AuthProvider({ children }) {
  const [user, setUser] = useState(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    let cancelled = false;
    const token = getToken();
    if (!token) {
      writeCachedUser(null);
      setLoading(false);
      return undefined;
    }
    (async () => {
      for (let attempt = 0; attempt < 6 && !cancelled; attempt += 1) {
        try {
          const me = await fetchMe();
          if (cancelled) return;
          writeCachedUser(me);
          setUser(me);
          return;
        } catch (err) {
          if (err?.status === 401) {
            clearToken();
            writeCachedUser(null);
            if (!cancelled) setUser(null);
            return;
          }
          await new Promise((resolve) => setTimeout(resolve, 1000));
        }
      }
      // Deploy restart or a dead network: stay in the app with the last profile.
      const cached = readCachedUser();
      if (!cancelled && cached) setUser(cached);
    })().finally(() => {
      if (!cancelled) setLoading(false);
    });
    return () => {
      cancelled = true;
    };
  }, []);

  function login(token, userData) {
    setToken(token);
    writeCachedUser(userData);
    setUser(userData);
  }

  function logout() {
    clearToken();
    writeCachedUser(null);
    setUser(null);
  }

  return (
    <AuthContext.Provider value={{ user, loading, login, logout }}>
      {children}
    </AuthContext.Provider>
  );
}

export function useAuth() {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth must be used inside AuthProvider");
  return ctx;
}