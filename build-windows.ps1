$ErrorActionPreference = 'Stop'
python -m pip install --disable-pip-version-check -r requirements-build.txt
python -m PyInstaller --clean --noconfirm --onefile --console --name 1688-collector src-tauri/collector/sourcing_collector.py
if (!(Test-Path 'dist/1688-collector.exe')) { throw 'Collector executable was not created' }
npm ci
npm run tauri build -- --bundles nsis
$installer = Get-ChildItem 'src-tauri/target/release/bundle/nsis/*.exe' | Select-Object -First 1
if (!$installer) { throw 'NSIS installer was not created' }
Get-FileHash $installer.FullName -Algorithm SHA256 | ForEach-Object { "$($_.Hash.ToLower())  $($installer.Name)" } | Set-Content 'src-tauri/target/release/bundle/nsis/SHA256SUMS.txt' -Encoding ascii
