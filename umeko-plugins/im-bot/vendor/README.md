# IMBot dependencies

* Tencent openclaw-weixin (MIT), npm @tencent-weixin/openclaw-weixin@2.4.10.
  The transport files are dist/src/api/{api,types}.js, dist/src/cdn/{aes-ecb,cdn-url}.js
  and dist/src/util/redact.js.
  Only the package identity, version, module type and ilink_appid are needed.
  auth/accounts.js and util/logger.js are Umeko adapters for the OpenClaw host.
* qrcode-terminal@0.12.0, vendor/QRCode (Kazuhiko Arase, MIT). The package's
  Apache-2.0 license is also included. Only the matrix encoder is used.

Sources omit source map references and trailing whitespace. When updating,
verify the pinned npm archives and run the IMBot tests before shipping.
3a6260c4e0d80bd527a3f930e90ea2348c03646621f25aa0bd960ee205a0a706  qrcode-terminal-0.12.0.tgz
69dd18af16a992edbe3700d244f9591ab52f5f58abfe976a9f1250bd8eacdbbb  tencent-weixin-openclaw-weixin-2.4.10.tgz

## Feishu and QQ WebSocket transports

`transport.cjs` bundles the Feishu WebSocket client and dispatcher from
`@larksuiteoapi/node-sdk@1.77.0` and the WebSocket client from `ws@8.21.0`.
See `transport-NOTICES.txt` for license texts and included dependency versions.
The adapters in `../scripts/` use the platform protocols documented by
[OpenClaw Feishu](https://docs.openclaw.ai/channels/feishu) and
[QQ Bot](https://docs.openclaw.ai/channels/qqbot). The OpenClaw host and the
QQ QR connector are not bundled. The QQ adapter uses manual app credentials.

To refresh in a clean temporary directory, install the specified versions of
the two runtime packages and `esbuild@0.27.2`. Create `sdk.mjs` with these exports.

```js
export {WSClient, EventDispatcher} from '@larksuiteoapi/node-sdk'
export {default as WebSocket} from 'ws'
```

```sh
node_modules/.bin/esbuild sdk.mjs --bundle --platform=node --main-fields=module,main --target=node22 --format=cjs --minify --legal-comments=external --metafile=meta.json --outfile=sdk.cjs
```

Review the included packages in `meta.json`, copy `sdk.cjs` to `transport.cjs`
and combine `sdk.cjs.LEGAL.txt` and the included packages’ licenses into
`transport-NOTICES.txt`. Verify `node --test tests/im-bot.test.mjs` and
`tests/im_bot_ui_smoke.py` before shipping.

SHA-256 of the checked-in bundle and the npm archives used as protocol references

```text
6b6e20b866f0ca2724b99651583b2318cfbf397b0886edf0c6630b61eb18ab5d  transport.cjs
f80c739ad55e303b575b0054a3158fb4c8b585c306d3891d7fcf8edb2c0d9b2b  openclaw-feishu-2026.12.12.tgz
d81a3fa7e5330fee08d8abfde628d3efede2cb3d24961702e7a3493ec23266a9  openclaw-qqbot-2026.7.1.tgz
```
