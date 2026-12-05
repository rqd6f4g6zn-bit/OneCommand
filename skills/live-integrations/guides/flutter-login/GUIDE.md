# Integration D: Flutter Social Login

Part of the `live-integrations` skill, loaded only when the spec needs it (`skill-catalog.py read live-integrations/flutter-login --phase N`).

Applies if `oauth` in production_dependencies AND mobile in build_targets.

### D1: Add packages to pubspec.yaml

```yaml
  google_sign_in: ^6.2.1
  sign_in_with_apple: ^6.1.1
```

### D2: Google Sign-In service — `lib/features/auth/data/social_auth_service.dart`

```dart
import 'package:google_sign_in/google_sign_in.dart';
import 'package:sign_in_with_apple/sign_in_with_apple.dart';
import 'package:dio/dio.dart';

class SocialAuthService {
  final Dio _dio;
  SocialAuthService(this._dio);

  Future<Map<String, dynamic>?> signInWithGoogle() async {
    try {
      final googleUser = await GoogleSignIn().signIn();
      if (googleUser == null) return null;

      final googleAuth = await googleUser.authentication;
      final response = await _dio.post('/auth/social/google', data: {
        'idToken': googleAuth.idToken,
        'accessToken': googleAuth.accessToken,
      });
      return response.data as Map<String, dynamic>;
    } catch (e) {
      rethrow;
    }
  }

  Future<Map<String, dynamic>?> signInWithApple() async {
    try {
      final credential = await SignInWithApple.getAppleIDCredential(
        scopes: [
          AppleIDAuthorizationScopes.email,
          AppleIDAuthorizationScopes.fullName,
        ],
      );
      final response = await _dio.post('/auth/social/apple', data: {
        'identityToken': credential.identityToken,
        'authorizationCode': credential.authorizationCode,
        'givenName': credential.givenName,
        'familyName': credential.familyName,
      });
      return response.data as Map<String, dynamic>;
    } catch (e) {
      rethrow;
    }
  }
}
```

### D3: Social Login API routes (web, calls NextAuth internally)

`app/api/auth/social/google/route.ts`:
```typescript
import { NextRequest, NextResponse } from 'next/server';
import { OAuth2Client } from 'google-auth-library';
import { db } from '@/lib/db';
import { signJwt } from '@/lib/jwt';

const client = new OAuth2Client(process.env.GOOGLE_CLIENT_ID);

export async function POST(req: NextRequest) {
  const { idToken } = await req.json();
  const ticket = await client.verifyIdToken({ idToken, audience: process.env.GOOGLE_CLIENT_ID });
  const payload = ticket.getPayload();
  if (!payload?.email) return NextResponse.json({ error: 'Invalid token' }, { status: 400 });

  const user = await db.user.upsert({
    where: { email: payload.email },
    create: { email: payload.email, name: payload.name, image: payload.picture, emailVerified: new Date() },
    update: { name: payload.name ?? undefined, image: payload.picture ?? undefined },
  });

  const jwt = await signJwt({ userId: user.id, email: user.email });
  return NextResponse.json({ token: jwt, user: { id: user.id, email: user.email, name: user.name } });
}
```
