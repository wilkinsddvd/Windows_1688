# 1688 Cloud Desktop

Tauri 2 + React + TypeScript desktop client for Windows and macOS. The UI uses the shared HTTPS API at `https://xuanpin.wasapi.cn/sourcing-api`. The bundled Selenium collector is launched by the Tauri process and uses an independent Edge profile on Windows.

## Development

```bash
npm install
npm run tauri:dev
```

## Build

```bash
npm run tauri:build
```

Windows CI builds an NSIS installer with the collector resource included. Real 1688 collection still requires an interactive Edge login and a working public API route.
