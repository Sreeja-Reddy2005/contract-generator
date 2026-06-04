"use client";

import { useAuth0 } from "@auth0/auth0-react";
import { useCallback, useEffect, useState } from "react";

const skipAuthEnv = process.env.NEXT_PUBLIC_SKIP_AUTH === "true";

function useAuth0Safe() {
  try {
    return useAuth0();
  } catch {
    return null;
  }
}

export function useAuthToken() {
  const skipAuth = skipAuthEnv;
  const auth0 = useAuth0Safe();
  const getAccessTokenSilently = auth0?.getAccessTokenSilently ?? (async () => null);
  const isAuthenticated = auth0?.isAuthenticated ?? false;
  const loginWithRedirect = auth0?.loginWithRedirect ?? (() => {});
  const user = auth0?.user;
  const logout = auth0?.logout ?? (() => {});
  const [token, setToken] = useState<string | null>(null);

  const refreshToken = useCallback(async () => {
    if (skipAuth) {
      setToken("dev-token");
      return "dev-token";
    }
    if (!isAuthenticated) {
      setToken(null);
      return null;
    }
    try {
      const t = await getAccessTokenSilently({
        authorizationParams: {
          audience: process.env.NEXT_PUBLIC_AUTH0_AUDIENCE,
        },
      });
      setToken(t);
      return t;
    } catch {
      setToken(null);
      return null;
    }
  }, [skipAuth, isAuthenticated, getAccessTokenSilently]);

  useEffect(() => {
    refreshToken();
  }, [refreshToken]);

  return {
    token,
    refreshToken,
    isAuthenticated: skipAuth || isAuthenticated,
    user,
    loginWithRedirect,
    logout,
    skipAuth,
  };
}
