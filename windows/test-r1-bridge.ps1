<#
  test-r1-bridge.ps1 - checks r1-bridge.ps1 in dry run (no SSH, no herdr): OS3 ping check unchanged,
  allowed r1 tool returned then completed, forbidden / not offered / bad arguments refused, reading
  tool result passed back, stream and non-stream.
    powershell -NoProfile -ExecutionPolicy Bypass -File windows\test-r1-bridge.ps1 [-Bridge path\to\r1-bridge.ps1]
  Exit code 0 when every check passes.
#>
param(
    [string]$Bridge = (Join-Path $PSScriptRoot 'r1-bridge.ps1'),
    [string]$Tools = (Join-Path $PSScriptRoot '..\tests\os3_tools_sample.json'),
    [int]$Port = 18091
)
$ErrorActionPreference = 'Stop'
$offered = Get-Content -Raw -Encoding UTF8 $Tools | ConvertFrom-Json
$ps = (Get-Process -Id $PID).Path
$proc = Start-Process -FilePath $ps -PassThru -WindowStyle Hidden -ArgumentList @(
    '-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', "`"$Bridge`"", '-Port', $Port, '-DryRun')
$script:fails = 0
function Check([string]$what, [bool]$ok, $detail = '') {
    if ($ok) { Write-Host "PASS  $what" } else { $script:fails++; Write-Host "FAIL  $what  $detail" -ForegroundColor Red }
}
function Post($body) {
    $json = $body | ConvertTo-Json -Depth 20 -Compress
    $r = Invoke-WebRequest -UseBasicParsing -Method Post -Uri "http://127.0.0.1:$Port/v1/chat/completions" `
        -ContentType 'application/json; charset=utf-8' -Body ([System.Text.Encoding]::UTF8.GetBytes($json)) -TimeoutSec 20
    $raw = [System.Text.Encoding]::UTF8.GetString($r.RawContentStream.ToArray())
    if ($body.stream) {
        $chunks = @($raw -split "`n" | Where-Object { $_ -like 'data: {*' } | ForEach-Object { $_.Substring(6) | ConvertFrom-Json })
        $d = $chunks[0].choices[0].delta
        return @{ content = $d.content; tool_calls = $d.tool_calls; finish = $chunks[-1].choices[0].finish_reason }
    }
    $m = ($raw | ConvertFrom-Json).choices[0]
    return @{ content = $m.message.content; tool_calls = $m.message.tool_calls; finish = $m.finish_reason }
}
function Convo([string]$text, [bool]$stream = $false, $tools = $offered) {
    return @{ model = 'herdr-assistant'; stream = $stream; tools = @($tools)
        messages = [System.Collections.ArrayList]@(@{ role = 'system'; content = '...' }, @{ role = 'user'; content = $text }) }
}
function Relay($answer) { return 'DRYRUN_RELAY ' + ($answer | ConvertTo-Json -Depth 10 -Compress) }
function Add-Result($body, $tc, [string]$content) {
    [void]$body.messages.Add(@{ role = 'assistant'; content = $null; tool_calls = @(@{ id = $tc.id; type = 'function'; function = @{ name = $tc.function.name; arguments = $tc.function.arguments } }) })
    [void]$body.messages.Add(@{ role = 'tool'; tool_call_id = $tc.id; content = $content })
}

