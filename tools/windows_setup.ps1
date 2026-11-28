$ErrorActionPreference = 'Stop'
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12

function Step($t) { Write-Host ''; Write-Host "==== $t" -ForegroundColor Cyan }
function RunPy { & py.exe -3 @args }

$isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
if ($isAdmin) {
    Write-Host 'Εγκατάσταση με δικαιώματα διαχειριστή.' -ForegroundColor Green
} else {
    Write-Host 'Εγκατάσταση χωρίς δικαιώματα διαχειριστή.' -ForegroundColor Yellow
    Write-Host 'Δουλεύουν οι αυτόματες αλλαγές καναλιού και οι επιλογές από το κινητό.' -ForegroundColor Yellow
    Write-Host 'Το Asus θα ανοίγει το τηλεκοντρόλ από το GitHub, στον Firefox.' -ForegroundColor Yellow
}

$base = Join-Path $env:SystemDrive 'Tilekontrol'
try {
    New-Item -ItemType Directory -Force -Path $base | Out-Null
    $probe = Join-Path $base 'probe.tmp'
    Set-Content -Path $probe -Value 'ok'
    Remove-Item $probe -Force
} catch {
    $base = Join-Path $env:LOCALAPPDATA 'Tilekontrol'
    New-Item -ItemType Directory -Force -Path $base | Out-Null
}
$dir = Join-Path $base 'agones-tablet-main\remote'

Step '1/6  Python'
if (-not (Get-Command py -ErrorAction SilentlyContinue)) {
    $scope = if ($isAdmin) { 'machine' } else { 'user' }
    $done = $false
    if (Get-Command winget -ErrorAction SilentlyContinue) {
        try { winget install -e --id Python.Python.3.12 --scope $scope --silent --accept-package-agreements --accept-source-agreements } catch { }
        $env:Path = [Environment]::GetEnvironmentVariable('Path', 'Machine') + ';' + [Environment]::GetEnvironmentVariable('Path', 'User')
        $done = [bool](Get-Command py -ErrorAction SilentlyContinue)
    }
    if (-not $done) {
        $allUsers = if ($isAdmin) { '1' } else { '0' }
        $exe = Join-Path $env:TEMP 'python-3.12.8-amd64.exe'
        Invoke-WebRequest -Uri 'https://www.python.org/ftp/python/3.12.8/python-3.12.8-amd64.exe' -OutFile $exe -UseBasicParsing
        Start-Process -FilePath $exe -ArgumentList '/quiet', "InstallAllUsers=$allUsers", 'PrependPath=1', 'Include_launcher=1' -Wait
        $env:Path = [Environment]::GetEnvironmentVariable('Path', 'Machine') + ';' + [Environment]::GetEnvironmentVariable('Path', 'User')
    }
}
RunPy --version

Step '2/6  Κατέβασμα προγράμματος'
Stop-ScheduledTask -TaskName 'Tilekontrol' -ErrorAction SilentlyContinue
Stop-ScheduledTask -TaskName 'Tilekontrol-user' -ErrorAction SilentlyContinue
Get-CimInstance Win32_Process -Filter "Name='pythonw.exe'" -ErrorAction SilentlyContinue | Where-Object { $_.CommandLine -like '*remote.py*' } | ForEach-Object { Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue }
$codes = Join-Path $dir 'codes.json'
$keep = $null
if (Test-Path $codes) { $keep = Get-Content $codes -Raw -Encoding UTF8 }
$zip = Join-Path $base 'agones-tablet.zip'
Invoke-WebRequest -Uri 'https://github.com/nlavidas/agones-tablet/archive/refs/heads/main.zip' -OutFile $zip -UseBasicParsing
Expand-Archive -Path $zip -DestinationPath $base -Force
if ($keep) { Set-Content -Path $codes -Value $keep -Encoding UTF8 -NoNewline }
Set-Location $dir
RunPy -m pip install --quiet --disable-pip-version-check --upgrade broadlink qrcode pypng
$secretFile = Join-Path $base 'secret.txt'
if (-not (Test-Path $secretFile)) {
    $abc = 'abcdefghijkmnpqrstuvwxyz23456789'
    $bytes = New-Object byte[] 24
    [System.Security.Cryptography.RandomNumberGenerator]::Create().GetBytes($bytes)
    $secret = 'agones-' + (-join ($bytes | ForEach-Object { $abc[$_ % $abc.Length] }))
    Set-Content -Path $secretFile -Value $secret -Encoding ASCII -NoNewline
}
$secret = (Get-Content $secretFile -Raw).Trim()
$controlUrl = "https://nlavidas.github.io/agones-tablet/control.html#$secret"
$pyexe = (RunPy -c "import sys;print(sys.executable)").Trim()
$pyw = Join-Path (Split-Path $pyexe) 'pythonw.exe'

