param(
    [string]$RhinoSystem = 'F:\Program Files\Rhino 8\System',
    [switch]$ProbeOnly,
    [switch]$Runner,
    [string]$OutputDirectory
)
$ErrorActionPreference = 'Stop'
$taskRoot = $PSScriptRoot
$taskBuild = if ($OutputDirectory) { [IO.Path]::GetFullPath($OutputDirectory) } else { Join-Path $taskRoot 'build' }
New-Item -ItemType Directory -Force -Path $taskBuild | Out-Null
$taskCompiler = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
if (-not (Test-Path -LiteralPath $taskCompiler)) { throw '找不到系统 C# 编译器' }
$taskRhino = Join-Path $RhinoSystem 'RhinoCommon.dll'
$taskJson = Join-Path $RhinoSystem 'Newtonsoft.Json.Rhino.dll'
if (-not (Test-Path -LiteralPath $taskRhino)) { throw '找不到 RhinoCommon.dll' }
if ($ProbeOnly) {
    & $taskCompiler /nologo /codepage:65001 /target:exe /platform:x64 "/out:$taskBuild\QxNativeProbe.exe" "/reference:$taskRhino" (Join-Path $taskRoot 'src\NativeProbe.cs')
    if ($LASTEXITCODE -ne 0) { throw '原生探针编译失败' }
    return
}
$taskPluginSources = Get-ChildItem -LiteralPath (Join-Path $taskRoot 'src') -Filter '*.cs' | Where-Object { $_.Name -notin @('NativeProbe.cs','NativeRunner.cs') } | ForEach-Object FullName
if ($taskPluginSources.Count -gt 0) {
    & $taskCompiler /nologo /codepage:65001 /target:library /platform:x64 "/out:$taskBuild\QxEarthwork.Rhino8.rhp" "/reference:$taskRhino" "/reference:$taskJson" /reference:System.Drawing.dll /reference:System.Windows.Forms.dll $taskPluginSources
    if ($LASTEXITCODE -ne 0) { throw 'Rhino 插件编译失败' }
    $taskSourceHashes = [ordered]@{}
    foreach ($taskSource in $taskPluginSources) {
        $taskSourceHashes['src/' + [IO.Path]::GetFileName($taskSource)] = (Get-FileHash -LiteralPath $taskSource -Algorithm SHA256).Hash.ToLowerInvariant()
    }
    $taskManifest = [ordered]@{
        schema_version = '1.0'
        target_runtime = 'net48-x64'
        rhino_version = [Diagnostics.FileVersionInfo]::GetVersionInfo($taskRhino).FileVersion
        plugin_sha256 = (Get-FileHash -LiteralPath "$taskBuild\QxEarthwork.Rhino8.rhp" -Algorithm SHA256).Hash.ToLowerInvariant()
        source_files = $taskSourceHashes
        built_at_utc = [DateTime]::UtcNow.ToString('o')
    }
    $taskManifest | ConvertTo-Json -Depth 5 | Set-Content -LiteralPath "$taskBuild\plugin-manifest.json" -Encoding utf8
}
if (-not $ProbeOnly) {
    & $taskCompiler /nologo /codepage:65001 /target:exe /platform:x64 /main:QxEarthwork.Rhino8.NativeRunner "/out:$taskBuild\QxNativeRunner.exe" "/reference:$taskRhino" "/reference:$taskJson" /reference:System.Drawing.dll /reference:System.Windows.Forms.dll $taskPluginSources (Join-Path $taskRoot 'src\NativeRunner.cs')
    if ($LASTEXITCODE -ne 0) { throw '原生验算器编译失败' }
    $taskManifest.runner_sha256 = (Get-FileHash -LiteralPath "$taskBuild\QxNativeRunner.exe" -Algorithm SHA256).Hash.ToLowerInvariant()
    $taskManifest.runner_source_sha256 = (Get-FileHash -LiteralPath "$taskRoot\src\NativeRunner.cs" -Algorithm SHA256).Hash.ToLowerInvariant()
    $taskManifest | ConvertTo-Json -Depth 5 | Set-Content -LiteralPath "$taskBuild\plugin-manifest.json" -Encoding utf8
}
