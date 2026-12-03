import { RefreshCw, WifiOff } from "lucide-react";
import { useCallback, useEffect, useState } from "react";
import { getMe, type Me } from "../api/client";
import ChatPage from "../features/chat/ChatPage";
import { BrandMark } from "../components/Brand";
import { takeAuthError } from "../features/auth/authErrors";
import LoginPage from "../features/auth/LoginPage";
import { useTheme } from "../theme/useTheme";

type AuthState =
  | { kind: "loading" }
  | { kind: "signedOut"; notice?: string }
  | { kind: "signedIn"; me: Me }
  | { kind: "offline"; notice: string };

// Read once at start-up. Doing it inside an effect lost the message in
// development: React runs effects twice, and the second run found the
// parameter already removed from the URL.
const INITIAL_AUTH_ERROR = takeAuthError();

export default function App() {
  const [auth, setAuth] = useState<AuthState>({ kind: "loading" });
  const [theme, setTheme] = useTheme();

  const refresh = useCallback(async (notice?: string) => {
    try {
      const me = await getMe();
      setAuth(me ? { kind: "signedIn", me } : { kind: "signedOut", notice });
    } catch (err) {
      setAuth({ kind: "offline", notice: (err as Error).message });
    }
  }, []);

  useEffect(() => {
    void refresh(INITIAL_AUTH_ERROR);
  }, [refresh]);

  switch (auth.kind) {
    case "loading":
      return (
        <div className="page-center" aria-busy="true">
          <div className="state-card">
            <BrandMark size={22} />
            <span className="spinner spinner-lg" role="status" aria-label="Loading" />
          </div>
        </div>
      );
    case "offline":
      return (
        <div className="page-center">
          <div className="state-card">
            <span className="icon-tile" aria-hidden>
              <WifiOff size={18} />
            </span>
            <h2>Can't reach the server</h2>
            <p className="muted">{auth.notice}</p>
            <button className="btn btn-primary" onClick={() => void refresh()}>
              <RefreshCw size={16} aria-hidden /> Try again
            </button>
          </div>
        </div>
      );
    case "signedOut":
      return <LoginPage notice={auth.notice} theme={theme} onThemeChange={setTheme} />;
    case "signedIn":
      return (
        <ChatPage
          me={auth.me}
          theme={theme}
          onThemeChange={setTheme}
          onSignedOut={(notice) => setAuth({ kind: "signedOut", notice })}
        />
      );
  }
}
