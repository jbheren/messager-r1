<#
  r1-bridge.ps1 - fake OpenAI model for OS3: forwards the user's last sentence to the herdr assistant
  through the relay over SSH ("direct" action), with no model in between, and returns its reply unchanged.
  Listens on 127.0.0.1 only. Run it as the dedicated standard account that has the SSH key:
    powershell -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File C:\messager-r1\r1-bridge.ps1 -RelayHost user@laptop
  OS3: main -> local model, URL http://127.0.0.1:8091/v1, model "herdr-assistant".
  Log: %LOCALAPPDATA%\messager-r1\r1-bridge.log (sentence cut to 160 characters, reply lengths).
  -DryRun: answers without calling the relay (tests the HTTP side).
  The body is read as bytes then decoded as UTF-8 (Content-Length counts bytes).
  Answers OS3's tool-call check ("call the ping function") by itself: a ping tool call, then "ok" to its
  result, without bothering the assistant.
  r1 photos are passed on (image_b64, 8 MB max): an image_url data: part, or an .os3\attachments path
  quoted in the text.
  r1 device tools: when the relay hands back a tool_call (timer, alarm, volume, music...), it is checked
  against the allowlist below (same as r1_tools.py) and against the tools OS3 offered in this request,
  then returned to OS3 as an OpenAI tool call. OS3 runs it on the r1 and sends the result (role=tool):
  the bridge then says the assistant's text, or passes the result back to it (reading tools, failures).
  -DryRun: a sentence "DRYRUN_RELAY {json}" makes the fake relay answer that JSON (tests).
#>
param(
    [int]$Port = 8091,
    [string]$Key = (Join-Path $env:USERPROFILE '.ssh\messager_r1'),
    [string]$RelayHost = $env:MESSAGER_HOST,
    [int]$Wait = 40,
    [switch]$DryRun
)
$ErrorActionPreference = 'Stop'
$Utf8 = New-Object System.Text.UTF8Encoding($false)
$Ssh = Join-Path $env:SystemRoot 'System32\OpenSSH\ssh.exe'
$LogFile = Join-Path $env:LOCALAPPDATA 'messager-r1\r1-bridge.log'
New-Item -ItemType Directory -Force -Path (Split-Path $LogFile) | Out-Null
function Write-Log([string]$t) {
    try { [System.IO.File]::AppendAllText($LogFile, ('{0:yyyy-MM-dd HH:mm:ss}  {1}' -f (Get-Date), $t) + "`r`n", $Utf8) } catch {}
}
if (-not $RelayHost -and -not $DryRun) { Write-Log 'MESSAGER_HOST (or -RelayHost) is missing: user@machine running herdr_relay.py'; exit 1 }

# --- r1 device tools: keep in step with r1_tools.py ---------------------------------------------
$R1Allowed = @('change_device_settings', 'manage_volume', 'manage_brightness', 'manage_alarm', 'manage_timer', 'manage_reminder', 'play_music',
    'control_music', 'open_photos', 'start_meeting_assistant', 'get_current_location', 'save_note_in_journal')
# Offered by OS3 but kept out on purpose: open_device_menu (security / PIN and power-off screens).
$R1ReadTools = @('get_current_location')
$R1DenyArgs = @{ change_device_settings = @('wifi', 'cellular', 'roaming', 'terminal_mode') }
$R1Fractions = @{ change_device_settings = @('volume', 'brightness') }
$R1MaxChain = 3
$PSCO = [System.Management.Automation.PSCustomObject]
$Pending = @{}   # tool call id -> @{ name; say; t }: what to say once OS3 has run it
$e = [char]0xE9
$Msg = @{
    done = @{ fr = "C'est fait."; en = 'Done.' }
    refused = @{ fr = "(Je n'ai pas pu agir sur le r1 : action non autoris${e}e.)"; en = "(I couldn't act on the r1: action not allowed.)" }
}
function Get-Lang([string]$t) {
    if ($t -match '(?i)[\u00e0-\u00ff\u0153]|\b(je|tu|est|quoi|alors|le|la|les|une|pour|mon|ma|mes|dans|avec)\b') { return 'fr' }
    return 'en'
}
function Test-IsNumber($v) { return ($v -isnot [bool]) -and ($v -is [int] -or $v -is [long] -or $v -is [double] -or $v -is [decimal]) }
function Test-JsonType($v, [string]$t) {
    switch ($t) {
        'string' { return $v -is [string] }
        'integer' { return ($v -isnot [bool]) -and ($v -is [int] -or $v -is [long]) }
        'number' { return Test-IsNumber $v }
        'boolean' { return $v -is [bool] }
        'object' { return $v -is $PSCO }
        'array' { return $v -is [array] }
    }
    return $true
}

