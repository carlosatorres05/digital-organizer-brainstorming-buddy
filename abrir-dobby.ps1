# Lanzador local; dot-source solo carga funciones para pruebas aisladas.
param([switch]$Abrir,[switch]$Acceso,[switch]$Reiniciar,[switch]$Detener,[switch]$Cerrar,[switch]$Navegador,[switch]$SinVentana,[int]$Puerto=8765,[string]$App='')
$ErrorActionPreference='Stop'
$script:DobbyRoot=[IO.Path]::GetFullPath($PSScriptRoot)
$script:DobbyUrl="http://127.0.0.1:$Puerto"
function Get-DobbyRootId {
    $hash=[Security.Cryptography.SHA256]::Create()
    try { ([BitConverter]::ToString($hash.ComputeHash([Text.Encoding]::UTF8.GetBytes($script:DobbyRoot.Replace('\','/').ToLowerInvariant().TrimEnd('/'))))).Replace('-','').ToLowerInvariant() } finally { $hash.Dispose() }
}
function Quote-DobbyArgument([string]$Value) { if($Value.Contains('"')){throw 'Ruta con comillas no validas.'}; '"'+$Value+'"' }
function Test-DobbyPort {
    $client=New-Object Net.Sockets.TcpClient
    try { $client.Connect('127.0.0.1',$Puerto); return $true } catch { return $false } finally { $client.Dispose() }
}
function Get-DobbyState {
    if(-not(Test-DobbyPort)){return @{Kind='Absent'}}
    try {
        $v=Invoke-RestMethod "$script:DobbyUrl/api/version" -TimeoutSec 2 -MaximumRedirection 0
        if($v.scope -ne 'local' -or $v.running.backend_build -notmatch '^[a-f0-9]{64}$' -or $v.installed.backend_build -notmatch '^[a-f0-9]{64}$'){return @{Kind='Foreign'}}
    } catch {return @{Kind='Waiting'}}
    try {$d=Invoke-RestMethod "$script:DobbyUrl/api/desktop/status" -TimeoutSec 2 -MaximumRedirection 0} catch {
        if($_.Exception.Response -and [int]$_.Exception.Response.StatusCode -eq 404){return @{Kind='Legacy';Version=$v}}
        return @{Kind='Waiting'}
    }
    if($d.application -ne 'DOBBY' -or $d.protocol -ne 1 -or $d.root_id -ne (Get-DobbyRootId)){return @{Kind='Foreign'}}
    @{Kind='Dobby';Version=$v;Desktop=$d}
}
function Get-DobbyBrowser {
    $candidates=@()
    foreach($name in @('chrome.exe','msedge.exe')){
        foreach($hive in @('HKCU:','HKLM:')){
            $entry=Get-ItemProperty -LiteralPath "$hive\Software\Microsoft\Windows\CurrentVersion\App Paths\$name" -ErrorAction SilentlyContinue
            if($entry){$candidates+=$entry.'(default)'}
        }
        $command=Get-Command $name -CommandType Application -ErrorAction SilentlyContinue
        if($command){$candidates+=$command.Source}
    }
    foreach($base in @($env:ProgramFiles,[Environment]::GetEnvironmentVariable('ProgramFiles(x86)'),$env:LOCALAPPDATA)){
        if($base){$candidates+=Join-Path $base 'Google\Chrome\Application\chrome.exe';$candidates+=Join-Path $base 'Microsoft\Edge\Application\msedge.exe'}
    }
    foreach($candidate in $candidates){if($candidate -and (Test-Path -LiteralPath $candidate -PathType Leaf)){return $candidate}}
    throw 'No encontre Chrome o Edge instalado para abrir la ventana de DOBBY.'
}
function Find-DobbyInstalledApp {
    # If {{owner}} installed DOBBY as an app, Chrome or Edge left a DOBBY shortcut in the Start menu with the browser, profile and app id.
    # That window has no title bar: the window buttons sit inside DOBBY.
    $folders=@([Environment]::GetFolderPath('Programs'),[Environment]::GetFolderPath('CommonPrograms')) | Where-Object {$_ -and (Test-Path -LiteralPath $_)}
    $shell=$null
    foreach($folder in $folders){
        foreach($file in Get-ChildItem -LiteralPath $folder -Filter 'DOBBY.lnk' -Recurse -File -ErrorAction SilentlyContinue){
            if(-not $shell){$shell=New-Object -ComObject WScript.Shell}
            $link=$shell.CreateShortcut($file.FullName)
            if($link.Arguments -match '--app-id=[a-p]{32}' -and $link.TargetPath -and (Test-Path -LiteralPath $link.TargetPath -PathType Leaf)){
                return @{TargetPath=$link.TargetPath;Arguments=$link.Arguments}
            }
        }
    }
    $null
}
function Get-DobbyHeaders {
    $page=Invoke-WebRequest "$script:DobbyUrl/" -UseBasicParsing -TimeoutSec 5 -MaximumRedirection 0
    $match=[regex]::Match($page.Content,'<meta name="workbench-token" content="([A-Za-z0-9_-]+)">')
    if(-not $match.Success){throw 'No pude comprobar el permiso local de DOBBY.'}
    @{'X-Workbench-Token'=$match.Groups[1].Value;Origin=$script:DobbyUrl}
}
function Write-DobbyLaunchNote([string]$Text){
    # One line per opening in logs\abrir-dobby.log: what the icon chose, to tell why if it opens the wrong window.
    try {Add-Content -LiteralPath (Join-Path $script:DobbyRoot 'logs\abrir-dobby.log') -Value ((Get-Date -Format 'yyyy-MM-dd HH:mm:ss')+' '+$Text) -Encoding UTF8} catch {}
}
function Open-DobbyOwnWindow {
    # Ask the running DOBBY: it knows if its own Python has pywebview, and opens the window the same way as Ajustes.
    try {
        $status=Invoke-RestMethod "$script:DobbyUrl/api/desktop/window" -TimeoutSec 5 -MaximumRedirection 0
        if(-not $status.installed){Write-DobbyLaunchNote 'ventana propia: no instalada';return $false}
        Invoke-RestMethod "$script:DobbyUrl/api/desktop/open-window" -Method Post -ContentType 'application/json' -Body '{}' -Headers (Get-DobbyHeaders) -TimeoutSec 20 -MaximumRedirection 0 | Out-Null
        Write-DobbyLaunchNote 'abrio la ventana propia'
        return $true
    } catch {Write-DobbyLaunchNote ('ventana propia: '+$_.Exception.Message);return $false}
}
function Get-DobbyNativeWindow {
    # DOBBY's own window (workbench/window.py): pythonw beside python and pywebview installed (instalar-ventana.cmd).
    $python=Get-Command python.exe -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    if(-not $python){return $null}
    $pythonw=Join-Path (Split-Path $python.Source) 'pythonw.exe'
    if(-not (Test-Path -LiteralPath $pythonw -PathType Leaf)){return $null}
    # Run apart and read only its exit code: in 0.1.43 Windows PowerShell turned Python's error text into a failure that stopped the icon.
    # 0.1.54: -NoNewWindow shares this launcher's hidden console. With -WindowStyle Hidden Windows gave it a console of its own,
    # and with Windows Terminal as the default terminal that console can show up for a moment.
    try {
        $check=Start-Process -FilePath $python.Source -ArgumentList @('-c','import webview') -NoNewWindow -Wait -PassThru -ErrorAction Stop
        if($check.ExitCode -ne 0){return $null}
    } catch {return $null}
    $pythonw
}
function Open-DobbyWindow([string]$Browser,$Installed=(Find-DobbyInstalledApp),$Native=(Get-DobbyNativeWindow)){
    # First its own window, without any browser; then the app installed in Chrome or Edge; then a Chrome or Edge app window.
    if(Open-DobbyOwnWindow){return}
    if($Native){Write-DobbyLaunchNote 'abrio la ventana propia (directo)';Start-Process -FilePath $Native -ArgumentList @('-m','workbench.window','--port',[string]$Puerto) -WorkingDirectory $script:DobbyRoot -WindowStyle Normal | Out-Null;return}
    if($Installed){Write-DobbyLaunchNote 'abrio la app de Chrome o Edge';Start-Process -FilePath $Installed.TargetPath -ArgumentList $Installed.Arguments -WindowStyle Normal | Out-Null;return}
    Write-DobbyLaunchNote 'abrio una ventana de Chrome o Edge'
    Start-Process -FilePath $Browser -ArgumentList @("--app=$script:DobbyUrl/",'--new-window') -WindowStyle Normal | Out-Null
}
function Open-DobbyApp([string]$Browser,[string]$Name){
    # 0.1.72: one app of DOBBY alone (the «DOBBY Empleo» icons): the same page with ?app=, in a Chrome or Edge app window.
    if($Name -notmatch '^(empleo|racha|tareas|chats|memoria)$'){throw "No conozco la app '$Name' de DOBBY."}
    Write-DobbyLaunchNote "abrio la app $Name sola"
    Start-Process -FilePath $Browser -ArgumentList @("--app=$script:DobbyUrl/?app=$Name",'--new-window') -WindowStyle Normal | Out-Null
}
function Save-DobbyShortcut($shell) {
    if(-not $shell){$shell=New-Object -ComObject WScript.Shell}
    $shortcut=$shell.CreateShortcut((Join-Path ([Environment]::GetFolderPath('Desktop')) 'DOBBY.lnk'))
    $shortcut.TargetPath=Join-Path $PSHOME 'powershell.exe'
    $shortcut.Arguments='-NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File '+(Quote-DobbyArgument (Join-Path $script:DobbyRoot 'abrir-dobby.ps1'))+' -Abrir -Acceso'
    $shortcut.WorkingDirectory=$script:DobbyRoot
    # 0.1.55: the icon is Dobby's logo. A new file name, so Windows does not keep showing the old icon from its cache.
    $shortcut.IconLocation=(Join-Path $script:DobbyRoot 'static\dobby-app.ico')+',0'
    $shortcut.WindowStyle=7
    $shortcut.Description='DOBBY - ventana de aplicacion local'
    $shortcut.Save()
}
function Start-DobbyServer {
    $python=Get-Command python.exe -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    if(-not $python){throw 'No encontre Python. Abre start.cmd para revisar la instalacion.'}
    $logs=Join-Path $script:DobbyRoot 'logs'
    New-Item -ItemType Directory -Path $logs -Force | Out-Null
    $options=@{FilePath=$python.Source;ArgumentList=@('-u',(Quote-DobbyArgument (Join-Path $script:DobbyRoot 'app.py')),'--port',[string]$Puerto);WorkingDirectory=$script:DobbyRoot;WindowStyle='Hidden';PassThru=$true;RedirectStandardOutput=(Join-Path $logs 'dobby-output.log');RedirectStandardError=(Join-Path $logs 'dobby-error.log')}
    Start-Process @options
}
function Wait-DobbyServer($Process,[int]$TimeoutSeconds=60) {
    $watch=[Diagnostics.Stopwatch]::StartNew()
    while($watch.Elapsed.TotalSeconds -lt $TimeoutSeconds){
        if($Process.HasExited){throw 'DOBBY no pudo arrancar. Revisa logs/dobby-error.log.'}
        $state=Get-DobbyState
        if($state.Kind -eq 'Dobby' -and -not $state.Desktop.stopping){return $state}
        if($state.Kind -eq 'Foreign' -or $state.Kind -eq 'Legacy'){throw 'El puerto lo ocupa otro programa. No se cerro ningun proceso.'}
        Start-Sleep -Milliseconds 250
    }
    throw 'DOBBY no respondio en 60 segundos. Revisa logs/dobby-error.log; no se forzo su salida.'
}
function Confirm-DobbyQuestions([int]$Count) {
    # An AI in {{free_mode}} is waiting for {{owner}}: he decides whether closing answers it No.
    $who=if($Count -eq 1){'Una IA esta esperando tu respuesta'}else{"$Count IA estan esperando tu respuesta"}
    try {Add-Type -AssemblyName PresentationFramework} catch {return $false}
    $choice=[Windows.MessageBox]::Show($who+' en DOBBY. Si lo cierras ahora, se le contesta No y se detiene; lo que ya hizo se queda.'+[Environment]::NewLine+[Environment]::NewLine+'Cerrar DOBBY de todos modos?','DOBBY','YesNo','Question')
    return [string]$choice -eq 'Yes'
}
function Stop-DobbyServer($State) {
    # $true when DOBBY closed (or was not open); $false when {{owner}} chose to keep it open.
    if($State.Kind -eq 'Absent'){return $true}
    if($State.Kind -eq 'Legacy'){throw 'El DOBBY anterior aun usa una ventana negra. Termina tus tareas, pulsa Ctrl+C en esa ventana una vez y vuelve a abrir el icono DOBBY. Despues arrancara oculto.'}
    if($State.Kind -ne 'Dobby'){throw 'Hay otro programa en el puerto. No se cerro ningun proceso.'}
    $body='{}'
    if($State.Desktop.busy){
        if(-not $State.Desktop.asking){throw 'DOBBY esta terminando una tarea. Espera antes de cerrarlo o reiniciarlo.'}
        if(-not (Confirm-DobbyQuestions ([int]$State.Desktop.asking))){return $false}
        $body='{"answer_waiting":true}'
    }
    $headers=Get-DobbyHeaders
    try {Invoke-RestMethod "$script:DobbyUrl/api/desktop/stop" -Method Post -ContentType 'application/json' -Body $body -Headers $headers -TimeoutSec 5 -MaximumRedirection 0 | Out-Null}
    catch {
        # DOBBY says why it cannot close (409); show that instead of the bare HTTP error.
        $reason=$null
        try {$reason=($_.ErrorDetails.Message | ConvertFrom-Json).error} catch {}
        if($reason){throw $reason}
        throw
    }
    $watch=[Diagnostics.Stopwatch]::StartNew()
    while((Test-DobbyPort) -and $watch.Elapsed.TotalSeconds -lt 60){Start-Sleep -Milliseconds 250}
    if(Test-DobbyPort){throw 'DOBBY sigue terminando su cierre. Espera; no se forzo su salida.'}
    return $true
}
function Invoke-DobbyLaunch {
    $mutex=New-Object Threading.Mutex($false,('Local\DOBBY-'+(Get-DobbyRootId)+'-'+$Puerto))
    $held=$false
    try {
        try {$held=$mutex.WaitOne(60000)} catch [Threading.AbandonedMutexException] {$held=$true}
        if(-not $held){throw 'Otra apertura de DOBBY sigue arrancando. Espera un momento.'}
        if($Acceso){Save-DobbyShortcut}
        $state=Get-DobbyState
        if($Detener -or $Cerrar){Stop-DobbyServer $state | Out-Null;return}
        $browser=Get-DobbyBrowser
        if($state.Kind -in @('Foreign','Waiting')){throw 'No pude identificar un DOBBY listo en este puerto. Espera un momento o revisa la ventana anterior. No se cerro ningun proceso.'}
        if($Reiniciar){if(-not (Stop-DobbyServer $state)){return};$state=@{Kind='Absent'}}
        elseif($state.Kind -eq 'Dobby' -and -not $state.Version.server_current -and -not $state.Desktop.busy){Stop-DobbyServer $state | Out-Null;$state=@{Kind='Absent'}}
        if($state.Kind -eq 'Dobby' -and $state.Desktop.stopping){throw 'DOBBY esta cerrandose. Espera unos segundos y vuelve a abrirlo.'}
        if($state.Kind -eq 'Absent'){$process=Start-DobbyServer;$state=Wait-DobbyServer $process}
        if($state.Kind -eq 'Legacy'){Show-DobbyMigration}
        if($App){Open-DobbyApp $browser $App}
        elseif(-not $SinVentana){Open-DobbyWindow $browser}
    } finally {if($held){$mutex.ReleaseMutex()};$mutex.Dispose()}
}
function Show-DobbyLaunchError([string]$Message){
    try {Add-Type -AssemblyName PresentationFramework;[Windows.MessageBox]::Show($Message,'DOBBY','OK','Error') | Out-Null}
    catch {[Console]::Error.WriteLine($Message)}
}
function Show-DobbyMigration {
    Add-Type -AssemblyName PresentationFramework
    [Windows.MessageBox]::Show('Esta vez sigue funcionando el servidor anterior. Para completar el cambio: termina tus tareas, pulsa Ctrl+C en su ventana negra y vuelve a abrir DOBBY. Las siguientes aperturas tendran servidor oculto.','DOBBY - primer cambio','OK','Information') | Out-Null
}
if($MyInvocation.InvocationName -ne '.'){try {Invoke-DobbyLaunch} catch {Show-DobbyLaunchError $_.Exception.Message;exit 1}}
