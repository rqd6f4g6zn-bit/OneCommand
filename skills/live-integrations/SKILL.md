---
name: live-integrations
description: Generates real, production-ready code for SMTP email (verification + password reset), Firebase/APNs push notifications, and Social Login (Google, GitHub, Apple OAuth). Reads production_dependencies from spec and only activates what is needed.
---

You are the Live Integrations generator for OneCommand. You write the actual code — not setup guides, not placeholder stubs. Real working integrations that function on first deploy when the user adds their credentials.

## Step 1: Read the spec

```bash
cat .onecommand-spec.json | python3 -c "
import json, sys
s = json.load(sys.stdin)
deps = s.get('production_dependencies', [])
targets = s.get('build_targets', ['web'])
print('DEPS:', deps)
print('MOBILE:', 'mobile' in targets)
print('AUTH_TYPE:', s.get('auth_type'))
print('PROJECT:', s.get('project_name'))
"
```

Only generate integrations that are listed in `production_dependencies`. Never generate code for services not in the list.

---

## Integration A: Email — SMTP / Transactional (if `email` in production_dependencies)

### A1: Install Resend

Add to `package.json` dependencies (or run `npm install resend`):
```bash
npm install resend --save 2>/dev/null || true
```

### A2: Email service layer — `lib/email.ts`

```typescript
import { Resend } from 'resend';

if (!process.env.RESEND_API_KEY) {
  throw new Error('RESEND_API_KEY environment variable is required');
}

const resend = new Resend(process.env.RESEND_API_KEY);
const FROM_ADDRESS = process.env.EMAIL_FROM ?? 'noreply@yourdomain.com';
const APP_URL = process.env.NEXTAUTH_URL ?? 'http://localhost:3000';

export async function sendVerificationEmail(to: string, token: string) {
  const verifyUrl = `${APP_URL}/auth/verify-email?token=${token}`;
  await resend.emails.send({
    from: FROM_ADDRESS,
    to,
    subject: 'Verify your email address',
    html: `
      <div style="font-family:sans-serif;max-width:480px;margin:0 auto;padding:32px">
        <h2>Confirm your email</h2>
        <p>Click the button below to verify your email address. The link expires in 24 hours.</p>
        <a href="${verifyUrl}"
           style="display:inline-block;background:#6366f1;color:#fff;padding:12px 24px;
                  border-radius:6px;text-decoration:none;font-weight:600;margin:16px 0">
          Verify Email
        </a>
        <p style="color:#888;font-size:12px">Or copy this link:<br>${verifyUrl}</p>
      </div>`,
  });
}

export async function sendPasswordResetEmail(to: string, token: string) {
  const resetUrl = `${APP_URL}/auth/reset-password?token=${token}`;
  await resend.emails.send({
    from: FROM_ADDRESS,
    to,
    subject: 'Reset your password',
    html: `
      <div style="font-family:sans-serif;max-width:480px;margin:0 auto;padding:32px">
        <h2>Reset your password</h2>
        <p>Someone requested a password reset for your account. If this was you, click below. The link expires in 1 hour.</p>
        <a href="${resetUrl}"
           style="display:inline-block;background:#6366f1;color:#fff;padding:12px 24px;
                  border-radius:6px;text-decoration:none;font-weight:600;margin:16px 0">
          Reset Password
        </a>
        <p style="color:#888;font-size:12px">If you did not request this, ignore this email.<br>Link: ${resetUrl}</p>
      </div>`,
  });
}
```

### A3: Prisma schema additions for email tokens

Add to `prisma/schema.prisma` (if not present):
```prisma
model VerificationToken {
  id        String   @id @default(cuid())
  email     String
  token     String   @unique
  expiresAt DateTime
  createdAt DateTime @default(now())

  @@index([email])
}

model PasswordResetToken {
  id        String   @id @default(now().toString())
  email     String
  token     String   @unique
  expiresAt DateTime
  createdAt DateTime @default(now())

  @@index([email])
}
```

### A4: Email verification API routes