# $null if the call may go to OS3, else the reason it is refused.
function Test-R1Call([string]$name, $a, $offered) {
    if ($R1Allowed -cnotcontains $name) { return "tool '$name' is not an allowed r1 device tool" }
    if ($a -isnot $PSCO) { return 'arguments must be a JSON object' }
    if (($a | ConvertTo-Json -Compress -Depth 8).Length -gt 4000) { return 'arguments too long' }
    $given = @($a.PSObject.Properties)
    foreach ($p in $given) {
        if ($R1DenyArgs[$name] -and $R1DenyArgs[$name] -contains $p.Name) { return "${name}: '$($p.Name)' is refused (could cut the r1 off or switch it to an untested mode)" }
    }
    foreach ($k in @($R1Fractions[$name])) {
        if (-not $k -or -not $a.PSObject.Properties[$k]) { continue }
        $v = $a.PSObject.Properties[$k].Value
        if ($v -isnot $PSCO -or @('set', 'increase', 'decrease') -cnotcontains $v.operation) { return "${name}: '$k' needs an operation set/increase/decrease" }
        $x = $v.value
        if (-not (Test-IsNumber $x) -or $x -lt 0 -or $x -gt 1) { return "${name}: '$k' value must be a number between 0.0 and 1.0" }
    }
    $tool = @($offered | Where-Object { $_.function.name -ceq $name }) | Select-Object -First 1
    if (-not $tool) { return "tool '$name' is not offered by OS3 in this request" }
    $schema = $tool.function.parameters
    $props = if ($schema -and $schema.PSObject.Properties['properties']) { $schema.properties } else { $null }
    if ($schema -and $schema.PSObject.Properties['required']) {
        foreach ($req in @($schema.required)) { if ($req -and -not $a.PSObject.Properties[$req]) { return "${name}: missing argument '$req'" } }
    }
    foreach ($p in $given) {
        $def = if ($props) { $props.PSObject.Properties[$p.Name] } else { $null }
        if (-not $def) {
            if ($schema -and $schema.PSObject.Properties['additionalProperties'] -and $schema.additionalProperties -eq $false) { return "${name}: unknown argument '$($p.Name)'" }
            continue
        }
        $def = $def.Value
        if ($def.PSObject.Properties['type'] -and $null -ne $p.Value) {
            $ok = $false
            foreach ($t in @($def.type)) { if (Test-JsonType $p.Value $t) { $ok = $true } }
            if (-not $ok) { return "${name}: argument '$($p.Name)' should be $(@($def.type) -join '/')" }
        }
        if ($def.PSObject.Properties['enum'] -and @($def.enum) -cnotcontains $p.Value) { return "${name}: '$($p.Name)' must be one of $(@($def.enum) -join ', ')" }
    }
    return $null
}

# A user message carrying only OS3's own context (time, task snapshot), no sentence from the user:
# OS3 appends one after running a tool. It must not be taken for something the user said.
$ContextRx = '(?s)<supplementary-context>.*?(</supplementary-context>|\z)'
function Test-ContextOnly($m) {
    if ($m.role -ne 'user') { return $false }
    $t = Get-Text $m.content
    return ($t -like '*<supplementary-context>*') -and -not ([regex]::Replace($t, $ContextRx, '').Trim())
}
function Remove-TrailingContext($msgs) {
    $list = [System.Collections.ArrayList]@($msgs)
    while ($list.Count -and (Test-ContextOnly $list[$list.Count - 1])) { $list.RemoveAt($list.Count - 1) }
    return , $list.ToArray()
}

# Assistant tool-call turns since the user's last sentence.
function Get-ChainCount($msgs) {
    $n = 0
    for ($i = $msgs.Count - 1; $i -ge 0; $i--) {
        if ($msgs[$i].role -eq 'user') { break }
        if ($msgs[$i].role -eq 'assistant' -and $msgs[$i].PSObject.Properties['tool_calls'] -and $msgs[$i].tool_calls) { $n++ }
    }
    return $n
}

