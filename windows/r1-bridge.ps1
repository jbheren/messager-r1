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

function Invoke-Relay($obj) {
    if ($DryRun) { Start-Sleep 1; $img = if ($obj.image_b64) { " [image, $($obj.image_b64.Length) base64 chars]" } else { '' }; return [pscustomobject]@{ reponse = "received (dry run): $($obj.texte)$img" } }
    $in = $Utf8.GetBytes(($obj | ConvertTo-Json -Compress))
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
        $users = @($body.messages | Where-Object { $_.role -eq 'user' })
        $sentence = if ($users.Count) { Get-Text $users[-1].content } else { '' }
        $hasTools = [bool]($body.PSObject.Properties['tools'] -and $body.tools)
        $streamed = [bool]($body.PSObject.Properties['stream'] -and $body.stream)
        $toolNames = if ($hasTools) { (@($body.tools | ForEach-Object { $_.function.name }) -join ',') } else { '-' }
        Write-Log ('request: {0} messages (last: {1}), tools [{2}], stream={3}, last sentence: {4}' -f @($body.messages).Count, @($body.messages)[-1].role, $toolNames, $streamed, $sentence.Substring(0, [Math]::Min(160, $sentence.Length)))

        $msgs = @($body.messages)
        $names = @(); if ($hasTools) { $names = @($body.tools | ForEach-Object { $_.function.name }) }
        $pingTool = @($names | Where-Object { $_ -match '(?i)ping' }) | Select-Object -First 1
        $id = 'bridge-' + [Guid]::NewGuid().ToString('N').Substring(0, 12)
        $t = [DateTimeOffset]::UtcNow.ToUnixTimeSeconds()
        $call = $null
        $t0 = Get-Date
        if ($msgs[-1].role -eq 'tool') {
            # Second half of OS3's check: it sends the ping result back, we just say "ok"
            $reply = 'ok'
            Write-Log 'OS3 check: tool result received, answered "ok" without the relay'
        } elseif ($pingTool -and $sentence -match '(?i)ping') {
            $call = @{ id = 'call_' + $id.Substring(7); type = 'function'; function = @{ name = $pingTool; arguments = '{}' } }
            $reply = $null
            Write-Log "OS3 check: returned a call to $pingTool without the relay"
        } else {
            $payload = @{ action = 'direct'; texte = $sentence; attente = $Wait }
            $photo = Find-Photo $(if ($users.Count) { $users[-1].content } else { $null }) $sentence
            if ($photo) {
                $payload.image_b64 = $photo.b64
                Write-Log ('photo: {0} KB, from {1}' -f [Math]::Round($photo.size / 1KB), $photo.source)
            }
            $reply = (Invoke-Relay $payload).reponse
            if (-not $reply) { $reply = 'The bridge got no answer.' }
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
