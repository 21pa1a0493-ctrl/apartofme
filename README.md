# A Part of Me — new standalone backend

This is a fresh Python service for Hari Priya's existing A Part of Me APK. It is completely independent of the old Pocket Tarun and Family deployments. There is no APK, Android code, gateway, second server, local voice model, database, or copied secret here. The only production entry point is server.py.

## 1. GitHub setup

Extract the ZIP into Documents; it creates a-part-of-me-fresh/backend. Run:

    cd ~/Documents/a-part-of-me-fresh/backend
    git init -b main
    git add .
    git commit -m "Fresh standalone backend"

Create an empty private GitHub repository called a-part-of-me-fresh-backend. Copy its actual URL and run:

    git remote add origin https://github.com/YOUR_USERNAME/a-part-of-me-fresh-backend.git
    git push -u origin main

Do not reuse the old repository or delete the old Render service. Never commit API keys, pairing tokens, or personal recordings.

## 2. Render setup (manual, recommended)

Create a NEW Web Service, select the NEW GitHub repository, and choose Docker runtime. Choose the free instance if available. Since the backend folder itself is the Git repository root, leave Root Directory blank. Keep the default Docker command. The health check path is /.

In Environment, add these variables:

| Key | Value |
| --- | --- |
| GROQ_API_KEY | Your valid, private Groq key for this app |
| GROQ_MODEL | openai/gpt-oss-120b (or your working Groq chat model) |
| FISH_API_KEY | Your private Fish Audio API key |
| FISH_VOICE_ID | Your own authorized voice model ID, accessible to this Fish account |
| PAIRING_TOKEN | New random secret, minimum 16 characters |

Create a pairing token on your computer with:

    python3 -c 'import secrets; print(secrets.token_hex(24))'

Copy it privately into Render and the APK. Do not paste it in public chat or screenshots.

Optional variables: MAX_PER_MINUTE=8, MAX_PER_DAY=100, FISH_TIMEOUT=45 (seconds, at most 55). Render supplies PORT and RENDER_EXTERNAL_URL automatically. PUBLIC_BASE_URL is only needed to override the externally reachable HTTPS address. Do not add any old family variables.

Alternative: render.yaml defines an optional Render Blueprint with a free Docker web service. Use the manual setup above OR the Blueprint, not both. Make sure the service name is unique before using the Blueprint.

## 3. Connect the existing APK

When the new web service has deployed, open its new public URL in a browser and wait for {"status":"ok"}. This checks the server process, not provider billing.

Open A Part of Me > Settings > Cloud AI. Enter the NEW Render URL and pairing token. Save and Test connection. Send a short message to test Groq text and Fish cloned voice. The APK does not require rebuilding or reinstalling. Do not edit the Family APK or old backend.

## 4. Local testing (optional)

Python 3.10+ only; no pip dependencies. Run mocked tests with:

    python3 -m unittest -v test_server.py

For a live local test, copy .env.example to .env, edit ONLY on your machine, and run:

    set -a
    source .env
    set +a
    python3 server.py

The local server uses plain HTTP on port 10000 by default and should not be exposed directly to the internet; the Android app expects HTTPS. Audio links require a valid external HTTPS base. Production Render uses HTTPS.

## Notes

- The old APK expects /health, /chat and /audio/<random>.mp3; all are implemented. Only the pairing-token holder can request text or voice generation. Generated clips are temporary, high-entropy playback URLs, expiring after 15 minutes or sooner on cache eviction/restart. Treat each playback URL as private.
- No chat transcript is stored by the backend. Recent chat context is sent to Groq and the AI reply text is sent to Fish Audio if voice is enabled. Provider data policies and quotas still apply.
- Voice uses the explicit s3-pro-free model, with no automatic paid fallback. It is intended for testing and subject to Fish Audio's fair-use limits. A failure leaves the text response available.
- The shorter 45-second voice socket timeout (configurable up to 55) limits waiting before a voice failure, but does not increase the speed of Fish Audio itself. Free Render services may still sleep and use shared workspace quotas. A cold start plus provider latency may exceed the old APK's 90-second request timeout. Wait for the server to wake and test again.
- The included tests mock API providers. Live account access, voice quality and Render deployment are not verified.
- Revoke API keys and pairing tokens previously shared in chat or screenshots and use replacements.

API docs:
https://console.groq.com/docs/api-reference
https://docs.fish.audio/features/text-to-speech
https://docs.fish.audio/developer-guide/models-pricing/pricing-and-rate-limits
https://render.com/docs/blueprint-spec
# apartofme
