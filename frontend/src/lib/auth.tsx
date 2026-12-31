import { createContext, type ReactNode, useCallback, useContext, useEffect, useMemo, useState } from "react";
import { api, ApiError, refreshSession, setAccessToken, setSessionEndHandler } from "./api";
import type { Me, Token } from "./types";

type State = { status: "loading" } | { status: "out" } | { status: "in"; me: Me } | { status: "offline"; message: string };

interface Auth {
  state: State;
  signIn: (path: "/auth/login" | "/auth/register", body: object) => Promise<void>;
  signOut: () => Promise<void>;
  reloadMe: () => Promise<void>;
  retry: () => void;
}
const Context = createContext<Auth | null>(null);

export function AuthProvider({ children }: { children: ReactNode }) {
  const [state, setState] = useState<State>({ status: "loading" });
  const reloadMe = useCallback(async () => setState({ status: "in", me: await api<Me>("GET", "/auth/me") }), []);
  const restore = useCallback(async () => {
    try {
      if (await refreshSession()) await reloadMe();
      else setState({ status: "out" });
    } catch (e) {
      setState({ status: "offline", message: e instanceof ApiError ? e.message : "Something went wrong." });
    }
  }, [reloadMe]);

  useEffect(() => {
    setSessionEndHandler(() => setState({ status: "out" }));
    void restore();
  }, [restore]);

  const value = useMemo<Auth>(
    () => ({
      state,
      reloadMe,
      retry: () => {
        setState({ status: "loading" });
        void restore();
      },
      signIn: async (path, body) => {
        setAccessToken(null);
        setAccessToken((await api<Token>("POST", path, body)).access_token);
        await reloadMe();
      },
      signOut: async () => {
        await api("POST", "/auth/logout"); // if this fails the cookie is still valid, so stay signed in
        setAccessToken(null);
        setState({ status: "out" });
      },
    }),
    [state, reloadMe, restore],
  );
  return <Context value={value}>{children}</Context>;
}

export function useAuth(): Auth {
  const auth = useContext(Context);
  if (!auth) throw new Error("useAuth needs AuthProvider");
  return auth;
}

/** The signed-in user, for pages behind the sign-in check. */
export function useMe(): Me & { can: (permission: string) => boolean } {
  const { state } = useAuth();
  if (state.status !== "in") throw new Error("not signed in");
  return { ...state.me, can: (p) => state.me.permissions.includes(p) };
}