# Τοπικές ρυθμίσεις του υπολογιστή: μένουν εδώ και δεν ανεβαίνουν ποτέ στο GitHub.
# Χωρίς διαχειριστή το πρόγραμμα ακούει μόνο τον ίδιο τον υπολογιστή,
# ώστε να μη βγει ποτέ παράθυρο του Τείχους προστασίας στην οθόνη των βιντεοκλήσεων.
$localFile = Join-Path $base 'local.json'
$local = [ordered]@{}
if (Test-Path $localFile) {
    try { (Get-Content $localFile -Raw -Encoding UTF8 | ConvertFrom-Json).PSObject.Properties | ForEach-Object { $local[$_.Name] = $_.Value } } catch { }
}
$local['listen_host'] = if ($isAdmin) { '0.0.0.0' } else { '127.0.0.1' }
[IO.File]::WriteAllText($localFile, ($local | ConvertTo-Json), (New-Object System.Text.UTF8Encoding($false)))

if ($isAdmin) {
    Get-NetFirewallRule -DisplayName 'Tilekontrol*' -ErrorAction SilentlyContinue | Remove-NetFirewallRule
    New-NetFirewallRule -DisplayName 'Tilekontrol tablet 8080' -Direction Inbound -Protocol TCP -LocalPort 8080 -Action Allow -Profile Any | Out-Null
    New-NetFirewallRule -DisplayName 'Tilekontrol program' -Direction Inbound -Program $pyw -Action Allow -Profile Any | Out-Null
    New-NetFirewallRule -DisplayName 'Tilekontrol setup' -Direction Inbound -Program $pyexe -Action Allow -Profile Any | Out-Null
}

Step '3/6  Μάθηση πλήκτρων τηλεκοντρόλ'
$keysOk = $false
RunPy remote.py found
if ($LASTEXITCODE -eq 0) {
    for ($i = 0; $i -lt 3; $i++) {
        RunPy remote.py check | Out-Null
        if ($LASTEXITCODE -eq 0) { break }
        RunPy remote.py learn
    }
    RunPy remote.py check
    $keysOk = ($LASTEXITCODE -eq 0)
    if (-not $keysOk) { Write-Host 'Δεν μάθαμε όλα τα πλήκτρα. Η εγκατάσταση συνεχίζει. Ξανά διπλό κλικ στο Tilekontrol-Setup ζητά μόνο όσα λείπουν.' -ForegroundColor Yellow }
} else {
    Write-Host 'Δεν βρέθηκε το BroadLink. Η εγκατάσταση συνεχίζει χωρίς αυτό.' -ForegroundColor Yellow
    Write-Host 'Μόλις φτιαχτεί το BroadLink, ξανά διπλό κλικ στο Tilekontrol-Setup: ζητά μόνο τα πλήκτρα.' -ForegroundColor Yellow
}

Step '4/6  Δοκιμή'
if ($keysOk) {
    while ($true) {
        RunPy remote.py test 301
        do { $a = (Read-Host 'Ο αποκωδικοποιητής πήγε στο 301; Γράψε Ν για ναι ή Ο για όχι, και πάτα Enter').Trim() } until ($a -match '^[NnΝνOoΟο]')
        if ($a -match '^[NnΝν]') { break }
        Write-Host 'Ξαναμαθαίνουμε όλα τα πλήκτρα από την αρχή.' -ForegroundColor Yellow
        RunPy remote.py learn all
    }
} else {
    Write-Host 'Η δοκιμή γίνεται μόλις μάθουμε τα πλήκτρα.' -ForegroundColor Yellow
}

Step '5/6  Κρυφή αυτόματη εκκίνηση'
foreach ($p in @(
        @('/change', 'standby-timeout-ac', '0'),
        @('/change', 'hibernate-timeout-ac', '0'),
        @('/setacvalueindex', 'SCHEME_CURRENT', '19cbb8fa-5279-450e-9fac-8a3d5fedd0c1', '12bbebe6-58d6-4636-95bb-3217ef867c1a', '0'),
        @('/setactive', 'SCHEME_CURRENT'))) {
    try { $null = & powercfg.exe @p 2>&1 } catch { }
}
$act = New-ScheduledTaskAction -Execute $pyw -Argument 'remote.py serve' -WorkingDirectory $dir
$set = New-ScheduledTaskSettingsSet -AllowStartIfOnBatteries -DontStopIfGoingOnBatteries -Hidden -StartWhenAvailable -RestartCount 999 -RestartInterval (New-TimeSpan -Minutes 1) -ExecutionTimeLimit (New-TimeSpan -Seconds 0)
if ($isAdmin) {
    Unregister-ScheduledTask -TaskName 'Tilekontrol-user' -Confirm:$false -ErrorAction SilentlyContinue
    Get-ChildItem -Path (Join-Path $env:SystemDrive 'Users\*\AppData\Roaming\Microsoft\Windows\Start Menu\Programs\Startup\Tilekontrol.lnk') -ErrorAction SilentlyContinue | Remove-Item -Force -ErrorAction SilentlyContinue
    $trg = New-ScheduledTaskTrigger -AtStartup
    $pri = New-ScheduledTaskPrincipal -UserId 'SYSTEM' -LogonType ServiceAccount -RunLevel Highest
    Register-ScheduledTask -TaskName 'Tilekontrol' -Action $act -Trigger $trg -Principal $pri -Settings $set -Force | Out-Null
    Start-ScheduledTask -TaskName 'Tilekontrol'
} else {
    $me = "$env:USERDOMAIN\$env:USERNAME"
    $started = $false
    try {
        $trg = New-ScheduledTaskTrigger -AtLogOn -User $me
        $pri = New-ScheduledTaskPrincipal -UserId $me -LogonType Interactive -RunLevel Limited
        Register-ScheduledTask -TaskName 'Tilekontrol-user' -Action $act -Trigger $trg -Principal $pri -Settings $set -Force | Out-Null
        Start-ScheduledTask -TaskName 'Tilekontrol-user'
        $started = $true
    } catch {
        $lnk = Join-Path ([Environment]::GetFolderPath('Startup')) 'Tilekontrol.lnk'
        $sc = (New-Object -ComObject WScript.Shell).CreateShortcut($lnk)
        $sc.TargetPath = $pyw
        $sc.Arguments = 'remote.py serve'
        $sc.WorkingDirectory = $dir
        $sc.WindowStyle = 7
        $sc.Save()
    }
    if (-not $started) {
        Start-Process -FilePath $pyw -ArgumentList 'remote.py', 'serve' -WorkingDirectory $dir -WindowStyle Hidden
    }
}

