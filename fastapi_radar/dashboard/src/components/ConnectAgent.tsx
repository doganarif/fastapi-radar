import { useRef, useState } from "react";
import { readPreference, settings, storePreference } from "../settings";
import { useText } from "../text";
import { Choice, Code, CopyButton } from "./common";

const AGENT = "agent";
const AGENTS = ["claude", "codex", "cursor", "other"] as const;
type Agent = (typeof AGENTS)[number];

/** What to run, or to put into a file, so that an agent finds Radar. */
function setup(agent: Agent, url: string): { file?: string; text: string } {
  const header = "Authorization: Bearer <token>";
  switch (agent) {
    case "claude": {
      const command = `claude mcp add --transport http radar ${url}`;
      return { text: settings.auth ? `${command} --header "${header}"` : command };
    }
    case "codex": {
      const command = `codex mcp add radar --url ${url}`;
      return { text: settings.auth ? `${command} --bearer-token-env-var RADAR_TOKEN` : command };
    }
    case "cursor": {
      const headers = settings.auth ? { headers: { Authorization: "Bearer <token>" } } : {};
      return {
        file: ".cursor/mcp.json",
        text: JSON.stringify({ mcpServers: { radar: { url, ...headers } } }, null, 2),
      };
    }
    case "other":
      return { text: settings.auth ? `${url}\n${header}` : url };
  }
}

export function ConnectAgent() {
  const t = useText();
  const dialog = useRef<HTMLDialogElement>(null);
  const [agent, setAgent] = useState<Agent>(
    () => AGENTS.find((name) => name === readPreference(AGENT)) ?? "claude",
  );
  const { file, text } = setup(agent, `${location.origin}${settings.basePath}mcp`);

  const choose = (choice: Agent) => {
    storePreference(AGENT, choice);
    setAgent(choice);
  };
  return (
    <>
      <button className="connect" onClick={() => dialog.current?.showModal()}>
        {t.connectAgent}
      </button>
      <dialog
        ref={dialog}
        aria-labelledby="connect-title"
        onClick={(event) => event.target === dialog.current && dialog.current?.close()}
      >
        <div>
          <h2 id="connect-title">{t.connectTitle}</h2>
          <p>{t.connectText}</p>
          <Choice
            label={t.agent}
            options={{ claude: "Claude Code", codex: "Codex", cursor: "Cursor", other: t.otherAgent }}
            value={agent}
            onChange={choose}
          />
          {file && (
            <p>
              <code>{file}</code>
            </p>
          )}
          <Code>{text}</Code>
          {settings.auth && <p>{t.connectAuth}</p>}
          <p>
            {t.connectThen} <q>{t.connectPrompt}</q>
          </p>
          <div className="actions">
            <CopyButton key={agent} className="button primary" label={t.copy} text={async () => text} />
            <button className="button" onClick={() => dialog.current?.close()}>
              {t.close}
            </button>
          </div>
        </div>
      </dialog>
    </>
  );
}
