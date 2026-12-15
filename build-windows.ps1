$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true
python -m pip install --disable-pip-version-check -r requirements-build.txt
python -m PyInstaller --clean --noconfirm --onefile --console --distpath src-tauri/collector-bin --name 1688-collector src-tauri/collector/sourcing_collector.py
if (!(Test-Path 'src-tauri/collector-bin/1688-collector.exe')) { throw 'Collector executable was not created' }
npm ci
& ./node_modules/.bin/tauri.cmd build --bundles nsis,msi
$exe = Get-ChildItem 'src-tauri/target/release/bundle/nsis/*.exe' | Select-Object -First 1
$msi = Get-ChildItem 'src-tauri/target/release/bundle/msi/*.msi' | Select-Object -First 1
if (!$exe -or !$msi) { throw 'Expected both EXE and MSI installers' }
@($exe, $msi) | ForEach-Object {
    $hash = (Get-FileHash $_.FullName -Algorithm SHA256).Hash.ToLower()
    "$hash  $($_.Name)"
} | Set-Content 'src-tauri/target/release/bundle/SHA256SUMS.txt' -Encoding ascii
