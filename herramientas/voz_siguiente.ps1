# voz_siguiente.ps1 - "Continuar" del plan por VOZ (16-nov-2026, pedido por Kevin: manos ocupadas con sonda y termopar)
#
# Escucha el microfono del PC. Cuando oye "siguiente diodo" y el plan del ensayo esta en una pausa de diodo
# ("esperando usuario", mensaje "Diodo N de 24 (Dxx)..."), manda Continuar al panel (lo mismo que el boton).
# - NUNCA manda "confirmado": si la salida se apago fuera del plan (APAGAR, proteccion), no vuelve a encender;
#   eso hay que hacerlo en la pagina.
# - No inicia ensayos, no toca la fuente directamente.
# - Dice por el altavoz que diodo toca y cuando ha apagado.
#
# Uso:   powershell -ExecutionPolicy Bypass -File voz_siguiente.ps1            (con el ensayo en marcha o antes)
#        powershell -ExecutionPolicy Bypass -File voz_siguiente.ps1 -Prueba    (solo escucha y dice lo que entiende)
# Parar: Ctrl+C o cerrar la ventana.
param([switch]$Prueba, [double]$Confianza = 0.60, [int]$SegundosPrueba = 0)

$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Speech
$URL = 'http://127.0.0.1:8765'
$AUTOR = @{ 'X-Autor' = 'usuario-voz' }

$voz = New-Object System.Speech.Synthesis.SpeechSynthesizer
try { $voz.SelectVoice('Microsoft Helena Desktop') } catch {}
$voz.Rate = 2
function Decir($t) { Write-Host ("  [voz] " + $t); $voz.Speak($t) }

$cultura = New-Object System.Globalization.CultureInfo('es-ES')
$rec = New-Object System.Speech.Recognition.SpeechRecognitionEngine($cultura)
$frases = New-Object System.Speech.Recognition.Choices
$frases.Add([string[]]@('siguiente diodo'))
$gb = New-Object System.Speech.Recognition.GrammarBuilder
$gb.Culture = $cultura
$gb.Append($frases)
$rec.LoadGrammar((New-Object System.Speech.Recognition.Grammar($gb)))
$rec.SetInputToDefaultAudioDevice()

function Estado {
    try { return (Invoke-WebRequest -Uri "$URL/api/estado" -UseBasicParsing -TimeoutSec 3).Content | ConvertFrom-Json }
    catch { return $null }
}
function PlanDe($e) {
    if ($null -eq $e -or $null -eq $e.ensayo) { return $null }
    if ($e.ensayo.PSObject.Properties.Name -contains 'plan') { return $e.ensayo.plan }
    return $null
}

Write-Host "Escuchando. Di: SIGUIENTE DIODO   (confianza minima $Confianza; Ctrl+C para parar)"
if ($Prueba) { Write-Host "MODO PRUEBA: no se manda nada al panel" }
[console]::Beep(800, 150)

$ultimoDiodo = ''
$salidaAntes = $false
$t0 = Get-Date
while ($true) {
    if ($SegundosPrueba -gt 0 -and ((Get-Date) - $t0).TotalSeconds -ge $SegundosPrueba) { break }

    # --- estado del panel: avisos hablados ---
    $esperando = $false; $diodo = ''
    if (-not $Prueba) {
        $e = Estado
        $p = PlanDe $e
        if ($null -ne $e) {
            $salida = [bool]$e.fuente.medida.salida
            if ($salidaAntes -and -not $salida) { [console]::Beep(500, 250); Decir 'Apagado' }
            $salidaAntes = $salida
        }
        if ($null -ne $p -and $p.estado -eq 'esperando usuario' -and "$($p.mensaje)" -match '^Diodo (\d+) de (\d+) \(D(\d+)\)') {
            $esperando = $true
            $diodo = $Matches[1]
            if ($diodo -ne $ultimoDiodo) { $ultimoDiodo = $diodo; Decir ("Coloca el " + $Matches[1] + ". D " + $Matches[3]) }
        }
    }

    # --- escuchar 1 s ---
    $r = $rec.Recognize([TimeSpan]::FromSeconds(1))
    if ($null -eq $r) { continue }
    $c = [math]::Round($r.Confidence, 2)
    $hora = (Get-Date).ToString('HH:mm:ss')
    if ($r.Confidence -lt $Confianza) { Write-Host "$hora  oido '$($r.Text)' con confianza $c : IGNORADO"; continue }
    Write-Host "$hora  oido '$($r.Text)' con confianza $c"

    if ($Prueba) { [console]::Beep(1200, 150); continue }

    # se vuelve a leer el estado justo antes de mandar nada
    $p = PlanDe (Estado)
    if ($null -eq $p -or $p.estado -ne 'esperando usuario' -or "$($p.mensaje)" -notmatch '^Diodo (\d+) de') {
        [console]::Beep(300, 400); Write-Host "          el plan no esta esperando en un diodo: no se manda nada"; continue
    }
    try {
        Invoke-WebRequest -Uri "$URL/api/ensayo/plan/continuar" -Method POST -Headers $AUTOR -ContentType 'application/json' -Body '{}' -UseBasicParsing -TimeoutSec 5 | Out-Null
        [console]::Beep(1200, 150)
        Write-Host "          CONTINUAR enviado (diodo $($Matches[1]))"
    } catch {
        [console]::Beep(300, 600)
        $d = if ($_.ErrorDetails) { $_.ErrorDetails.Message } else { $_.Exception.Message }
        Write-Host "          el panel NO ha continuado: $d"
        Decir 'No continua. Mira el panel'
    }
}
Write-Host "Fin."
