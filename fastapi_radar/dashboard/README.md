# FastAPI Radar Dashboard

A React and TypeScript app without further runtime dependencies. The built version in `dist/` is tracked in git and ships with the Python package, so rebuild and commit it together with your changes.

```bash
npm install
npm run dev    # http://localhost:5173/__radar/, expects your FastAPI app on port 8000
npm run build  # type-checks and writes dist/
```

| Path | What it holds |
| --- | --- |
| `src/pages/` | One file per tab |
| `src/components/` | What the pages share |
| `src/text.ts` | Every text, in English and Chinese |
| `src/api.ts` | Types of the API, loading and live updates |
| `src/styles.css` | Colors and styles for both themes |
