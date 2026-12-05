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
version: '3.8'
services:
  app:
    build: .
    ports:
      - "3000:3000"
    env_file: .env.local
    depends_on:
      - db
    environment:
      - DATABASE_URL=postgresql://postgres:postgres@db:5432/appdb
  db:
    image: postgres:16-alpine
    restart: always
    environment:
      POSTGRES_DB: appdb
      POSTGRES_USER: postgres
      POSTGRES_PASSWORD: postgres
    volumes:
      - postgres_data:/var/lib/postgresql/data
    ports:
      - "5432:5432"
volumes:
  postgres_data:
```

5. Generate `Dockerfile`:
```dockerfile
FROM node:20-alpine AS base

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
