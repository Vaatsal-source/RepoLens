"use client";

import { useSyncExternalStore } from "react";

const TOKEN_KEY = "repolens.token";
const USER_KEY = "repolens.user";

export function getToken() {
  if (typeof window === "undefined") return null;
  return window.localStorage.getItem(TOKEN_KEY);
}

export function getCachedUser() {
  try {
    return JSON.parse(window.localStorage.getItem(USER_KEY) || "null");
  } catch {
    return null;
  }
}

export function saveSession({ token, user }) {
  window.localStorage.setItem(TOKEN_KEY, token);
  window.localStorage.setItem(USER_KEY, JSON.stringify(user));
}

export function clearSession() {
  window.localStorage.removeItem(TOKEN_KEY);
  window.localStorage.removeItem(USER_KEY);
}

const noopSubscribe = () => () => {};

/** null on the server and during hydration, then true/false. Lets pages swap "Sign up" for "Open app". */
export function useSignedIn() {
  return useSyncExternalStore(noopSubscribe, () => Boolean(getToken()), () => null);
}