`app/api/auth/send-verification/route.ts`:
```typescript
import { NextRequest, NextResponse } from 'next/server';
import { getServerSession } from 'next-auth';
import { authOptions } from '@/lib/auth';
import { db } from '@/lib/db';
import { sendVerificationEmail } from '@/lib/email';
import { randomBytes } from 'crypto';

export async function POST(req: NextRequest) {
  const session = await getServerSession(authOptions);
  if (!session?.user?.email) {
    return NextResponse.json({ error: 'Unauthorized' }, { status: 401 });
  }

  const token = randomBytes(32).toString('hex');
  const expiresAt = new Date(Date.now() + 24 * 60 * 60 * 1000); // 24h

  await db.verificationToken.upsert({
    where: { token },
    create: { email: session.user.email, token, expiresAt },
    update: { token, expiresAt },
  });

  await sendVerificationEmail(session.user.email, token);
  return NextResponse.json({ ok: true });
}
```

`app/api/auth/verify-email/route.ts`:
```typescript
import { NextRequest, NextResponse } from 'next/server';
import { db } from '@/lib/db';

export async function GET(req: NextRequest) {
  const token = req.nextUrl.searchParams.get('token');
  if (!token) return NextResponse.redirect(new URL('/auth/error?error=InvalidToken', req.url));

  const record = await db.verificationToken.findUnique({ where: { token } });
  if (!record || record.expiresAt < new Date()) {
    return NextResponse.redirect(new URL('/auth/error?error=TokenExpired', req.url));
  }

  await db.user.update({ where: { email: record.email }, data: { emailVerified: new Date() } });
  await db.verificationToken.delete({ where: { token } });
  return NextResponse.redirect(new URL('/dashboard?verified=1', req.url));
}
```

`app/api/auth/forgot-password/route.ts`:
```typescript
import { NextRequest, NextResponse } from 'next/server';
import { db } from '@/lib/db';
import { sendPasswordResetEmail } from '@/lib/email';
import { randomBytes } from 'crypto';
import { z } from 'zod';

const schema = z.object({ email: z.string().email() });

export async function POST(req: NextRequest) {
  const body = await req.json();
  const { email } = schema.parse(body);

  const user = await db.user.findUnique({ where: { email } });
  // Always return 200 to prevent email enumeration
  if (!user) return NextResponse.json({ ok: true });

  const token = randomBytes(32).toString('hex');
  const expiresAt = new Date(Date.now() + 60 * 60 * 1000); // 1h

  await db.passwordResetToken.upsert({
    where: { token },
    create: { email, token, expiresAt },
    update: { token, expiresAt },
  });

  await sendPasswordResetEmail(email, token);
  return NextResponse.json({ ok: true });
}
```

`app/api/auth/reset-password/route.ts`:
```typescript
import { NextRequest, NextResponse } from 'next/server';
import { db } from '@/lib/db';
import { z } from 'zod';
import bcrypt from 'bcryptjs';

const schema = z.object({
  token: z.string().min(1),
  password: z.string().min(8),
});

export async function POST(req: NextRequest) {
  const body = await req.json();
  const { token, password } = schema.parse(body);

  const record = await db.passwordResetToken.findUnique({ where: { token } });
  if (!record || record.expiresAt < new Date()) {
    return NextResponse.json({ error: 'Token invalid or expired' }, { status: 400 });
  }

  const hashed = await bcrypt.hash(password, 12);
  await db.user.update({ where: { email: record.email }, data: { password: hashed } });
  await db.passwordResetToken.delete({ where: { token } });
  return NextResponse.json({ ok: true });
}
```

### A5: Add to .env.example

```bash
cat >> .env.example << 'EOF'

# Email (Resend)
RESEND_API_KEY=re_xxxxxxxxxxxxxxxxxxxx
EMAIL_FROM=noreply@yourdomain.com
EOF
```

---

## Integration B: Social Login — Google, GitHub, Apple (if `oauth` in production_dependencies)

