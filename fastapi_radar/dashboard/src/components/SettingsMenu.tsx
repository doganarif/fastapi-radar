import { useState } from "react";
import { callApi } from "../api";
import { Theme, chooseTheme, currentTheme, settings } from "../settings";
import { LANGUAGES, Language, useText } from "../text";
import { Choice, ConfirmButton } from "./common";

export function SettingsMenu({
  language,
  onLanguage,
  onCleared,
}: {
  language: Language;
  onLanguage: (language: Language) => void;
  onCleared: () => void;
}) {
  const t = useText();
  const [theme, setTheme] = useState(currentTheme);
  const [failed, setFailed] = useState(false);

  const change = (choice: Theme) => {
    chooseTheme(choice);
    setTheme(choice);
  };
  const clear = () =>
    callApi("clear", "DELETE").then(
      () => {
        setFailed(false);
        onCleared();
      },
      () => setFailed(true),
    );

  return (
    <>
      <button popoverTarget="settings">{t.settings}</button>
      <div id="settings" popover="auto" className="popover">
        <div className="setting">
          <span>{t.theme}</span>
          <Choice label={t.theme} options={t.themes} value={theme} onChange={change} />
        </div>
        <div className="setting">
          <span>{t.language}</span>
          <Choice label={t.language} options={LANGUAGES} value={language} onChange={onLanguage} />
        </div>
        <dl className="shortcuts">
          {[
            [["J", "K"], t.shortcutMove],
            [["/"], t.shortcutFilter],
            [["C"], t.shortcutCopy],
          ].map(([keys, meaning]) => (
            <div key={String(meaning)}>
              <dt>{meaning}</dt>
              <dd>
                {[keys].flat().map((key) => (
                  <kbd key={key}>{key}</kbd>
                ))}
              </dd>
            </div>
          ))}
        </dl>
        <div className="setting">
          <span className="mute">{t.version(settings.version)}</span>
          <ConfirmButton label={t.clear} question={t.clearConfirm} onConfirm={clear} />
        </div>
        {failed && (
          <p className="bad" role="alert">
            {t.clearFailed}
          </p>
        )}
      </div>
    </>
  );
}