# For a conversation ending with role=tool: id and name of the call it answers.
function Get-AnsweredCall($msgs) {
    $last = $msgs[-1]
    $tid = if ($last.PSObject.Properties['tool_call_id']) { $last.tool_call_id } else { $null }
    for ($i = $msgs.Count - 2; $i -ge 0; $i--) {
        if (-not ($msgs[$i].PSObject.Properties['tool_calls'] -and $msgs[$i].tool_calls)) { continue }
        foreach ($c in @($msgs[$i].tool_calls)) {
            if (-not $tid -or $c.id -eq $tid) { return @{ id = $c.id; name = $c.function.name } }
        }
    }
    return @{ id = $tid; name = $(if ($last.PSObject.Properties['name']) { $last.name } else { $null }) }
}

function Get-ResultText($content) {
    $t = if ($null -eq $content) { '' } elseif ($content -is [string]) { $content } elseif ($content -is [array]) { Get-Text $content } else { $content | ConvertTo-Json -Compress -Depth 8 }
    $t = ([string]$t).Trim()
    return $t.Substring(0, [Math]::Min(1500, $t.Length))
}

# Relay answer -> @{ reply; call }: an allowed, offered tool call becomes an OpenAI tool call.
function Resolve-RelayAnswer($rel, $msgs, $offered, [string]$callId, [string]$lang) {
    $reply = if ($rel.PSObject.Properties['reponse'] -and $rel.reponse) { ([string]$rel.reponse).Trim() } else { '' }
    $tc = if ($rel.PSObject.Properties['tool_call']) { $rel.tool_call } else { $null }
    if (-not $tc) {
        if (-not $reply) { $reply = 'The bridge got no answer.' }
        return @{ reply = $reply; call = $null }
    }
    $err = Test-R1Call ([string]$tc.name) $tc.arguments $offered
    if (-not $err -and (Get-ChainCount $msgs) -ge $R1MaxChain) { $err = "more than $R1MaxChain r1 tools in a row" }
    if ($err) {
        Write-Log "r1 tool refused: $err"
        $why = $Msg.refused[$lang]
        return @{ reply = $(if ($reply) { "$reply $why" } else { $why }); call = $null }
    }
    $argsJson = $tc.arguments | ConvertTo-Json -Compress -Depth 8
    foreach ($k in @($Pending.Keys)) { if (((Get-Date) - $Pending[$k].t).TotalSeconds -gt 600) { $Pending.Remove($k) } }
    $Pending[$callId] = @{ name = [string]$tc.name; say = $reply; t = Get-Date }
    Write-Log ('r1 tool: returned a call to {0} {1}' -f $tc.name, $argsJson.Substring(0, [Math]::Min(200, $argsJson.Length)))
    return @{ reply = $null; call = @{ id = $callId; type = 'function'; function = @{ name = [string]$tc.name; arguments = $argsJson } } }
}

# OS3 ran an r1 tool we asked for: say the assistant's text, or give the result back to it.
function Complete-R1Tool($answered, $msgs, $offered, [string]$callId, [string]$lang) {
    $name = $answered.name
    $p = $null
    if ($answered.id -and $Pending.ContainsKey($answered.id)) { $p = $Pending[$answered.id]; $Pending.Remove($answered.id) }
    $content = Get-ResultText $msgs[-1].content
    $failed = $content -match '(?i)\b(error|erreur|failed|\u00e9chec|denied|refused)\b'
    Write-Log ('r1 tool result: {0} ({1} characters{2})' -f $name, $content.Length, $(if ($failed) { ', looks like a failure' } else { '' }))
    if ($p -and $p.say -and $R1ReadTools -cnotcontains $name -and -not $failed) { return @{ reply = $p.say; call = $null } }
    $rel = Invoke-Relay @{ action = 'direct'; texte = ''; attente = $Wait; resultat_outil = @{ name = $name; content = $content } }
    return (Resolve-RelayAnswer $rel $msgs $offered $callId $lang)
}

