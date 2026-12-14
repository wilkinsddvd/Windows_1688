$ErrorActionPreference = 'Stop'
$PSNativeCommandUseErrorActionPreference = $true
python -m pip install --disable-pip-version-check -r requirements-build.txt
python -m PyInstaller --clean --noconfirm --onefile --console --distpath src-tauri/collector-bin --name 1688-collector src-tauri/collector/sourcing_collector.py
if (!(Test-Path 'src-tauri/collector-bin/1688-collector.exe')) { throw 'Collector executable was not created' }
npm ci
& ./node_modules/.bin/tauri.cmd build --bundles nsis
$installer = Get-ChildItem 'src-tauri/target/release/bundle/nsis/*.exe' | Select-Object -First 1
if (!$installer) { throw 'NSIS installer was not created' }
Get-FileHash $installer.FullName -Algorithm SHA256 | ForEach-Object { "$($_.Hash.ToLower())  $($installer.Name)" } | Set-Content 'src-tauri/target/release/bundle/nsis/SHA256SUMS.txt' -Encoding ascii
