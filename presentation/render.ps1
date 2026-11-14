param([string]$Deck, [string]$OutDir, [int]$Width = 1280)
$ErrorActionPreference = "Stop"
$Deck = (Resolve-Path $Deck).Path
New-Item -ItemType Directory -Force -Path $OutDir | Out-Null
$OutDir = (Resolve-Path $OutDir).Path
Get-ChildItem $OutDir -Filter "slide-*.png" | Remove-Item -Force
$app = New-Object -ComObject PowerPoint.Application
try {
    $pres = $app.Presentations.Open($Deck, -1, 0, 0)     # read-only, no window
    $h = [int]($Width * $pres.PageSetup.SlideHeight / $pres.PageSetup.SlideWidth)
    foreach ($slide in $pres.Slides) {
        $slide.Export((Join-Path $OutDir ("slide-{0:D2}.png" -f $slide.SlideIndex)), "PNG", $Width, $h)
    }
    "rendered $($pres.Slides.Count) slides"
    $pres.Close()
} finally {
    if ($app.Presentations.Count -eq 0) { $app.Quit() }
    [void][Runtime.InteropServices.Marshal]::ReleaseComObject($app)
}
