# 编译 EasyDrop.exe（悬浮球 + 右键发送）。只用 Windows 自带的 .NET Framework csc，无需安装 SDK。
$ErrorActionPreference = 'Stop'
$out = Join-Path $PSScriptRoot 'build'
New-Item -ItemType Directory -Force $out | Out-Null
Add-Type -AssemblyName System.Drawing

# 生成多尺寸图标（PNG 内嵌 ICO）
$sizes = 16, 24, 32, 48, 64, 256
$pngs = foreach ($s in $sizes) {
    $bmp = [Drawing.Bitmap]::new($s, $s)
    $g = [Drawing.Graphics]::FromImage($bmp)
    $g.SmoothingMode = 'AntiAlias'; $g.Clear([Drawing.Color]::Transparent)
    $pad = [Math]::Max(1, $s * 0.04); $d = $s - 2 * $pad
    $g.FillEllipse([Drawing.SolidBrush]::new([Drawing.Color]::FromArgb(36, 87, 230)), $pad, $pad, $d, $d)
    $c = $s / 2; $r = $d * 0.28
    $pts = [Drawing.PointF[]]@([Drawing.PointF]::new($c - $r, $c - $r * 0.05), [Drawing.PointF]::new($c + $r, $c - $r * 0.75), [Drawing.PointF]::new($c + $r * 0.25, $c + $r * 0.85), [Drawing.PointF]::new($c - $r * 0.05, $c + $r * 0.15))
    $g.FillPolygon([Drawing.Brushes]::White, $pts)
    $g.DrawLine([Drawing.Pen]::new([Drawing.Color]::FromArgb(36, 87, 230), [Math]::Max(1, $s / 26)), $pts[3], $pts[1])
    $g.Dispose()
    $ms = [IO.MemoryStream]::new(); $bmp.Save($ms, [Drawing.Imaging.ImageFormat]::Png); $bmp.Dispose()
    , $ms.ToArray()
}
$ico = [IO.MemoryStream]::new(); $w = [IO.BinaryWriter]::new($ico)
$w.Write([uint16]0); $w.Write([uint16]1); $w.Write([uint16]$sizes.Count)
$offset = 6 + 16 * $sizes.Count
for ($i = 0; $i -lt $sizes.Count; $i++) {
    $s = $sizes[$i]; $b = if ($s -ge 256) { 0 } else { $s }
    $w.Write([byte]$b); $w.Write([byte]$b); $w.Write([byte]0); $w.Write([byte]0)
    $w.Write([uint16]1); $w.Write([uint16]32); $w.Write([uint32]$pngs[$i].Length); $w.Write([uint32]$offset)
    $offset += $pngs[$i].Length
}
foreach ($p in $pngs) { $w.Write($p) }
$w.Flush(); [IO.File]::WriteAllBytes((Join-Path $out 'EasyDrop.ico'), $ico.ToArray())

$fw = "$env:windir\Microsoft.NET\Framework64\v4.0.30319"
$refs = 'System.dll', 'System.Core.dll', 'System.Drawing.dll', 'System.Windows.Forms.dll', 'System.IO.Compression.dll', 'System.IO.Compression.FileSystem.dll' | ForEach-Object { "/r:$fw\$_" }
& "$fw\csc.exe" /nologo /target:winexe /optimize+ /codepage:65001 /out:"$out\EasyDrop.exe" /win32icon:"$out\EasyDrop.ico" @refs (Join-Path $PSScriptRoot 'EasyDrop.cs')
if ($LASTEXITCODE -ne 0) { throw "编译失败" }
Write-Output "已生成 $out\EasyDrop.exe"
