$ErrorActionPreference="Stop"
Set-Location (Split-Path $PSScriptRoot)
New-Item -Type Directory -Force work | Out-Null
$env:PYINSTALLER_CONFIG_DIR=(Resolve-Path work).Path
$env:TEMP=$env:PYINSTALLER_CONFIG_DIR
$env:TMP=$env:TEMP
python -B -m PyInstaller --noconfirm --noupx --collect-submodules numpy --exclude-module numpy.tests --exclude-module numpy._core.tests --exclude-module pytest --windowed --onedir --name AutoQC --specpath work --workpath work/build --distpath work/dist --add-data "$((Resolve-Path src/templates).Path);templates" --exclude-module matplotlib --exclude-module scipy --exclude-module pandas --exclude-module torch --exclude-module IPython src/desktop.py
if ($LASTEXITCODE -ne 0) {throw "Build failed"}
$destination = "work/dist/AutoQC"
New-Item -ItemType Directory -Force "$destination/tools" | Out-Null
foreach($exe in "ffmpeg.exe","ffprobe.exe"){
    $file=(Get-Command $exe -CommandType Application -ErrorAction Stop).Source
    Copy-Item -LiteralPath $file -Destination "$destination/tools/$exe"
}
Copy-Item -LiteralPath README.md -Destination $destination
