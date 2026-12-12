"use client";

/**
 * Clerk sign-in (fork). Only rendered when NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY is set, i.e. inside <ClerkProvider>.
 * New users pick brand or influencer once; the api creates their HypeUp account (POST /auth/onboard).
 */
import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { Show, SignInButton, SignOutButton, SignUpButton, useAuth, useUser } from "@clerk/nextjs";
import type { AccountRole, User } from "@contracts/types";
import { api, clearSession, setTokenProvider, writeSession } from "@/lib/api";
import { ApiError, errorText } from "@/lib/errors";

const INTENT = "hypeup-signup-role";  // which role card the person signed up from

/** Hands Clerk's short-lived session token to the api client. */
export function ClerkBridge() {
  const { isSignedIn, getToken } = useAuth();
  useEffect(() => {
    setTokenProvider(isSignedIn ? () => getToken() : null);
    if (isSignedIn === false) clearSession();
  }, [isSignedIn, getToken]);
  return null;
}

/** Create account / Sign in buttons under a role card, for people who aren't signed in. */
export function ClerkRoleActions({ role }: { role: AccountRole }) {
  // Clerk Core 3: <Show when=...> replaces the removed <SignedIn> / <SignedOut>.
  return <Show when="signed-out">
    <div className="role-accounts">
      <SignUpButton mode="modal"><button type="button" className="button primary" onClick={() => localStorage.setItem(INTENT, role)}>
        Create {role === "BRAND" ? "a brand" : "an influencer"} account</button></SignUpButton>
      <SignInButton mode="modal"><button type="button" className="button" onClick={() => localStorage.removeItem(INTENT)}>Sign in</button></SignInButton>
    </div>
  </Show>;
}

/** After Clerk sign-in: open the right workspace, or finish sign-up by choosing a role. */
export function ClerkGate() {
  return <Show when="signed-in"><Gate /></Show>;
}

function Gate() {
  const router = useRouter();
  const { user } = useUser();
  const [needsRole, setNeedsRole] = useState(false);
  const [problem, setProblem] = useState("");
  const [busy, setBusy] = useState(false);

  function open(account: { user: User }) {
    writeSession({ token: "", user: account.user, clerk: true });
    router.push(account.user.role === "BRAND" ? "/brand" : "/influencer");
  }

  async function finish(role: AccountRole) {
    setBusy(true);
    setProblem("");
    try {
      const name = user?.fullName || user?.username || user?.primaryEmailAddress?.emailAddress || "HypeUp user";
      open(await api.onboard({ role, displayName: name, email: user?.primaryEmailAddress?.emailAddress }));
      localStorage.removeItem(INTENT);
    } catch (error) {
      setProblem(errorText(error));
    } finally {
      setBusy(false);
    }
  }

  useEffect(() => {
    if (!user) return;
    api.me().then(open).catch(error => {
      if (error instanceof ApiError && error.code === "ONBOARDING_REQUIRED") {
        const intended = localStorage.getItem(INTENT) as AccountRole | null;
        if (intended === "BRAND" || intended === "INFLUENCER") finish(intended);
        else setNeedsRole(true);
      } else setProblem(errorText(error));
    });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [user]);

  if (!needsRole && !problem) return <p className="muted" role="status">Signing you in…</p>;
  return <div className="panel stack" role="region" aria-label="Finish signing up">
    {needsRole && <>
      <h3>One last step: how will you use HypeUp?</h3>
      <p className="muted">You can't change this later.</p>
      <div className="row">
        <button type="button" className="button primary" disabled={busy} onClick={() => finish("BRAND")}>I’m with a brand</button>
        <button type="button" className="button" disabled={busy} onClick={() => finish("INFLUENCER")}>I’m an influencer</button>
      </div>
    </>}
    {problem && <p className="error" role="alert">{problem}</p>}
  </div>;
}

/** Sign out of Clerk and forget the HypeUp session. */
export function ClerkSignOut() {
  return <SignOutButton redirectUrl="/"><button type="button" className="text-button" onClick={clearSession}>Sign out</button></SignOutButton>;
}
