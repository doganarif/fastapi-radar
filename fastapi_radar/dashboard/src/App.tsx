import { useEffect, useState } from "react";
import { Overview, useApi } from "./api";
import { Swap } from "./components/common";
import { ConnectAgent } from "./components/ConnectAgent";
import { SettingsMenu } from "./components/SettingsMenu";
import { PAGES, Page, address, follow, usePlace } from "./navigation";
import { Calls } from "./pages/Calls";
import { Endpoints } from "./pages/Endpoints";
import { Issues } from "./pages/Issues";
import { Logs } from "./pages/Logs";
import { Requests } from "./pages/Requests";
import { Tasks } from "./pages/Tasks";
import { settings, storePreference } from "./settings";
import {
  LANGUAGE_PREFERENCE,
  Language,
  LanguageContext,
  preferredLanguage,
  useText,
} from "./text";

const VIEWS = {
  requests: Requests,
  issues: Issues,
  endpoints: Endpoints,
  calls: Calls,
  logs: Logs,
  tasks: Tasks,
} satisfies Record<Page, unknown>;

export function App() {
  const [language, setLanguage] = useState(preferredLanguage);
  const chooseLanguage = (choice: Language) => {
    storePreference(LANGUAGE_PREFERENCE, choice);
    setLanguage(choice);
  };
  useEffect(() => {
    document.documentElement.lang = language;
  }, [language]);
  return (
    <LanguageContext value={language}>
      <Dashboard language={language} onLanguage={chooseLanguage} />
    </LanguageContext>
  );
}

function Dashboard({
  language,
  onLanguage,
}: {
  language: Language;
  onLanguage: (language: Language) => void;
}) {
  const t = useText();
  const place = usePlace();
  const [live, setLive] = useState(true);
  const [clearedAt, setClearedAt] = useState(0);
  const { data: overview, reload } = useApi<Overview>("overview", live ? 5000 : null);
  const View = VIEWS[place.page];
  // Few apps record background tasks, so the page is offered only when there are some.
  const pages = PAGES.filter(
    (page) => page !== "tasks" || place.page === "tasks" || Boolean(overview?.tasks),
  );

  useEffect(() => {
    document.title = `${t.pages[place.page]} · Radar`;
  }, [t, place.page]);

  return (
    <>
      <header>
        <strong>Radar</strong>
        <nav>
          {pages.map((page) => (
            <a
              key={page}
              href={address(page)}
              aria-current={page === place.page ? "page" : undefined}
              onClick={follow}
            >
              {t.pages[page]}
              {page === "issues" && Boolean(overview?.issues) && <em>{overview?.issues}</em>}
            </a>
          ))}
        </nav>
        <div className="tools">
          <button
            className="live"
            aria-pressed={live}
            title={live ? t.liveHint : t.pausedHint}
            onClick={() => setLive(!live)}
          >
            <i />
            <Swap shown={live ? t.live : t.paused} texts={[t.live, t.paused]} />
          </button>
          <SettingsMenu
            language={language}
            onLanguage={onLanguage}
            onCleared={() => {
              setClearedAt(Date.now());
              reload();
            }}
          />
          {settings.mcp && <ConnectAgent />}
        </div>
      </header>
      <main key={clearedAt}>
        <View place={place} live={live} />
      </main>
    </>
  );
}
