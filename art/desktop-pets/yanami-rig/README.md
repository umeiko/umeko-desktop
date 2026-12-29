# Yanami Live 2.5D Rig (`umeko-live25d`)

Lightweight Live2D-class 2.5D parametric rig for Anna Yanami rendered natively in Qt Quick 6 RHI (Direct3D 11 / Metal / OpenGL) with zero external proprietary SDKs.

## Runtime Bundle (`umeko-plugins/desktop-pet/assets/yanami/live/`)

- `atlas.png` — Single 2048×2048 premultiplied RGBA texture atlas packing all 54 hand-painted layers (~1.9 MB).
- `rig.json` — Layer coordinates, atlas UVs, anatomical pivots, depth parallax weights, and deformer channels.
- `faces.png` — 5×4 hand-painted portrait sheet for `PetExpressionPicker.qml` (20 expressions).
- `hit.png` — Silhouette input mask for transparent frameless desktop windows.
- `shaders/*.qsb` — Cross-platform Qt Shader Baker binaries compiled from `shaders/*.vert` and `shaders/*.frag`:
  - `warp.vert` / `atlas.frag`: 2.5D spherical face turn, hair pendulum/wave, unified eye-socket blink/smile curve, brow curve, and cloth/limb bend.
  - `eye_mask.vert` / `eye_mask.frag`: Analytic inverse eyelid clipping over un-squashed round irises + sliding upper-eyelid cast shadow.

## Rebuilding Shaders

```powershell
qsb --glsl "100 es,120,150" --hlsl 50 --msl 12 -o <out>.qsb <src>
```

## Packaging Custom 2.0 Live2D/2.5D Pet ZIPs

Third-party and user-created 2.0 pets reuse the host's bundled `.qsb` shaders automatically (do **not** ship shaders or scripts inside the ZIP). Use the `create-umeko-pet` skill (`character_dev/skills/create-umeko-pet/scripts/pack_pet.py`) to build a `version: 2` `umeko-pet` ZIP containing `pet.json`, `live/rig.json`, `live/atlas.png`, and optional `live/hit.png` / `live/faces.png`.
