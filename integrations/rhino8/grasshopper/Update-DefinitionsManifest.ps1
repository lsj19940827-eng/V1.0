param(
    [string]$BuildDirectory
)

$ErrorActionPreference = 'Stop'
$taskRoot = $PSScriptRoot
$taskBuild = if ($BuildDirectory) { [IO.Path]::GetFullPath($BuildDirectory) } else { Join-Path $taskRoot 'build' }
$taskManifestPath = Join-Path $taskBuild 'grasshopper-manifest.json'
if (-not (Test-Path -LiteralPath $taskManifestPath -PathType Leaf)) {
    throw '找不到 Grasshopper 构建清单，请先完成 build.ps1。'
}
$taskDefinitions = Join-Path $taskRoot 'definitions'
$taskRequiredDefinitions = @('渠系挖填_离线预览.gh', '渠系挖填_主程序联动.gh', 'samples/rectangular_channel.json')
foreach ($taskRelative in $taskRequiredDefinitions) {
    if (-not (Test-Path -LiteralPath (Join-Path $taskDefinitions $taskRelative) -PathType Leaf)) {
        throw "交付文件缺失，不能更新定义清单：$taskRelative"
    }
}
$taskReadme = Join-Path $taskRoot 'README.zh-CN.md'
if (-not (Test-Path -LiteralPath $taskReadme -PathType Leaf)) { throw '交付文件缺失：README.zh-CN.md' }

# 只收录定义目录的直接 GH 文件和明确的离线样例，不递归收录缓存或会话凭据。
$taskDefinitionHashes = [ordered]@{}
foreach ($taskDefinition in @(Get-ChildItem -LiteralPath $taskDefinitions -Filter '*.gh' -File | Sort-Object Name)) {
    $taskDefinitionHashes['integrations/rhino8/grasshopper/definitions/' + $taskDefinition.Name] =
        (Get-FileHash -LiteralPath $taskDefinition.FullName -Algorithm SHA256).Hash.ToLowerInvariant()
}
$taskSampleRelative = 'samples/rectangular_channel.json'
$taskDefinitionHashes['integrations/rhino8/grasshopper/definitions/' + $taskSampleRelative] =
    (Get-FileHash -LiteralPath (Join-Path $taskDefinitions $taskSampleRelative) -Algorithm SHA256).Hash.ToLowerInvariant()
$taskDocumentationHashes = [ordered]@{
    'integrations/rhino8/grasshopper/README.zh-CN.md' = (Get-FileHash -LiteralPath $taskReadme -Algorithm SHA256).Hash.ToLowerInvariant()
}

# 此步骤只更新交付文档摘要，不编译、不改动原有源码或程序集摘要和构建时间。
$taskManifest = Get-Content -LiteralPath $taskManifestPath -Raw -Encoding UTF8 | ConvertFrom-Json
$taskManifest | Add-Member -NotePropertyName 'definition_files' -NotePropertyValue $taskDefinitionHashes -Force
$taskManifest | Add-Member -NotePropertyName 'documentation_files' -NotePropertyValue $taskDocumentationHashes -Force
$taskManifest | Add-Member -NotePropertyName 'definitions_updated_at_utc' -NotePropertyValue ([DateTime]::UtcNow.ToString('o')) -Force
$taskManifest | ConvertTo-Json -Depth 10 | Set-Content -LiteralPath $taskManifestPath -Encoding utf8
Write-Host "定义、离线样例及使用说明摘要已更新：$taskManifestPath"
