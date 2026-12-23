export type Theme = "auto" | "light" | "dark";

interface Settings {
  basePath: string;
  version: string;
  theme: Theme;
  mcp: boolean;
  auth: boolean;
}

// Radar writes its settings into the page. They are missing under `npm run dev`.
const embedded = document.querySelector<HTMLMetaElement>('meta[name="radar-settings"]');

export const settings: Settings = embedded
  ? JSON.parse(embedded.content)
  : { basePath: "/__radar/", version: "dev", theme: "auto", mcp: true, auth: false };

/** Read a stored preference. Browsers can refuse storage altogether. */
export function readPreference(name: string): string | null {
  try {
    return localStorage.getItem(name);
  } catch {
    return null;
  }
}

export function storePreference(name: string, value: string): void {
  try {
    localStorage.setItem(name, value);
  } catch {
    // The choice then lasts until the page is closed.
  }
}

const THEME = "theme";

export function currentTheme(): Theme {
  const stored = readPreference(THEME);
  return stored === "light" || stored === "dark" || stored === "auto" ? stored : settings.theme;
}

export function applyTheme(theme: Theme): void {
  document.documentElement.dataset.theme = theme;
}

export function chooseTheme(theme: Theme): void {
  storePreference(THEME, theme);
  applyTheme(theme);
}