try {
    $up = $false
    for ($i = 0; $i -lt 40 -and -not $up; $i++) {
        Start-Sleep -Milliseconds 250
        try { Invoke-WebRequest -UseBasicParsing "http://127.0.0.1:$Port/v1/models" -TimeoutSec 2 | Out-Null; $up = $true } catch {}
    }
    Check 'bridge starts in dry run' $up
    if (-not $up) { exit 1 }

    foreach ($stream in @($false, $true)) {
        $tag = if ($stream) { '[stream]' } else { '[json]' }
        $b = Convo 'Now call the ping function' $stream
        $r = Post $b
        Check "$tag ping check returns a ping call" ($r.finish -eq 'tool_calls' -and $r.tool_calls[0].function.name -eq 'ping')
        Add-Result $b $r.tool_calls[0] 'pong'
        $r = Post $b
        Check "$tag ping result answered ok" ($r.content -eq 'ok' -and $r.finish -eq 'stop') "$($r.content)"

        $b = Convo (Relay @{ reponse = 'Minuteur lance.'; fini = $true; tool_call = @{ name = 'manage_timer'; arguments = @{ action = 'set'; minutes = 1 } } }) $stream
        $r = Post $b
        $tc = @($r.tool_calls)[0]
        Check "$tag allowed tool returned as a call" ($r.finish -eq 'tool_calls' -and $tc.function.name -eq 'manage_timer' -and $null -eq $r.content)
        $a = $tc.function.arguments | ConvertFrom-Json
        Check "$tag arguments passed as JSON text" ($a.action -eq 'set' -and $a.minutes -eq 1) "$($tc.function.arguments)"
        Add-Result $b $tc 'Timer set for 1 minute.'
        $r = Post $b
        Check "$tag tool result -> assistant's text" ($r.content -eq 'Minuteur lance.' -and $r.finish -eq 'stop') "$($r.content)"
    }

    $r = Post (Convo (Relay @{ reponse = 'OK.'; fini = $true; tool_call = @{ name = 'shell'; arguments = @{ command = 'whoami' } } }))
    Check 'shell refused' ($null -eq $r.tool_calls -and $r.finish -eq 'stop' -and $r.content -like 'OK.*') "$($r.content)"

    $r = Post (Convo (Relay @{ reponse = 'Menu.'; fini = $true; tool_call = @{ name = 'open_device_menu'; arguments = @{ menu = 'poweroff' } } }))
    Check 'open_device_menu refused' ($null -eq $r.tool_calls)

    $r = Post (Convo (Relay @{ reponse = 'Wifi coupe.'; fini = $true; tool_call = @{ name = 'change_device_settings'; arguments = @{ wifi = $false } } }))
    Check 'wifi off refused' ($null -eq $r.tool_calls)

    $r = Post (Convo (Relay @{ reponse = 'Volume.'; fini = $true; tool_call = @{ name = 'change_device_settings'; arguments = @{ volume = @{ operation = 'set'; value = 52 } } } }))
    Check 'volume 52 (not 0-1) refused' ($null -eq $r.tool_calls)

    $r = Post (Convo (Relay @{ reponse = 'Volume a 40.'; fini = $true; tool_call = @{ name = 'change_device_settings'; arguments = @{ volume = @{ operation = 'set'; value = 0.4 } } } }))
    Check 'volume 0.4 allowed' (@($r.tool_calls)[0].function.name -eq 'change_device_settings')

    $r = Post (Convo (Relay @{ reponse = 'Alarme.'; fini = $true; tool_call = @{ name = 'manage_alarm'; arguments = @{ time = 730 } } }))
    Check 'missing required argument refused' ($null -eq $r.tool_calls)

    $r = Post (Convo (Relay @{ reponse = 'Alarme.'; fini = $true; tool_call = @{ name = 'manage_alarm'; arguments = @{ action = 'set'; time = '7h30' } } }))
    Check 'wrong type refused' ($null -eq $r.tool_calls)

    $notOffered = @($offered | Where-Object { $_.function.name -ne 'manage_timer' })
    $r = Post (Convo (Relay @{ reponse = 'Fait.'; fini = $true; tool_call = @{ name = 'manage_timer'; arguments = @{ action = 'read' } } }) $false $notOffered)
    Check 'tool not offered by OS3 refused' ($null -eq $r.tool_calls)

    $b = Convo (Relay @{ reponse = ''; fini = $true; tool_call = @{ name = 'get_current_location'; arguments = @{} } })
    $r = Post $b
    $tc = @($r.tool_calls)[0]
    Check 'location call returned, arguments {}' ($tc.function.name -eq 'get_current_location' -and $tc.function.arguments -eq '{}') "$($tc.function.arguments)"
    Add-Result $b $tc '12 rue Exemple'
    $r = Post $b
    Check 'reading tool result passed back to the assistant' ($r.content -like '*result of get_current_location: 12 rue Exemple*') "$($r.content)"

    $b = Convo (Relay @{ reponse = 'Alarme reglee.'; fini = $true; tool_call = @{ name = 'manage_alarm'; arguments = @{ action = 'set'; time = 730 } } })
    $r = Post $b
    Add-Result $b @($r.tool_calls)[0] 'Error: unsupported'
    $r = Post $b
    Check 'failed action passed back to the assistant' ($r.content -like '*result of manage_alarm*') "$($r.content)"

    # Seen on the real r1 (20/12): OS3 appends a context-only user message after running the tool
    $ctx = "<supplementary-context>`n<current-time>`n2026-12-20 14:35:24 Sun (Europe/Paris)`n</current-time>`n<state-snapshot><worker state=`"completed`"><title>Old task</title></worker></state-snapshot>`n</supplementary-context>"
    foreach ($withResult in @($true, $false)) {
        $b = Convo (Relay @{ reponse = 'Minuteur lance.'; fini = $true; tool_call = @{ name = 'manage_timer'; arguments = @{ action = 'set'; minutes = 1 } } })
        $tc = @((Post $b).tool_calls)[0]
        if ($withResult) { Add-Result $b $tc 'Timer set.' }
        else { [void]$b.messages.Add(@{ role = 'assistant'; content = $null; tool_calls = @(@{ id = $tc.id; type = 'function'; function = @{ name = $tc.function.name; arguments = $tc.function.arguments } }) }) }
        [void]$b.messages.Add(@{ role = 'user'; content = $ctx })
        $r = Post $b
        Check "OS3 context after the tool (result: $withResult) -> assistant's text" ($r.content -eq 'Minuteur lance.' -and $r.finish -eq 'stop') "$($r.content)"
    }

    $b = Convo (Relay @{ reponse = 'SHOULD NOT BE SENT'; fini = $true })
    [void]$b.messages.Add(@{ role = 'assistant'; content = 'Il est midi.' })
    [void]$b.messages.Add(@{ role = 'user'; content = $ctx })
    $r = Post $b
    Check 'OS3 context alone: previous sentence not sent again' ($r.content -eq '' -and $r.finish -eq 'stop') "$($r.content)"
    $b = Convo 'x'
    $b.messages = [System.Collections.ArrayList]@(@{ role = 'user'; content = $ctx })
    $r = Post $b
    Check 'only OS3 context: empty answer, no error' ($r.content -eq '' -and $r.finish -eq 'stop') "$($r.content)"

    $b = Convo 'musique suivante'
    $prev = @{ id = 'call_x'; type = 'function'; function = @{ name = 'control_music'; arguments = '{"action":"next"}' } }
    for ($i = 0; $i -lt 3; $i++) { Add-Result $b $prev 'ok' }
    [void]$b.messages.Add(@{ role = 'user'; content = (Relay @{ reponse = 'Encore.'; fini = $true; tool_call = @{ name = 'control_music'; arguments = @{ action = 'next' } } }) })
    $r = Post $b
    Check 'new user sentence resets the chain' (@($r.tool_calls)[0].function.name -eq 'control_music')
} finally {
    try { Stop-Process -Id $proc.Id -Force } catch {}
}
if ($script:fails) { Write-Host "$($script:fails) check(s) failed" -ForegroundColor Red; exit 1 }
Write-Host 'All checks passed.'
