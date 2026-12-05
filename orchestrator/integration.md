# OneCommand orchestrator — Phase 3b integration steps

The task of the Phase 3b integration subagent (`commands/onecommand.md`). Work inside PROJECT_DIR and
return one `PHASE_RESULT` line listing how many mismatches you fixed.

1. Read the frontend API client:
```bash
cat lib/api.ts 2>/dev/null | head -60
```

2. Read the backend routes:
```bash
find app/api -name "route.ts" 2>/dev/null | head -10 | xargs head -20 2>/dev/null
```

3. Verify all API calls in `lib/api.ts` match actual routes in `app/api/`. Fix any mismatches:
   - Wrong HTTP method → correct it
   - Wrong URL path → correct it
   - Missing route → create it
   - Wrong request/response shape → align them

4. Generate `docker-compose.yml` if spec includes a database:
```yaml
services:
  app:
    build: .
    ports:
      - "3000:3000"
    env_file: .env.local
    depends_on:
      - db
    environment:
      - DATABASE_URL=postgresql://postgres:${POSTGRES_PASSWORD:-postgres}@db:5432/appdb
  db:
    image: postgres:16-alpine
    restart: always
    environment:
      POSTGRES_DB: appdb
      POSTGRES_USER: postgres
      POSTGRES_PASSWORD: ${POSTGRES_PASSWORD:-postgres}   # development default; production sets its own in .env
    volumes:
      - postgres_data:/var/lib/postgresql/data
    ports:
      - "127.0.0.1:5432:5432"                             # this machine only, never the network
volumes:
  postgres_data:
```

Add `POSTGRES_PASSWORD=` (empty, with a comment "set a long random value in production") to `.env.example`.

5. Generate `Dockerfile` (Node and database images are the ones in `hooks/stack-versions.json`):
```dockerfile
FROM node:24-alpine AS base

FROM base AS deps
WORKDIR /app
COPY package.json package-lock.json* ./
RUN npm ci

FROM base AS builder
WORKDIR /app
COPY --from=deps /app/node_modules ./node_modules
COPY . .
RUN npm run build

FROM base AS runner
WORKDIR /app
ENV NODE_ENV production
RUN addgroup --system --gid 1001 nodejs
RUN adduser --system --uid 1001 nextjs
COPY --from=builder /app/public ./public
COPY --from=builder --chown=nextjs:nodejs /app/.next/standalone ./
COPY --from=builder --chown=nextjs:nodejs /app/.next/static ./.next/static
USER nextjs
EXPOSE 3000
ENV PORT 3000
ENV HOSTNAME "0.0.0.0"
CMD ["node", "server.js"]
```

Add `output: 'standalone'` to `next.config.js` if not present.
