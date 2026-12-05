# OneCommand orchestrator — build targets beyond a plain web app

Read by the orchestrator (`commands/onecommand.md`, Phase 2) only for the targets the spec has. Read the
section of each target that is true and follow it; skip the rest.

## If `game` in build_targets OR app_type == "game":

**Game Agent** (`game-agent`) — handles the entire build:
- Invokes `game-engine-selector` → chooses Godot 4, Three.js, or Phaser 3
- Generates complete game project: all scenes, scripts, worlds, characters
- Generates all assets in parallel (`asset-generator`)
- 3D worlds are fully editable in the Godot Editor (built-in world designer)
- Exports for: Windows, macOS, Linux, Web, iOS, Android

Skip frontend-agent, backend-agent for pure game projects.

## If `ml` in build_targets OR app_type == "ml":

**ML Agent** (`onecommand:ml-agent`) — builds the AI/ML training project from `spec.ml` (`ml-builder` skill):
data pipeline with a committed sample, baseline, training with smoke + full configs, evaluation,
`MODEL_CARD.md`, FastAPI inference service, Dockerfile. It verifies with `quality-gate.sh`, which hands
ML specs to `hooks/ml-gate.py`: install → lint → tests → smoke training → metric ≥ `ml.metric.smoke_min`
→ model card → `POST /predict`.

Skip frontend-agent and backend-agent unless `web` is also in build_targets (a dashboard or app around
the model — then they build it against the inference API after the ML agent, with the API in `api_contract`).
Phase 4 runs the same gate; the acceptance and tour stages apply only to the web part.

## If `os` in build_targets OR app_type == "os":

**OS Agent** (`os-agent`) — handles the entire build:
- Generates complete custom Linux OS (Alpine server, Buildroot embedded, Debian desktop)
- All config files, build scripts, hardened SSH, firewall, services
- Docker test environment + QEMU boot test
- ISO creation workflow

Skip frontend-agent, backend-agent for pure OS projects.

## Web extras (dispatched together with the web agents, in the same message)

**If `mobile` in build_targets — also dispatch in parallel:**

**Mobile Agent** (`mobile-agent`):
- Creates complete Flutter or Expo app (iOS + Android, per spec)
- All screens from spec, GoRouter/expo-router navigation, Riverpod/Zustand state
- Retrofit/TanStack Query API layer, push notifications, app icons, splash
- Fastlane / EAS Build for automated App Store + Google Play release
- Uses Flutter at `~/.tooling/flutter/bin/flutter` (when Flutter stack)
- **Consults `21st-components` skill in REFERENCE mode** — uses 21st.dev as
  visual blueprint (information hierarchy, microinteractions) for onboarding,
  pricing, dashboard screens; reimplements in Tamagui/Flutter (not auto-installed
  since 21st.dev components are web-React)

**If the spec has a `voice` section (phone assistant):** the backend agent follows the `voice-agent` skill
(telephony webhooks, media-stream gateway, dialogue engine, `POST /api/voice/simulate`, actions, handover) and
writes `voice/scenarios/*.json` — one test call per intent plus the handover, every turn checking content;
`hooks/call-sim.py validate` must pass before Phase 4 (it also rejects TwiML `<Say>` and robotic speech engines).
Every spoken sentence uses the one configured neural voice, and `POST /api/voice/tts` serves it. The admin area
gets the setup wizard "Rufnummer verbinden" (voice-agent §2a). It covers call forwarding of the existing number,
a new number or SIP, credentials in the UI, a connection test, automatic webhook setup and a test call, and
`GET /api/voice/setup/status` reports the result. Small talk gets
its own intent, and so do complaints. The dialogue keeps the conversation state, so follow-up questions work.
With module `brand-voice`, the build writes the recording kit (`voice/recording/script.md`, `GUIDE.md`). The gate
plays every call plus four built-in probes (small talk, complaint, follow-up, caller identity) in its `tour` stage. With voice credentials, it
also saves voice samples to `.onecommand/calls/audio/` for listening.

**If `videos` is true (spec.media.videos — premium websites):** also dispatch a phase runner with the
`video-producer` skill in the same message. It cuts the user's footage from `media.raw_dir` (or builds
Ken-Burns shots from images, or a Remotion motion-graphics video when there is no footage), renders
`public/videos/*.mp4|webm|jpg` with `hooks/video.py render` and must pass `hooks/video.py check`. The
frontend agent embeds them as the skill describes (poster, muted loop, reduced-motion fallback, captions).