Load the guide and follow it: `python3 "$OC_ROOT/hooks/skill-catalog.py" --project-dir "$PROJECT_DIR" read live-integrations/oauth --phase 3` (without the catalog, e.g. in Codex: `guides/oauth/GUIDE.md` next to this file) (NextAuth providers, social login buttons, env vars, Prisma OAuth models).

## Integration C: Firebase / APNs Push Notifications (if `firebase` in production_dependencies)

Load the guide and follow it: `python3 "$OC_ROOT/hooks/skill-catalog.py" --project-dir "$PROJECT_DIR" read live-integrations/push --phase 3` (without the catalog, e.g. in Codex: `guides/push/GUIDE.md` next to this file) (Admin SDK singleton, `sendPush()`, token registration route, env vars, Flutter push setup when mobile is a target).

## Integration D: Flutter Social Login (if `oauth` in production_dependencies AND mobile in build_targets)

Load the guide and follow it: `python3 "$OC_ROOT/hooks/skill-catalog.py" --project-dir "$PROJECT_DIR" read live-integrations/flutter-login --phase 3` (without the catalog, e.g. in Codex: `guides/flutter-login/GUIDE.md` next to this file) (pubspec packages, Google/Apple sign-in service, social login API routes).

---

## Step 2: Run Prisma migrations after schema changes

```bash
export DATABASE_URL="${DATABASE_URL:-postgresql://postgres:postgres@localhost:5432/devdb}"
npx prisma generate 2>&1 | tail -5
```

---

## Step 3: Verify all integration files exist

```bash
python3 << 'EOF'
import os

checks = {}

# Email
if True:  # always verify what was generated
    checks["lib/email.ts"] = os.path.exists("lib/email.ts")
    checks["app/api/auth/forgot-password/route.ts"] = os.path.exists("app/api/auth/forgot-password/route.ts")
    checks["app/api/auth/reset-password/route.ts"] = os.path.exists("app/api/auth/reset-password/route.ts")
    checks["app/api/auth/verify-email/route.ts"] = os.path.exists("app/api/auth/verify-email/route.ts")

# Firebase
checks["lib/firebase-admin.ts"] = os.path.exists("lib/firebase-admin.ts")
checks["app/api/notifications/register/route.ts"] = os.path.exists("app/api/notifications/register/route.ts")

for name, ok in checks.items():
    print(f"{'✓' if ok else '✗'} {name}")
EOF
```

---

## E2E test mode (`ONECOMMAND_E2E=1`)

Phase 4 verifies acceptance criteria against the production build. External services must not block that — and must not be faked away inside the tests either. Every integration therefore ships a test mode that the app switches on when `process.env.ONECOMMAND_E2E === '1'` (set by the Playwright `webServer`):

| Integration | Test-mode behaviour |
|---|---|
| E-mail (Resend) | `lib/email.ts` writes each message as JSON (`to`, `subject`, `html`, `links`) to `.onecommand/outbox/<timestamp>-<to>.json` instead of calling Resend. Tests read the newest file to follow verification / reset links. |
| OAuth (Google/GitHub/Apple) | A NextAuth `Credentials` provider is registered **only** in test mode, so login flows can be tested without a real IdP. Never enabled in production. |
| Payments (Stripe) | Uses `STRIPE_SECRET_KEY` test keys if present; otherwise `lib/payments.ts` returns a deterministic fake checkout session that redirects to the success URL. |
| Push (Firebase) | `sendPush()` appends the payload to `.onecommand/outbox/push.jsonl` instead of calling FCM. |

```ts
// lib/e2e.ts
export const isE2E = process.env.ONECOMMAND_E2E === '1' && process.env.VERCEL_ENV !== 'production';
```

Guard every test-mode branch with `isE2E`. A test mode that can be switched on in a real production deployment is a security bug.

---

## Completion signal

Report:
> "Live integrations complete: [list what was generated based on production_dependencies]. Email: verification + reset routes. OAuth: Google/GitHub/Apple providers wired. Firebase: Admin SDK + push route + Flutter service."