Step '6/6  Έλεγχος'
$ok = $false
for ($i = 0; $i -lt 6 -and -not $ok; $i++) {
    Start-Sleep -Seconds 5
    try { $ok = (Invoke-WebRequest -Uri 'http://127.0.0.1:8080/api/state' -UseBasicParsing -TimeoutSec 10).StatusCode -eq 200 } catch { $ok = $false }
}
if ($ok -and $isAdmin) { Write-Host 'Το τηλεκοντρόλ τρέχει κρυφά και ξεκινά μόνο του σε κάθε άνοιγμα του υπολογιστή.' -ForegroundColor Green }
elseif ($ok) { Write-Host 'Το τηλεκοντρόλ τρέχει κρυφά και ξεκινά μόνο του μόλις συνδεθεί αυτός ο χρήστης στα Windows.' -ForegroundColor Green }
else { Write-Host "Το τηλεκοντρόλ δεν απαντά. Δες το αρχείο remote.log στον φάκελο $dir" -ForegroundColor Red }
$ip = (RunPy -c "import socket;s=socket.socket(socket.AF_INET,socket.SOCK_DGRAM);s.connect(('8.8.8.8',80));print(s.getsockname()[0])").Trim()
$asus = if ($isAdmin) { "http://$($ip):8080/" } else { "στον Firefox: nlavidas.github.io/agones-tablet/asus.html  κωδικός: $secret" }
Write-Host ''
Write-Host "  Τηλεκοντρόλ (Asus):       $asus" -ForegroundColor Green
Write-Host "  Πίνακας αγώνων (Acer):    nlavidas.github.io/agones-tablet" -ForegroundColor Green
if ($isAdmin) { Write-Host "  ή, αν δεν ανοίγει:        http://$($ip):8080/agones" -ForegroundColor Green }
Write-Host ''
Write-Host '  Επιλογές ΝΑΙ/ΟΧΙ από το κινητό σου: σκάναρε αυτόν τον κωδικό με την κάμερα του κινητού' -ForegroundColor Green
RunPy -c "import qrcode,sys;q=qrcode.QRCode(border=2);q.add_data(sys.argv[1]);q.print_ascii(invert=True)" $controlUrl
Write-Host "  ή άνοιξε στο κινητό: $controlUrl" -ForegroundColor Green
$qrPng = Join-Path $base 'KINHTO-QR.png'
try {
    RunPy -c "import qrcode,sys;from qrcode.image.pure import PyPNGImage;qrcode.make(sys.argv[1],image_factory=PyPNGImage,box_size=12,border=4).save(sys.argv[2])" $controlUrl $qrPng
    if (Test-Path $qrPng) { Start-Process $qrPng }
} catch { }
$lines = @("Επιλογές ΝΑΙ/ΟΧΙ από το κινητό: $controlUrl", "Τηλεκοντρόλ (Asus): $asus", 'Πίνακας αγώνων (Acer): nlavidas.github.io/agones-tablet')
if ($isAdmin) { $lines += "Πίνακας αγώνων, αν δεν ανοίγει: http://$($ip):8080/agones" }
if (-not $keysOk) { $lines += 'BroadLink: δεν έχουν μάθει ακόμη τα πλήκτρα. Ξανά διπλό κλικ στο Tilekontrol-Setup μόλις φτιαχτεί.' }
Set-Content -Path (Join-Path $base 'DIEYTHYNSEIS.txt') -Encoding UTF8 -Value $lines
Write-Host ''
if ($keysOk) { Write-Host '  ΕΤΟΙΜΟ.' -ForegroundColor Green }
else { Write-Host '  ΕΤΟΙΜΟ, εκτός από το BroadLink: μόλις φτιαχτεί, ξανά διπλό κλικ στο Tilekontrol-Setup.' -ForegroundColor Yellow }
