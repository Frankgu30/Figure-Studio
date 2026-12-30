param(
    [ValidateSet('menu','full','paper','editor','repair','update','check','weights')]
    [string]$Mode = 'menu',
    [ValidateSet('official','china')][string]$Source = 'official',
    [switch]$SkipData, [switch]$SkipWeights,
    [string]$WeightFile
)
$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent
Set-Location -LiteralPath $root
$work = Join-Path $root '.installer'
$localUv = Join-Path $work 'uv.exe'
$env:PYTHONUTF8 = '1'
$env:GRADIO_ANALYTICS_ENABLED = 'False'
$env:UV_HTTP_TIMEOUT = '180'
$env:UV_CACHE_DIR = Join-Path $work 'uv-cache'
$env:UV_PYTHON_INSTALL_DIR = Join-Path $work 'python'
$env:UV_NO_PROGRESS = '1'
$env:UV_NATIVE_TLS = 'true'
$env:UV_NO_CONFIG = '1'
$env:UV_INDEX = $null
$env:UV_INDEX_URL = $null
$env:UV_EXTRA_INDEX_URL = $null
$env:UV_DEFAULT_INDEX = $null

function Get-StudioUv {
    if (Test-Path -LiteralPath $localUv) { return $localUv }
    $existing = Get-Command uv.exe -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($existing) {
        $version = & $existing.Source --version
        if ($version -match '^uv (\d+\.\d+\.\d+)' -and [version]$Matches[1] -ge [version]'0.9.21') { return $existing.Source }
    }
    Write-Host '下载 uv 0.9.21 到项目目录…'
    $url = 'https://files.pythonhosted.org/packages/29/6b/da441bf335f5e1c0c100b7dfb9702b6fed367ba703e543037bf1e70bf8c3/uv-0.9.21-py3-none-win_amd64.whl'
    $wheel = Join-Path $work 'uv.whl'
    [Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12
    $ProgressPreference = 'SilentlyContinue'
    for ($i=1; $i -le 3; $i++) {
        try {
            Invoke-WebRequest -UseBasicParsing -Uri $url -OutFile $wheel -TimeoutSec 180
            $sha = [Security.Cryptography.SHA256]::Create()
            $stream = [IO.File]::OpenRead($wheel)
            try {
                $digest = [BitConverter]::ToString($sha.ComputeHash($stream)).Replace('-', '')
            } finally {
                $stream.Dispose()
                $sha.Dispose()
            }
            if ($digest -ne '64a7bb0e4e6a4c2d98c2d55f42aead7c2df0ceb17d5911d1a42b76228cab4525') { throw 'uv 下载校验失败' }
            break
        } catch { if ($i -eq 3) { throw }; Start-Sleep -Seconds 2 }
    }
    Add-Type -AssemblyName System.IO.Compression.FileSystem
    $zip = [IO.Compression.ZipFile]::OpenRead($wheel)
    try {
        $entry = $zip.Entries | Where-Object Name -eq 'uv.exe' | Select-Object -First 1
        [IO.Compression.ZipFileExtensions]::ExtractToFile($entry, "$localUv.tmp", $true)
        Move-Item -LiteralPath "$localUv.tmp" -Destination $localUv
    } finally { $zip.Dispose() }
    return $localUv
}

if (-not [Environment]::Is64BitOperatingSystem -or $env:PROCESSOR_ARCHITECTURE -ne 'AMD64') { throw '请使用 Windows x64 和 64 位 PowerShell。' }
if ($Mode -eq 'menu') {
    Write-Host @'
  Figure Studio  ·  环境安装助手
  [1] 完整安装（推荐，SVG 需要 NVIDIA 显卡）
  [2] 仅 PaperBanana（含论文导入和参考图库）
  [3] 补装 CraftEditor 和 SAM3
  [4] 检查并修复已安装组件
  [5] 按当前项目锁定版本更新依赖
  [6] 下载或导入 SAM3 权重
  [7] 仅检查环境
  [0] 退出
'@
    $choice = Read-Host '请选择'
    if ($choice -eq '0') { exit 0 }
    if ($choice -notmatch '^[1-7]$') { throw '无效选项' }
    $Mode = @('','full','paper','editor','repair','update','weights','check')[[int]$choice]
    if ($Mode -notin @('check','weights')) {
        if ((Read-Host '下载源 [1] 官方（默认） [2] 清华 PyPI 镜像 + HF-Mirror 数据集') -eq '2') { $Source = 'china' }
    }
}

New-Item -ItemType Directory -Force -Path $work | Out-Null
$log = Join-Path $work ("setup-" + (Get-Date -Format 'yyyyMMdd-HHmmss') + ".log")
$env:STUDIO_LOG = $log
Write-Host "日志 $log"
try {
    $python = Join-Path $root 'PaperBanana\.venv\Scripts\python.exe'
    if ($Mode -eq 'check' -or ($Mode -eq 'weights' -and (Test-Path -LiteralPath $python))) {
        if (!(Test-Path -LiteralPath $python)) {
            Write-Host '未找到基础环境，请运行 install.bat 选择 1 或 2。'
            exit 1
        }
    } else {
        $env:STUDIO_UV = Get-StudioUv
        $ErrorActionPreference = 'Continue'
        $python = & $env:STUDIO_UV python find --system --no-python-downloads 3.12 2>$null
        $ErrorActionPreference = 'Stop'
        if ($LASTEXITCODE -ne 0 -or !$python) {
            Write-Host '正在安装项目专用 Python 3.12…'
            & $env:STUDIO_UV python install 3.12 --no-bin
            if ($LASTEXITCODE -ne 0) { throw 'Python 下载失败，请安装 64 位 Python 3.12 后重试。' }
            $python = & $env:STUDIO_UV python find --system 3.12
        }
    }
    $options = @($Mode, '--source', $Source)
    if ($SkipData) { $options += '--skip-data' }
    if ($SkipWeights) { $options += '--skip-weights' }
    if ($WeightFile) { $options += @('--weight-file', $WeightFile) }
    & $python -B -X utf8 -u -m scripts.install @options
    exit $LASTEXITCODE
} catch {
    $_.Exception.Message | Out-File -FilePath $log -Append -Encoding utf8
    throw
}
