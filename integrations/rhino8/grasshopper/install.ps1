param(
    [string]$BuildDirectory,
    [string]$DefinitionDirectory,
    [string]$RhinoBuildDirectory,
    [string]$InstallDirectory,
    [switch]$VerifyOnly
)

$ErrorActionPreference = 'Stop'
$taskRoot = $PSScriptRoot
$taskRhinoRoot = Split-Path -Parent $taskRoot
$taskBuild = if ($BuildDirectory) { [IO.Path]::GetFullPath($BuildDirectory) } else { Join-Path $taskRoot 'build' }
$taskRhinoBuild = if ($RhinoBuildDirectory) { [IO.Path]::GetFullPath($RhinoBuildDirectory) } else { Join-Path $taskRhinoRoot 'build' }
$taskDefinitions = if ($DefinitionDirectory) { [IO.Path]::GetFullPath($DefinitionDirectory) } else { Join-Path $taskRoot 'definitions' }
if ([string]::IsNullOrWhiteSpace($env:APPDATA)) { throw '未找到当前用户 APPDATA 目录，不能确定工作台安装位置。' }
$taskInstall = Join-Path $env:APPDATA 'Grasshopper\Libraries\QxEarthwork'
$taskRhinoInstall = Join-Path $env:APPDATA 'QxEarthwork\Rhino8'
if ($InstallDirectory -and [IO.Path]::GetFullPath($InstallDirectory).TrimEnd('\', '/') -ne [IO.Path]::GetFullPath($taskInstall).TrimEnd('\', '/')) {
    throw '工作台使用固定安装位置。InstallDirectory 仅兼容传入 APPDATA\Grasshopper\Libraries\QxEarthwork，不接受其他位置。'
}

# 安装时不终止用户程序；Rhino 关闭后才允许覆盖本组程序集。
if (-not $VerifyOnly -and @(Get-Process -Name 'Rhino' -ErrorAction SilentlyContinue).Count -gt 0) {
    throw '检测到 Rhino 正在运行。请关闭所有 Rhino 窗口后重新安装 Rhino 挖填工作台。'
}
$taskRequired = @('QxEarthwork.Grasshopper.gha', 'QxEarthwork.Rhino8.rhp', 'QxNativeRunner.exe', 'plugin-manifest.json', 'grasshopper-manifest.json')
foreach ($taskFilename in $taskRequired) {
    if (-not (Test-Path -LiteralPath (Join-Path $taskBuild $taskFilename) -PathType Leaf)) {
        throw "构建文件缺失，请先运行 build.ps1：$taskFilename"
    }
}
$taskRhinoRequired = @('QxEarthwork.Rhino8.rhp', 'QxNativeRunner.exe', 'plugin-manifest.json')
foreach ($taskFilename in $taskRhinoRequired) {
    if (-not (Test-Path -LiteralPath (Join-Path $taskRhinoBuild $taskFilename) -PathType Leaf)) {
        throw "Rhino 工作台构建文件缺失，请先运行上级 build.ps1 -Runner：$taskFilename"
    }
}

function Confirm-PackageDigest {
    param([string]$Source, [string]$Digest, [string]$Label)
    if (-not (Test-Path -LiteralPath $Source -PathType Leaf)) { throw "必要文件缺失：$Label" }
    $taskActualDigest = (Get-FileHash -LiteralPath $Source -Algorithm SHA256).Hash.ToLowerInvariant()
    if ($Digest -notmatch '^[0-9a-fA-F]{64}$' -or $taskActualDigest -ne $Digest) {
        throw "构建清单与文件摘要不一致：$Label"
    }
}

# 安装前核对主要程序集，避免把不同次构建的计算器与电池组混用。
$taskManifest = Get-Content -LiteralPath (Join-Path $taskBuild 'grasshopper-manifest.json') -Raw -Encoding UTF8 | ConvertFrom-Json
$taskGhNativeManifest = Get-Content -LiteralPath (Join-Path $taskBuild 'plugin-manifest.json') -Raw -Encoding UTF8 | ConvertFrom-Json
$taskRhinoManifest = Get-Content -LiteralPath (Join-Path $taskRhinoBuild 'plugin-manifest.json') -Raw -Encoding UTF8 | ConvertFrom-Json
foreach ($taskEntry in @(
    @{ Filename = 'QxEarthwork.Grasshopper.gha'; Digest = $taskManifest.gha_sha256 },
    @{ Filename = 'QxNativeRunner.exe'; Digest = $taskManifest.runner_sha256 },
    @{ Filename = 'QxEarthwork.Rhino8.rhp'; Digest = $taskManifest.plugin_sha256 },
    @{ Filename = 'QxNativeRunner.exe'; Digest = $taskGhNativeManifest.runner_sha256 },
    @{ Filename = 'QxEarthwork.Rhino8.rhp'; Digest = $taskGhNativeManifest.plugin_sha256 }
)) {
    Confirm-PackageDigest (Join-Path $taskBuild $taskEntry.Filename) $taskEntry.Digest "GH/$($taskEntry.Filename)"
}
Confirm-PackageDigest (Join-Path $taskRhinoBuild 'QxEarthwork.Rhino8.rhp') $taskRhinoManifest.plugin_sha256 'Rhino/QxEarthwork.Rhino8.rhp'
Confirm-PackageDigest (Join-Path $taskRhinoBuild 'QxNativeRunner.exe') $taskRhinoManifest.runner_sha256 'Rhino/QxNativeRunner.exe'
if ($taskManifest.host_sha256) {
    Confirm-PackageDigest (Join-Path $taskBuild 'QxGrasshopperHost.exe') $taskManifest.host_sha256 'GH/QxGrasshopperHost.exe'
}

# 两次编译的程序集摘要可以不同，但主界面和内部电池必须采用同一套原生业务源码。
foreach ($taskCoreSource in @('BridgeClient.cs', 'CalculationEngine.cs', 'NativeGeometry.cs', 'NativeAlignment.cs', 'NativeTerrainClip.cs', 'NativeTerrainQuality.cs', 'NativeUnits.cs',
    'NativeBooleanRecovery.cs', 'NativeSolidMembership.cs', 'NativeEdgeRecovery.cs', 'NativeTrimRecovery.cs', 'NativeSectionRecovery.cs')) {
    $taskNativeKey = 'src/' + $taskCoreSource
    $taskGhKey = 'integrations/rhino8/' + $taskNativeKey
    $taskNativeSource = $taskRhinoManifest.source_files.PSObject.Properties[$taskNativeKey]
    $taskGhSource = $taskManifest.source_files.PSObject.Properties[$taskGhKey]
    if (-not $taskNativeSource -or -not $taskGhSource -or $taskNativeSource.Value -notmatch '^[0-9a-fA-F]{64}$' -or $taskNativeSource.Value -ne $taskGhSource.Value) {
        throw "Rhino 工作台与 GH 电池的原生源码版本不一致，请先重新构建两套产物：$taskCoreSource"
    }
}

$taskDefinitionPrefix = 'integrations/rhino8/grasshopper/definitions/'
$taskReadmeKey = 'integrations/rhino8/grasshopper/README.zh-CN.md'
if (-not $taskManifest.definition_files -or -not $taskManifest.documentation_files) {
    throw '构建清单没有定义、样例或说明文档摘要，请先运行 Update-DefinitionsManifest.ps1。'
}
foreach ($taskRelative in @('渠系挖填_离线预览.gh', '渠系挖填_主程序联动.gh', 'samples/rectangular_channel.json')) {
    if (-not $taskManifest.definition_files.PSObject.Properties[$taskDefinitionPrefix + $taskRelative]) {
        throw "构建清单缺少必要交付文件：$taskRelative"
    }
}
if (-not $taskManifest.documentation_files.PSObject.Properties[$taskReadmeKey]) {
    throw '构建清单缺少必要交付文件：README.zh-CN.md'
}

# 清单也必须符合允许范围；样例保留 samples 子目录，保证定义中的相对路径有效。
$taskDeliveryFiles = @()
foreach ($taskProperty in $taskManifest.definition_files.PSObject.Properties) {
    if (-not $taskProperty.Name.StartsWith($taskDefinitionPrefix, [StringComparison]::Ordinal)) {
        throw "定义清单路径不在允许范围：$($taskProperty.Name)"
    }
    $taskRelative = $taskProperty.Name.Substring($taskDefinitionPrefix.Length)
    if ($taskRelative -notmatch '^[^\\/:]+\.gh$' -and $taskRelative -cne 'samples/rectangular_channel.json') {
        throw "定义清单文件不在允许范围：$taskRelative"
    }
    $taskDeliveryFiles += @{ Source = Join-Path $taskDefinitions $taskRelative; Relative = $taskRelative; Digest = $taskProperty.Value }
}
foreach ($taskProperty in $taskManifest.documentation_files.PSObject.Properties) {
    if ($taskProperty.Name -cne $taskReadmeKey) { throw "说明文档不在允许范围：$($taskProperty.Name)" }
    $taskDeliveryFiles += @{ Source = Join-Path $taskRoot 'README.zh-CN.md'; Relative = 'README.zh-CN.md'; Digest = $taskProperty.Value }
}
foreach ($taskEntry in $taskDeliveryFiles) {
    if (-not (Test-Path -LiteralPath $taskEntry.Source -PathType Leaf)) {
        throw "必要交付文件缺失：$($taskEntry.Relative)"
    }
    $taskActual = (Get-FileHash -LiteralPath $taskEntry.Source -Algorithm SHA256).Hash.ToLowerInvariant()
    if ($taskEntry.Digest -notmatch '^[0-9a-fA-F]{64}$' -or $taskActual -ne $taskEntry.Digest) {
        throw "交付文件与清单摘要不一致：$($taskEntry.Relative)"
    }
}
if ($VerifyOnly) {
    Write-Host "工作台交付包校验通过：Rhino 与 GH 两套程序集、共享原生源码身份，以及 $($taskDeliveryFiles.Count) 个定义、样例和说明文件；未执行安装。"
    Write-Host "Rhino 工作台目标：$taskRhinoInstall"
    Write-Host "内部 Grasshopper 目标：$taskInstall"
    return
}

# 构建目录直接提供运行依赖；仅复制本产品运行文件、配置和 DLL，不带入日志或临时测试产物。
$taskRuntimePattern = '^(QxEarthwork\..+\.(rhp|gha)|QxNativeRunner\.exe|QxGrasshopperHost\.exe|plugin-manifest\.json|grasshopper-manifest\.json|.+\.dll|.+\.config)$'
$taskRuntimeFiles = @()
foreach ($taskPackage in @(
    @{ Build = $taskRhinoBuild; Install = $taskRhinoInstall },
    @{ Build = $taskBuild; Install = $taskInstall }
)) {
    foreach ($taskFile in @(Get-ChildItem -LiteralPath $taskPackage.Build -File | Where-Object { $_.Name -match $taskRuntimePattern })) {
        # GHA 只放入 GH 标准库；Rhino 会把已注册 RHP 的目录也加入 GH 搜索路径。
        if ($taskPackage.Install -eq $taskRhinoInstall -and $taskFile.Extension -ieq '.gha') { continue }
        if ($taskPackage.Install -eq $taskRhinoInstall -and $taskFile.Name -ieq 'QxGrasshopperHost.exe') { continue }
        $taskRuntimeFiles += @{ Source = $taskFile.FullName; Destination = Join-Path $taskPackage.Install $taskFile.Name }
    }
}
foreach ($taskEntry in $taskDeliveryFiles) {
    $taskRuntimeFiles += @{ Source = $taskEntry.Source; Destination = Join-Path $taskInstall $taskEntry.Relative }
}
$taskRhinoReadme = Join-Path $taskRhinoRoot 'README.zh-CN.md'
if (Test-Path -LiteralPath $taskRhinoReadme -PathType Leaf) {
    $taskRuntimeFiles += @{ Source = $taskRhinoReadme; Destination = Join-Path $taskRhinoInstall 'README.zh-CN.md' }
}

# 仅迁移以前由本产品安装的重复 GHA；摘要不符时保留文件并停止，不触碰其他插件。
$taskDuplicateGha = Join-Path $taskRhinoInstall 'QxEarthwork.Grasshopper.gha'
$taskRetiredGha = $null
if (Test-Path -LiteralPath $taskDuplicateGha -PathType Leaf) {
    $taskOldManifestPath = Join-Path $taskRhinoInstall 'grasshopper-manifest.json'
    if (-not (Test-Path -LiteralPath $taskOldManifestPath -PathType Leaf)) { throw '重复 GHA 缺少原安装摘要，未修改该文件。' }
    $taskOldManifest = Get-Content -LiteralPath $taskOldManifestPath -Raw -Encoding UTF8 | ConvertFrom-Json
    Confirm-PackageDigest $taskDuplicateGha $taskOldManifest.gha_sha256 '旧 Rhino 目录/QxEarthwork.Grasshopper.gha'
    $taskRetiredGha = [IO.Path]::GetFullPath((Join-Path $taskRhinoInstall ('retired-runtime\' + $taskOldManifest.gha_sha256 + '\QxEarthwork.Grasshopper.gha.disabled')))
    $taskInstallPrefix = [IO.Path]::GetFullPath($taskRhinoInstall).TrimEnd('\', '/') + [IO.Path]::DirectorySeparatorChar
    if (-not $taskRetiredGha.StartsWith($taskInstallPrefix, [StringComparison]::OrdinalIgnoreCase) -or
        -not [IO.Path]::GetFullPath($taskDuplicateGha).StartsWith($taskInstallPrefix, [StringComparison]::OrdinalIgnoreCase)) {
        throw '重复 GHA 备份路径超出本产品安装目录。'
    }
    if (Test-Path -LiteralPath $taskRetiredGha -PathType Leaf) {
        Confirm-PackageDigest $taskRetiredGha $taskOldManifest.gha_sha256 '已有重复 GHA 备份'
    }
}

# 写入前检查两套同名文件能否覆盖；不删除其他插件、目录或用户工程。
foreach ($taskEntry in $taskRuntimeFiles) {
    if (Test-Path -LiteralPath $taskEntry.Destination -PathType Leaf) {
        try {
            $taskLockCheck = [IO.File]::Open($taskEntry.Destination, [IO.FileMode]::Open, [IO.FileAccess]::ReadWrite, [IO.FileShare]::None)
            $taskLockCheck.Dispose()
        } catch {
            throw "已有工作台文件被占用或不可写，安装已停止：$($taskEntry.Destination)。$($_.Exception.Message)"
        }
    }
}
if ($taskRetiredGha) {
    $taskLockCheck = [IO.File]::Open($taskDuplicateGha, [IO.FileMode]::Open, [IO.FileAccess]::ReadWrite, [IO.FileShare]::None)
    $taskLockCheck.Dispose()
    New-Item -ItemType Directory -Force -Path (Split-Path -Parent $taskRetiredGha) | Out-Null
    if (Test-Path -LiteralPath $taskRetiredGha -PathType Leaf) {
        Remove-Item -LiteralPath $taskDuplicateGha -ErrorAction Stop
    } else {
        Move-Item -LiteralPath $taskDuplicateGha -Destination $taskRetiredGha -ErrorAction Stop
    }
}
foreach ($taskEntry in $taskRuntimeFiles) {
    New-Item -ItemType Directory -Force -Path (Split-Path -Parent $taskEntry.Destination) | Out-Null
    Copy-Item -LiteralPath $taskEntry.Source -Destination $taskEntry.Destination -Force -ErrorAction Stop
}

# 只校正本产品已知来源的现有注册项；统一从 GH 标准目录加载 RHP，消除开发目录旁置 GHA。
$taskCanonicalPlugin = [IO.Path]::GetFullPath((Join-Path $taskInstall 'QxEarthwork.Rhino8.rhp'))
$taskKnownPluginSources = @($taskBuild, $taskRhinoBuild, $taskInstall, $taskRhinoInstall,
    (Join-Path $taskRoot 'build'), (Join-Path $taskRhinoRoot 'build')) | ForEach-Object {
        [IO.Path]::GetFullPath((Join-Path $_ 'QxEarthwork.Rhino8.rhp'))
    }
$taskPluginRegistry = 'HKCU:\Software\McNeel\Rhinoceros\8.0\Plug-Ins'
if (Test-Path -LiteralPath $taskPluginRegistry) {
    foreach ($taskKey in Get-ChildItem -LiteralPath $taskPluginRegistry) {
        $taskIdentity = Get-ItemProperty -LiteralPath $taskKey.PSPath -ErrorAction SilentlyContinue
        if ($taskIdentity.EnglishName -cne 'QxEarthwork.Rhino8' -and $taskIdentity.Name -cne 'QxEarthwork.Rhino8') { continue }
        $taskPluginKey = Join-Path $taskKey.PSPath 'PlugIn'
        $taskRegistration = Get-ItemProperty -LiteralPath $taskPluginKey -Name FileName -ErrorAction SilentlyContinue
        if (-not $taskRegistration -or -not $taskRegistration.FileName) { continue }
        $taskRegisteredFile = [IO.Path]::GetFullPath($taskRegistration.FileName)
        if ($taskKnownPluginSources -icontains $taskRegisteredFile) {
            Set-ItemProperty -LiteralPath $taskPluginKey -Name FileName -Value $taskCanonicalPlugin
        }
    }
}
Write-Host "Rhino 挖填工作台已部署：$taskRhinoInstall"
Write-Host "内部 Grasshopper 实现及开发定义已部署：$taskInstall"
Write-Host '普通使用：主程序“土石方” → “打开 Rhino 挖填工作台”；工作台加载后也可在 Rhino 输入 QxEarthwork。'
Write-Host '普通用户无需打开 Grasshopper、填写会话路径或建筑物 ID，也无需连接电池。'