function Invoke-Relay($obj) {
    if ($DryRun -and $obj.resultat_outil) { Start-Sleep 1; return [pscustomobject]@{ reponse = "received (dry run): result of $($obj.resultat_outil.name): $($obj.resultat_outil.content)" } }
    if ($DryRun -and ([string]$obj.texte).StartsWith('DRYRUN_RELAY ')) { return (([string]$obj.texte).Substring(13) | ConvertFrom-Json) }
    if ($DryRun) { Start-Sleep 1; $img = if ($obj.image_b64) { " [image, $($obj.image_b64.Length) base64 chars]" } else { '' }; return [pscustomobject]@{ reponse = "received (dry run): $($obj.texte)$img" } }
    $in = $Utf8.GetBytes(($obj | ConvertTo-Json -Compress -Depth 6))
    $psi = New-Object System.Diagnostics.ProcessStartInfo
    $psi.FileName = $Ssh
    $psi.Arguments = "-T -i `"$Key`" -o BatchMode=yes -o ConnectTimeout=5 -o StrictHostKeyChecking=accept-new $RelayHost"
    $psi.UseShellExecute = $false
    $psi.CreateNoWindow = $true
    $psi.RedirectStandardInput = $true
    $psi.RedirectStandardOutput = $true
    $psi.RedirectStandardError = $true
    $psi.StandardOutputEncoding = $Utf8
    $psi.StandardErrorEncoding = $Utf8
    $p = [System.Diagnostics.Process]::Start($psi)
    $reading = $p.StandardOutput.ReadToEndAsync()
    $errors = $p.StandardError.ReadToEndAsync()
    try { $p.StandardInput.BaseStream.Write($in, 0, $in.Length); $p.StandardInput.Close() } catch {}
    if (-not $p.WaitForExit(($Wait + 20) * 1000)) {
        try { $p.Kill() } catch {}
        throw "relay: no answer within $($Wait + 20) s"
    }
    $p.WaitForExit()
    $out = $reading.Result.Trim()
    if (-not $out) { throw "relay unreachable (ssh exit $($p.ExitCode)): $($errors.Result.Trim())" }
    return ($out | ConvertFrom-Json)
}

function Get-Text($content) {
    if ($content -is [string]) { return $content }
    return ((@($content) | Where-Object { $_.type -eq 'text' } | ForEach-Object { $_.text }) -join ' ')
}

# r1 photo in the last user message: an image_url data:image/...;base64 part, else an OS3 attachment path quoted in the text.
$PHOTO_MAX = 8MB
function Find-Photo($content, [string]$text) {
    if ($content -and $content -isnot [string]) {
        foreach ($part in @($content)) {
            if ($part.type -ne 'image_url') { continue }
            $url = if ($part.image_url -is [string]) { $part.image_url } else { $part.image_url.url }
            if ($url -match '^data:image/[a-zA-Z+.-]+;base64,(.+)$') {
                $b64 = $Matches[1]
                $size = [int]($b64.Length * 3 / 4)
                if ($size -gt $PHOTO_MAX) { Write-Log "photo skipped: $([Math]::Round($size / 1MB, 1)) MB, over 8 MB"; return $null }
                return @{ b64 = $b64; size = $size; source = 'parts' }
            }
        }
    }
    $pattern = '(?i)[A-Z]:[\\/][^\s"''<>|*?]*?[\\/]\.os3[\\/]attachments[\\/][^\s"''<>|*?\\/]+\.(?:jpe?g|png)'
    foreach ($m in [regex]::Matches([string]$text, $pattern)) {
        $path = $m.Value
        if (-not (Test-Path -LiteralPath $path -PathType Leaf)) { Write-Log "photo quoted but missing: $(Split-Path $path -Leaf)"; continue }
        $size = (Get-Item -LiteralPath $path).Length
        if ($size -gt $PHOTO_MAX) { Write-Log "photo skipped: $([Math]::Round($size / 1MB, 1)) MB, over 8 MB"; return $null }
        return @{ b64 = [Convert]::ToBase64String([IO.File]::ReadAllBytes($path)); size = $size; source = 'attachment' }
    }
    return $null
}

$REASONS = @{ 200 = 'OK'; 400 = 'Bad Request'; 404 = 'Not Found'; 405 = 'Method Not Allowed'; 500 = 'Internal Server Error' }
function Send-Http($stream, [int]$code, [string]$type, [string]$body) {
    $bytes = $Utf8.GetBytes($body)
    $head = "HTTP/1.1 $code $($REASONS[$code])`r`nContent-Type: $type; charset=utf-8`r`nContent-Length: $($bytes.Length)`r`nConnection: close`r`n`r`n"
    $h = [System.Text.Encoding]::ASCII.GetBytes($head)
    $stream.Write($h, 0, $h.Length); $stream.Write($bytes, 0, $bytes.Length); $stream.Flush()
}

# Reads an HTTP request as bytes: headers up to CRLFCRLF, then exactly Content-Length bytes of body.
function Read-Request($stream) {
    $stream.ReadTimeout = 30000
    $mem = New-Object System.IO.MemoryStream
    $buf = New-Object byte[] 65536
    $headEnd = -1
    while ($headEnd -lt 0) {
        $n = $stream.Read($buf, 0, $buf.Length)
        if ($n -le 0) { break }
        $mem.Write($buf, 0, $n)
        $all = $mem.ToArray()
        for ($i = [Math]::Max(0, $all.Length - $n - 3); $i -le $all.Length - 4; $i++) {
            if ($all[$i] -eq 13 -and $all[$i + 1] -eq 10 -and $all[$i + 2] -eq 13 -and $all[$i + 3] -eq 10) { $headEnd = $i; break }
        }
        if ($mem.Length -gt 1MB -and $headEnd -lt 0) { throw 'headers too long' }
    }
    if ($headEnd -lt 0) { throw 'incomplete request' }
    $all = $mem.ToArray()
    $lines = [System.Text.Encoding]::ASCII.GetString($all, 0, $headEnd) -split "`r`n"
    $length = 0
    foreach ($h in $lines[1..($lines.Count - 1)]) { if ($h -match '^Content-Length:\s*(\d+)') { $length = [int]$Matches[1] } }
    $body = New-Object System.IO.MemoryStream
    $start = $headEnd + 4
    if ($all.Length -gt $start) { $body.Write($all, $start, $all.Length - $start) }
    while ($body.Length -lt $length) {
        $n = $stream.Read($buf, 0, [Math]::Min($buf.Length, $length - $body.Length))
        if ($n -le 0) { break }
        $body.Write($buf, 0, $n)
    }
    return @{ line = $lines[0]; body = $Utf8.GetString($body.ToArray(), 0, [Math]::Min($body.Length, $length)) }
}

$listener = New-Object System.Net.Sockets.TcpListener([System.Net.IPAddress]::Loopback, $Port)
$listener.Start()
Write-Log "bridge listening on 127.0.0.1:$Port$(if ($DryRun) { ' (dry run)' })"
while ($true) {
    $client = $listener.AcceptTcpClient()
    $stream = $null
    try {
        $stream = $client.GetStream()
        $req = Read-Request $stream
        $line = $req.line

        if ($line -match '^GET /v1/models') {
            Send-Http $stream 200 'application/json' '{"object":"list","data":[{"id":"herdr-assistant","object":"model","owned_by":"local"}]}'
            continue
        }
        if ($line -notmatch '^POST /v1/chat/completions') {
            Write-Log "ignored request: $line"
            Send-Http $stream 404 'application/json' '{"error":{"message":"not found"}}'
            continue
        }

        $body = $req.body | ConvertFrom-Json
        $all = @($body.messages)
        $msgs = Remove-TrailingContext $all   # OS3's context-only messages are not the user speaking
        $trailingContext = $all.Count - $msgs.Count
        if (-not $msgs.Count) { $msgs = @([pscustomobject]@{ role = 'user'; content = '' }) }
        $users = @($msgs | Where-Object { $_.role -eq 'user' })
        $sentence = if ($users.Count) { Get-Text $users[-1].content } else { '' }
        $hasTools = [bool]($body.PSObject.Properties['tools'] -and $body.tools)
        $streamed = [bool]($body.PSObject.Properties['stream'] -and $body.stream)
        $toolNames = if ($hasTools) { (@($body.tools | ForEach-Object { $_.function.name }) -join ',') } else { '-' }
        Write-Log ('request: {0} messages (last: {1}), tools [{2}], stream={3}, last sentence: {4}' -f @($body.messages).Count, @($body.messages)[-1].role, $toolNames, $streamed, $sentence.Substring(0, [Math]::Min(160, $sentence.Length)))

        $names = @(); if ($hasTools) { $names = @($body.tools | ForEach-Object { $_.function.name }) }
        $pingTool = @($names | Where-Object { $_ -match '(?i)ping' }) | Select-Object -First 1
        $id = 'bridge-' + [Guid]::NewGuid().ToString('N').Substring(0, 12)
        $t = [DateTimeOffset]::UtcNow.ToUnixTimeSeconds()
        $call = $null
        $t0 = Get-Date
        $callId = 'call_' + $id.Substring(7)
        $lang = Get-Lang ($sentence -replace '<[^>]+>', ' ')
        $offered = if ($hasTools) { @($body.tools) } else { @() }
        $answered = if ($msgs[-1].role -eq 'tool') { Get-AnsweredCall $msgs } else { $null }
        $lastCall = if ($msgs[-1].role -eq 'assistant' -and $msgs[-1].PSObject.Properties['tool_calls'] -and $msgs[-1].tool_calls) { @($msgs[-1].tool_calls)[0] } else { $null }
        if ($answered -and $answered.name -and $R1Allowed -ccontains $answered.name) {
            # OS3 ran an r1 device tool the assistant asked for
            $r = Complete-R1Tool $answered $msgs $offered $callId $lang
            $reply = $r.reply; $call = $r.call
        } elseif ($lastCall -and $R1Allowed -ccontains $lastCall.function.name) {
            # OS3 ran the tool but sent no result: say the assistant's text (or "done") rather than relay context
            $p = $null
            if ($lastCall.id -and $Pending.ContainsKey($lastCall.id)) { $p = $Pending[$lastCall.id]; $Pending.Remove($lastCall.id) }
            $reply = if ($p -and $p.say) { $p.say } else { $Msg.done[$lang] }
            Write-Log "r1 tool $($lastCall.function.name): no result message from OS3, said the assistant's text"
        } elseif ($trailingContext -and $msgs[-1].role -ne 'tool') {
            # OS3 context with no r1 tool just before: never re-send the user's previous sentence
            $reply = ''
            Write-Log 'OS3 context-only message: answered without the relay'
        } elseif ($msgs[-1].role -eq 'tool') {
            # Second half of OS3's check: it sends the ping result back, we just say "ok"
            $reply = 'ok'
            Write-Log 'OS3 check: tool result received, answered "ok" without the relay'
        } elseif ($pingTool -and $sentence -match '(?i)ping') {
            $call = @{ id = $callId; type = 'function'; function = @{ name = $pingTool; arguments = '{}' } }
            $reply = $null
            Write-Log "OS3 check: returned a call to $pingTool without the relay"
        } else {
            $payload = @{ action = 'direct'; texte = $sentence; attente = $Wait }
            $photo = Find-Photo $(if ($users.Count) { $users[-1].content } else { $null }) $sentence
            if ($photo) {
                $payload.image_b64 = $photo.b64
                Write-Log ('photo: {0} KB, from {1}' -f [Math]::Round($photo.size / 1KB), $photo.source)
            }
            $r = Resolve-RelayAnswer (Invoke-Relay $payload) $msgs $offered $callId $lang
            $reply = $r.reply; $call = $r.call
        }
        $finish = if ($call) { 'tool_calls' } else { 'stop' }
        if ($streamed) {
            $delta = if ($call) { @{ role = 'assistant'; tool_calls = @(@{ index = 0; id = $call.id; type = 'function'; function = $call.function }) } } else { @{ role = 'assistant'; content = $reply } }
            $d1 = @{ id = $id; object = 'chat.completion.chunk'; created = $t; model = 'herdr-assistant'; choices = @(@{ index = 0; delta = $delta; finish_reason = $null }) } | ConvertTo-Json -Compress -Depth 8
            $d2 = @{ id = $id; object = 'chat.completion.chunk'; created = $t; model = 'herdr-assistant'; choices = @(@{ index = 0; delta = @{}; finish_reason = $finish }) } | ConvertTo-Json -Compress -Depth 8
            Send-Http $stream 200 'text/event-stream' "data: $d1`n`ndata: $d2`n`ndata: [DONE]`n`n"
        } else {
            $message = if ($call) { @{ role = 'assistant'; content = $null; tool_calls = @($call) } } else { @{ role = 'assistant'; content = $reply } }
            $r = @{ id = $id; object = 'chat.completion'; created = $t; model = 'herdr-assistant'; choices = @(@{ index = 0; message = $message; finish_reason = $finish }); usage = @{ prompt_tokens = 0; completion_tokens = 0; total_tokens = 0 } } | ConvertTo-Json -Compress -Depth 8
            Send-Http $stream 200 'application/json' $r
        }
        Write-Log ('answer: {0} in {1:N1} s' -f $(if ($call) { "call to $($call.function.name)" } else { "$($reply.Length) characters" }), ((Get-Date) - $t0).TotalSeconds)
    } catch {
        Write-Log ('error: ' + $_.Exception.Message)
        try { if ($stream) { Send-Http $stream 500 'application/json' (@{ error = @{ message = "bridge: $($_.Exception.Message)" } } | ConvertTo-Json -Compress) } } catch {}
    } finally { $client.Close() }
}
