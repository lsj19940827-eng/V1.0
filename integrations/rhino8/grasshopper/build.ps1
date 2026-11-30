param(
    [string]$RhinoSystem = 'F:\Program Files\Rhino 8\System',
    [string]$GrasshopperDirectory,
    [string]$OutputDirectory
)

$ErrorActionPreference = 'Stop'
$taskRoot = $PSScriptRoot
$taskRhinoRoot = Split-Path -Parent $taskRoot
$taskRepoRoot = [IO.Path]::GetFullPath((Join-Path $taskRhinoRoot '..\..'))
$taskBuild = if ($OutputDirectory) { [IO.Path]::GetFullPath($OutputDirectory) } else { Join-Path $taskRoot 'build' }
$taskGhDirectory = if ($GrasshopperDirectory) {
    [IO.Path]::GetFullPath($GrasshopperDirectory)
} else {
    Join-Path (Split-Path -Parent $RhinoSystem) 'Plug-ins\Grasshopper'
}
$taskCompiler = Join-Path $env:WINDIR 'Microsoft.NET\Framework64\v4.0.30319\csc.exe'
$taskRhino = Join-Path $RhinoSystem 'RhinoCommon.dll'
$taskJson = Join-Path $RhinoSystem 'Newtonsoft.Json.Rhino.dll'
$taskGrasshopper = Join-Path $taskGhDirectory 'Grasshopper.dll'
$taskGhIo = Join-Path $taskGhDirectory 'GH_IO.dll'
foreach ($taskDependency in @($taskCompiler, $taskRhino, $taskJson, $taskGrasshopper, $taskGhIo)) {
    if (-not (Test-Path -LiteralPath $taskDependency -PathType Leaf)) {
        throw "找不到编译依赖：$taskDependency"
    }
}

$taskComponentSources = @(Get-ChildItem -LiteralPath (Join-Path $taskRoot 'src') -Filter '*Components.cs' -File | Sort-Object Name | ForEach-Object FullName)
if ($taskComponentSources.Count -eq 0) { throw '没有找到 Grasshopper 电池组源文件（src/*Components.cs）' }
$taskSharedSources = @(Get-ChildItem -LiteralPath (Join-Path $taskRhinoRoot 'src') -Filter '*.cs' -File |
    Where-Object { $_.Name -notin @('NativeRunner.cs', 'NativeProbe.cs', 'Plugin.cs', 'WorkbenchPanel.cs') } |
    Sort-Object Name | ForEach-Object FullName)
$taskHostSource = Join-Path $taskRoot 'tools\GrasshopperHost.cs'
$taskHasHost = Test-Path -LiteralPath $taskHostSource -PathType Leaf

# 复用原生计算器的构建入口，输出放在本电池组目录，不改动上级共享构建目录。
New-Item -ItemType Directory -Force -Path $taskBuild | Out-Null
& (Join-Path $taskRhinoRoot 'build.ps1') -RhinoSystem $RhinoSystem -Runner -OutputDirectory $taskBuild
if ($LASTEXITCODE -ne 0) { throw '原生计算器构建失败' }

$taskGha = Join-Path $taskBuild 'QxEarthwork.Grasshopper.gha'
$taskReferences = @(
    "/reference:$taskRhino",
    "/reference:$taskJson",
    "/reference:$taskGrasshopper",
    "/reference:$taskGhIo",
    '/reference:System.Drawing.dll',
    '/reference:System.Windows.Forms.dll',
    '/reference:System.Core.dll'
)
# 系统编译器生成 .NET Framework 4.8 环境使用的 x64 程序集，限制为 C# 5 语法。
& $taskCompiler /nologo /codepage:65001 /target:library /platform:x64 /langversion:5 "/out:$taskGha" $taskReferences $taskSharedSources $taskComponentSources
if ($LASTEXITCODE -ne 0) { throw 'Grasshopper 电池组编译失败' }

$taskHost = Join-Path $taskBuild 'QxGrasshopperHost.exe'
if ($taskHasHost) {
    & $taskCompiler /nologo /codepage:65001 /target:exe /platform:x64 /langversion:5 "/out:$taskHost" "/reference:$taskGha" $taskReferences $taskHostSource
    if ($LASTEXITCODE -ne 0) { throw 'Grasshopper 验收程序编译失败' }
}

# 记录本次所有产物涉及的 C# 源文件，路径统一相对仓库根目录，便于跨机器核对。
$taskAllSources = @($taskSharedSources) + @($taskComponentSources) + @(
    (Join-Path $taskRhinoRoot 'src\NativeRunner.cs'),
    (Join-Path $taskRhinoRoot 'src\Plugin.cs')
    (Join-Path $taskRhinoRoot 'src\WorkbenchPanel.cs')
)
if ($taskHasHost) { $taskAllSources += $taskHostSource }
$taskSourceHashes = [ordered]@{}
$taskRepoPrefix = $taskRepoRoot.TrimEnd('\', '/') + [IO.Path]::DirectorySeparatorChar
foreach ($taskSource in @($taskAllSources | Sort-Object -Unique)) {
    $taskSourcePath = [IO.Path]::GetFullPath($taskSource)
    if (-not $taskSourcePath.StartsWith($taskRepoPrefix, [StringComparison]::OrdinalIgnoreCase)) {
        throw "源文件位于仓库目录之外：$taskSourcePath"
    }
    $taskRelative = $taskSourcePath.Substring($taskRepoPrefix.Length).Replace('\', '/')
    $taskSourceHashes[$taskRelative] = (Get-FileHash -LiteralPath $taskSourcePath -Algorithm SHA256).Hash.ToLowerInvariant()
}
$taskManifest = [ordered]@{
    schema_version = '1.0'
    target_runtime = 'net48-x64'
    language_version = 'C#5'
    rhino_version = [Diagnostics.FileVersionInfo]::GetVersionInfo($taskRhino).FileVersion
    grasshopper_version = [Diagnostics.FileVersionInfo]::GetVersionInfo($taskGrasshopper).FileVersion
    gha_sha256 = (Get-FileHash -LiteralPath $taskGha -Algorithm SHA256).Hash.ToLowerInvariant()
    runner_sha256 = (Get-FileHash -LiteralPath (Join-Path $taskBuild 'QxNativeRunner.exe') -Algorithm SHA256).Hash.ToLowerInvariant()
    plugin_sha256 = (Get-FileHash -LiteralPath (Join-Path $taskBuild 'QxEarthwork.Rhino8.rhp') -Algorithm SHA256).Hash.ToLowerInvariant()
    source_files = $taskSourceHashes
    built_at_utc = [DateTime]::UtcNow.ToString('o')
}
if ($taskHasHost) {
    $taskManifest.host_sha256 = (Get-FileHash -LiteralPath $taskHost -Algorithm SHA256).Hash.ToLowerInvariant()
}
$taskManifest | ConvertTo-Json -Depth 5 | Set-Content -LiteralPath (Join-Path $taskBuild 'grasshopper-manifest.json') -Encoding utf8
Write-Host "Grasshopper 电池组构建完成：$taskBuild"
Write-Host '生成 .gh 定义和样例后，请运行 Update-DefinitionsManifest.ps1 更新交付文件摘要。'
