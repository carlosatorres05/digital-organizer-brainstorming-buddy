# Dictado de Dobby en la esquina (DOBBY 0.1.54).
# Usa el reconocimiento de voz de Windows (el mismo servicio que Windows + H) sin abrir su panel.
# Lo abre workbench/corner.py, sin ventana. Lee ordenes por la entrada, una por linea:
#   listen  escucha hasta que {{owner}} se calla un rato o llega "stop"
#   stop    deja de escuchar
#   quit    termina
# Escribe una linea JSON por cada cosa: ready, listening, text, done o error.
# No guarda el audio ni el texto, y no habla con ninguna IA. Solo usa ASCII: Windows PowerShell 5.1 lo lee bien.
$ErrorActionPreference = 'Stop'
$utf8 = New-Object System.Text.UTF8Encoding($false)
$out = New-Object System.IO.StreamWriter([Console]::OpenStandardOutput(), $utf8)
$out.AutoFlush = $true
$in = New-Object System.IO.StreamReader([Console]::OpenStandardInput(), $utf8)

function Say($fields) { $out.WriteLine(($fields | ConvertTo-Json -Compress)) }

function Get-Code($exception) {
    # The innermost error says why: privacy setting, microphone, language, or something else.
    $inner = $exception
    while ($inner.InnerException) { $inner = $inner.InnerException }
    $hresult = '0x{0:X8}' -f $inner.HResult
    switch ($hresult) {
        '0x80045509' { return 'privacy' }   # "Reconocimiento de voz en linea" is off
        '0x80070005' { return 'microphone' } # desktop apps may not use the microphone
        '0x800455A0' { return 'language' }  # speech language not installed
        default { return 'other' }
    }
}

try {
    Add-Type -AssemblyName System.Runtime.WindowsRuntime
    $null = [Windows.Media.SpeechRecognition.SpeechRecognizer, Windows.Media.SpeechRecognition, ContentType = WindowsRuntime]
    $null = [Windows.Globalization.Language, Windows.Globalization, ContentType = WindowsRuntime]
    $methods = [System.WindowsRuntimeSystemExtensions].GetMethods()
    $asTask = $methods | Where-Object { $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 2 -and
        $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' -and $_.GetParameters()[1].ParameterType.Name -eq 'CancellationToken' } | Select-Object -First 1
    $none = [System.Threading.CancellationToken]::None

    $languages = @([Windows.Media.SpeechRecognition.SpeechRecognizer]::SupportedTopicLanguages)
    $language = $languages | Where-Object { $_.LanguageTag -eq 'es-MX' } | Select-Object -First 1
    if (-not $language) { $language = $languages | Where-Object { $_.LanguageTag -like 'es*' } | Select-Object -First 1 }
    if (-not $language) { $language = [Windows.Media.SpeechRecognition.SpeechRecognizer]::SystemSpeechLanguage }

    $recognizer = [Windows.Media.SpeechRecognition.SpeechRecognizer]::new($language)
    $topic = [Windows.Media.SpeechRecognition.SpeechRecognitionTopicConstraint]::new([Windows.Media.SpeechRecognition.SpeechRecognitionScenario]::Dictation, 'dictado')
    $recognizer.Constraints.Add($topic)
    $recognizer.Timeouts.InitialSilenceTimeout = [TimeSpan]::FromSeconds(6)
    $recognizer.Timeouts.EndSilenceTimeout = [TimeSpan]::FromSeconds(1.2)
    $compiling = $asTask.MakeGenericMethod([Windows.Media.SpeechRecognition.SpeechRecognitionCompilationResult]).Invoke($null, @($recognizer.CompileConstraintsAsync(), $none))
    $compiling.Wait()
    if ($compiling.Result.Status -ne [Windows.Media.SpeechRecognition.SpeechRecognitionResultStatus]::Success) {
        Say @{ error = 'start'; code = 'language'; reason = [string]$compiling.Result.Status }
        exit 2
    }
    Say @{ ready = $true; language = [string]$language.LanguageTag }
} catch {
    Say @{ error = 'start'; code = (Get-Code $_.Exception) }
    exit 2
}

$recognize = $asTask.MakeGenericMethod([Windows.Media.SpeechRecognition.SpeechRecognitionResult])
$command = $in.ReadLineAsync()
while ($true) {
    $line = $command.Result
    if ($null -eq $line -or $line.Trim() -eq 'quit') { break }
    $command = $in.ReadLineAsync()
    if ($line.Trim() -ne 'listen') { continue }
    Say @{ listening = $true }
    $reason = 'silence'
    while ($true) {
        $cancel = New-Object System.Threading.CancellationTokenSource
        try {
            $hearing = $recognize.Invoke($null, @($recognizer.RecognizeAsync(), $cancel.Token))
            $first = [System.Threading.Tasks.Task]::WaitAny([System.Threading.Tasks.Task[]]@($hearing, $command))
            if ($first -eq 1) {
                # An order arrived while listening (stop or quit): stop at once.
                $cancel.Cancel()
                try { $hearing.Wait(3000) | Out-Null } catch { }
                $reason = 'stopped'
                break
            }
            $result = $hearing.Result
        } catch {
            Say @{ error = 'listen'; code = (Get-Code $_.Exception) }
            $reason = 'error'
            break
        }
        $text = [string]$result.Text
        $status = [string]$result.Status
        if ($status -ne 'Success' -or -not $text.Trim()) {
            # Silence (TimeoutExceeded) just ends; these say what {{owner}} can fix.
            $problem = @{ MicrophoneUnavailable = 'microphone'; NetworkFailure = 'network'; TopicLanguageNotSupported = 'language' }[$status]
            if ($problem) {
                Say @{ error = 'listen'; code = $problem }
                $reason = 'error'
            }
            break
        }
        Say @{ text = $text.Trim() }
    }
    Say @{ done = $true; reason = $reason }
    if ($command.IsCompleted -and ($null -eq $command.Result -or $command.Result.Trim() -eq 'quit')) { break }
    if ($command.IsCompleted -and $command.Result.Trim() -eq 'stop') { $command = $in.ReadLineAsync() }
}
