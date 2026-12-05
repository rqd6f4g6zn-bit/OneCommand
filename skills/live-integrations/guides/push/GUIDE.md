# Integration C: Firebase / APNs Push Notifications

Part of the `live-integrations` skill, loaded only when the spec needs it (`skill-catalog.py read live-integrations/push --phase N`).

Applies if `firebase` in production_dependencies.

### C1: Install Firebase Admin SDK

```bash
npm install firebase-admin --save 2>/dev/null || true
```

### C2: Firebase Admin singleton — `lib/firebase-admin.ts`

```typescript
import * as admin from 'firebase-admin';

function getFirebaseAdmin() {
  if (admin.apps.length > 0) return admin.app();

  const serviceAccount = process.env.FIREBASE_SERVICE_ACCOUNT_JSON;
  if (!serviceAccount) {
    console.warn('FIREBASE_SERVICE_ACCOUNT_JSON not set — push notifications disabled');
    return null;
  }

  return admin.initializeApp({
    credential: admin.credential.cert(JSON.parse(serviceAccount)),
  });
}

export const firebaseAdmin = getFirebaseAdmin();

export async function sendPushNotification({
  token,
  title,
  body,
  data,
}: {
  token: string;
  title: string;
  body: string;
  data?: Record<string, string>;
}) {
  if (!firebaseAdmin) return { success: false, error: 'Firebase not configured' };

  try {
    await firebaseAdmin.messaging().send({
      token,
      notification: { title, body },
      data,
      apns: {
        payload: { aps: { sound: 'default', badge: 1 } },
      },
      android: {
        priority: 'high',
        notification: { sound: 'default', channelId: 'default' },
      },
    });
    return { success: true };
  } catch (err: unknown) {
    const message = err instanceof Error ? err.message : String(err);
    console.error('Push notification failed:', message);
    return { success: false, error: message };
  }
}
```

### C3: Push token registration route — `app/api/notifications/register/route.ts`

```typescript
import { NextRequest, NextResponse } from 'next/server';
import { getServerSession } from 'next-auth';
import { authOptions } from '@/lib/auth';
import { db } from '@/lib/db';
import { z } from 'zod';

const schema = z.object({ fcmToken: z.string().min(1) });

export async function POST(req: NextRequest) {
  const session = await getServerSession(authOptions);
  if (!session?.user?.id) {
    return NextResponse.json({ error: 'Unauthorized' }, { status: 401 });
  }

  const { fcmToken } = schema.parse(await req.json());

  await db.user.update({
    where: { id: session.user.id },
    data: { fcmToken },
  });

  return NextResponse.json({ ok: true });
}
```

Add `fcmToken String?` to User model in `prisma/schema.prisma`.

### C4: Add Firebase env vars to .env.example

```bash
cat >> .env.example << 'EOF'

# Firebase / Push Notifications
# Download from Firebase Console → Project Settings → Service Accounts → Generate new private key
# Then: cat firebase-adminsdk-xxx.json | python3 -c "import json,sys; print(json.dumps(json.load(sys.stdin)))"
FIREBASE_SERVICE_ACCOUNT_JSON=
EOF
```

### C5: Flutter — Firebase push setup (if mobile in build_targets)

`lib/core/services/push_notification_service.dart`:
```dart
import 'package:firebase_core/firebase_core.dart';
import 'package:firebase_messaging/firebase_messaging.dart';
import 'package:flutter_local_notifications/flutter_local_notifications.dart';

@pragma('vm:entry-point')
Future<void> _firebaseMessagingBackgroundHandler(RemoteMessage message) async {
  await Firebase.initializeApp();
  // Background message handled — can show local notification here
}

class PushNotificationService {
  static final _localNotifications = FlutterLocalNotificationsPlugin();
  static const _channel = AndroidNotificationChannel(
    'default',
    'Default Notifications',
    description: 'General app notifications',
    importance: Importance.high,
  );

  static Future<void> initialize() async {
    FirebaseMessaging.onBackgroundMessage(_firebaseMessagingBackgroundHandler);

    await _localNotifications.initialize(
      const InitializationSettings(
        android: AndroidInitializationSettings('@mipmap/ic_launcher'),
        iOS: DarwinInitializationSettings(
          requestAlertPermission: true,
          requestBadgePermission: true,
          requestSoundPermission: true,
        ),
      ),
    );

    await _localNotifications
        .resolvePlatformSpecificImplementation<AndroidFlutterLocalNotificationsPlugin>()
        ?.createNotificationChannel(_channel);

    // Request permission
    final settings = await FirebaseMessaging.instance.requestPermission(
      alert: true, badge: true, sound: true,
    );
    debugPrint('Push permission: ${settings.authorizationStatus}');

    // Handle foreground messages
    FirebaseMessaging.onMessage.listen((message) {
      final notification = message.notification;
      if (notification == null) return;
      _localNotifications.show(
        notification.hashCode,
        notification.title,
        notification.body,
        NotificationDetails(
          android: AndroidNotificationDetails(
            _channel.id, _channel.name,
            channelDescription: _channel.description,
            importance: Importance.high,
            priority: Priority.high,
          ),
          iOS: const DarwinNotificationDetails(),
        ),
      );
    });
  }

  static Future<String?> getToken() => FirebaseMessaging.instance.getToken();
}
```

### C6: `google-services.json` placeholder + instructions

```bash
cat > google-services.json.template << 'EOF'
{
  "_comment": "REPLACE THIS FILE: Download google-services.json from Firebase Console → Project Settings → Your Apps → Android app → Download google-services.json. Place it at android/app/google-services.json",
  "project_info": { "project_id": "YOUR_PROJECT_ID" }
}
EOF

cat > GoogleService-Info.plist.template << 'EOF'
<?xml version="1.0" encoding="UTF-8"?>
<!-- REPLACE THIS FILE: Download GoogleService-Info.plist from Firebase Console → Project Settings → Your Apps → iOS app → Download GoogleService-Info.plist. Place it at ios/Runner/GoogleService-Info.plist -->
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict><key>PROJECT_ID</key><string>YOUR_PROJECT_ID</string></dict></plist>
EOF
```

---
