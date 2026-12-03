# Frontend

Vue 3, Vite, TypeScript, Pinia, Vue Router, Tailwind CSS 4, and shadcn-vue web UI for Portfolio Optimizer.

## Install and run

From `frontend/`:

```bash
npm install
npm run dev      # starts on http://127.0.0.1:9000, proxying /api/v1 and /health to 127.0.0.1:8000
npm run build
```

See [`vite.config.ts`](./vite.config.ts) for server host/port, `PORTFOLIO_API_TARGET`, and build settings.

## Lint, typecheck, and tests

```bash
npm run lint        # Prettier + ESLint autofix
npm run lint:check  # check only
npm run typecheck   # vue-tsc --noEmit
npm test            # Vitest unit/store tests
```

## Browser E2E tests

Install Playwright's Chromium binary once, then run the browser suite:

```bash
npm run test:e2e:install
npm run test:e2e
```

The suite launches Vite and a local FastAPI backend against a temporary SQLite database on ephemeral loopback ports. It uses policy-only fixtures and mock OAuth transport; real E\*TRADE and live broker sync must be tested manually by a human.
