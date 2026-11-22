# Portfolio Optimizer (frontend)

## Install the dependencies

```bash
npm install
```

### Dependency compatibility

Dependencies were checked against npm on 2026-11-12. TypeScript stays on `6.0.3`: the latest `vue-tsc`/Volar and TypeScript ESLint packages do not support TypeScript 7 yet; `7.0.2` fails both type checking and Vue compilation. Upgrade when those tools support it.

`npm audit --omit=dev` reports no vulnerabilities. The full audit may report moderate development-tool findings through transitive tooling dependencies. No forced downgrades or incompatible transitive overrides are applied.

### Start the app in development mode (HMR, error reporting, etc.)

```bash
npm run dev
```

### Format & Lint the files

```bash
npm run lint
```

...or just check formatting & linting:

```bash
npm run lint:check
```

### Build the app for production

```bash
npm run build
```

### Tests and type checks

```bash
npm test
npm run typecheck
npm run lint:check
npm run build
```

### Real-browser workflow checks

Install the Playwright-managed Chromium build once, then run the bounded browser suite:

```bash
npm run test:e2e:install
npm run test:e2e
```

The browser tests start the real standalone Vite development server with the normal app CSS and a separate loopback FastAPI/FakeBroker process backed by a newly created temporary SQLite file. Each process uses its own allocated loopback port; teardown stops and reaps the owned process groups and removes the temporary directory. No credentials, default database, or broker traffic are used. A focused test rejects database paths outside the temp-directory boundary.

The browser suite uses seeded data from a local FastAPI process backed by temporary SQLite and checks policy draft persistence and the explicit sync/recommendation/review workflow. `npm test` runs the retained pure Node unit suite; the browser checks and unit tests are separate evidence and do not claim live broker activity, screenshot approval, exhaustive accessibility, or trading acceptance.

### Customize the configuration

See [`vite.config.ts`](./vite.config.ts) for the local development/preview server, API proxies, and build settings.
