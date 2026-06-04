"use client";

import Link from "next/link";
import { ReactNode } from "react";
import { useAuthToken } from "@/hooks/useAuthToken";
import styles from "./Layout.module.css";

export function Layout({ children }: { children: ReactNode }) {
  const { isAuthenticated, user, loginWithRedirect, logout, skipAuth } = useAuthToken();

  return (
    <div className={styles.wrapper}>
      <header className={styles.header}>
        <Link href="/" className={styles.logo}>
          <span className={styles.logoIcon}>⚖</span>
          Contract Generator
        </Link>
        <nav className={styles.nav}>
          <Link href="/">Generate</Link>
          <Link href="/ingest">Upload Templates</Link>
        </nav>
        <div className={styles.auth}>
          {isAuthenticated ? (
            <>
              <span className={styles.user}>
                {skipAuth ? "Dev Mode" : user?.email || user?.name}
              </span>
              {!skipAuth && (
                <button className="btn-secondary" onClick={() => logout()}>
                  Logout
                </button>
              )}
            </>
          ) : (
            <button className="btn-primary" onClick={() => loginWithRedirect()}>
              Login
            </button>
          )}
        </div>
      </header>
      <main className={styles.main}>{children}</main>
    </div>
  );
}
