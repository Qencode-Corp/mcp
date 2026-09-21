---
recipe: drm_doverunner
title: DoveRunner DRM (cenc_drm via CPIX)
when_to_use: User wants Widevine/PlayReady packaging with DoveRunner as the KMS (CPIX key exchange + license token). Not EZDRM/BuyDRM/ExpressPlay, and not forensic watermarking.
output_count: 1 advanced_dash or advanced_hls format block
needs_destination: optional — omit and the encrypted output goes to 24-hour temp storage (warn the user; players need a stable manifest URL for production). Folder prefix, no trailing slash. Never fabricate a destination.
based_on: content/tutorials/transcoding/drm/doverunner.md
---

# Recipe — DoveRunner DRM

DoveRunner (formerly PallyCon) issues CENC keys via CPIX. Qencode encrypts with `cenc_drm` the same way as EZDRM Widevine — only the key source and playback headers differ.

This is **not** `qencode://recipe/drm_forensic_watermark` (invisible A/B leak tracing).

## 1. Get keys from DoveRunner CPIX

`POST https://drm-kms.doverunner.com/v2/cpix/doverunner/getKey/{kms-token}` with a CPIX XML body (`Content-Type: application/xml`). Widevine `systemId` is `edef8ba9-79d6-4ace-a3c8-27dcd51d21ed`. The root `id` is your content ID.

Map the CPIX response into `cenc_drm`:

| Qencode field | From CPIX |
|---------------|-----------|
| `key_id` | `ContentKey@kid`, **dashes stripped** (hex) |
| `key` | `pskc:PlainValue`, base64 → hex |
| `iv` | `explicitIV` if present, base64 → hex |
| `pssh` | `cpix:PSSH` as-is (base64) |
| `la_url` | `https://drm-license.doverunner.com/ri/licenseManager.do` (Widevine and PlayReady) |

Do this on the **user's backend** with their KMS token. Do not invent keys.

## 2. Qencode job (DASH + Widevine)

```json
{
  "query": {
    "source": "https://example.com/source.mp4",
    "encoder_version": 2,
    "format": [
      {
        "output": "advanced_dash",
        "stream": [
          {
            "video_codec": "libx264",
            "audio_codec": "libfdk_aac",
            "width": 1280,
            "height": 720,
            "bitrate": 3000,
            "audio_bitrate": 128,
            "framerate": "30",
            "keyframe": "60"
          }
        ],
        "cenc_drm": {
          "key_id": "e2b281bafba58760cfa65ae6f3ddd630",
          "key": "c608c2426e4e7520b8b50f0b825f6e52",
          "iv": "34773976613968717467636c65756531",
          "pssh": "AAAAUXBzc2gAAAAA7e+LqXnWSs6jyCfc1R0h7QAAADEIARIQ4rKBuvulh2DPplrm893WMBoKZG92ZXJ1bm5lciIPdGVzdC1jb250ZW50LTAx",
          "la_url": "https://drm-license.doverunner.com/ri/licenseManager.do"
        }
      }
    ]
  }
}
```

`stream[]` is required. The hex values above are **examples from the tutorial** — replace them with the user's CPIX response.

## 3. Playback (not Qencode API)

The player needs the manifest URL, the DoveRunner license URL, and a **server-minted** license token (10-minute TTL) as header `pallycon-customdata-v2`. Never mint tokens in the browser. `content_id` on the token must match the CPIX root `id`.

Inline `open_player` cannot play DRM / signed-cookie streams yet — tell the user to use Qencode Player (or another EME player) with those headers.

## Schema pointers

- `start_encode2.query.format[].cenc_drm` — same object as EZDRM Widevine
- License/token flow is **outside** this API (DoveRunner SDK)

See also: `qencode://recipe/drm_widevine_ezdrm` (EZDRM CPIX, different KMS), `qencode://recipe/drm_forensic_watermark`.

## Gotchas

- Missing CPIX material → do not submit a dummy `cenc_drm` block. Walk the user through CPIX first.
- `key_id` is hex **without dashes**.
- Forensic watermarking is a different DoveRunner product (`forensic_watermark` on HLS).
- Disclose 24-hour temp storage when `destination` is omitted; DRM playback usually needs a durable destination.
