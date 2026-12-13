"""
Windows pull-bridge for Tahesab.

The VPS queues DoNew* jobs; an agent on the Tahesab PC pulls them and
POSTs to https://127.0.0.1:8081 (or http://127.0.0.1:9550).
"""
from __future__ import annotations

import json
from datetime import datetime

from fastapi import APIRouter, Depends, Header, HTTPException
from fastapi.responses import PlainTextResponse, Response
from pydantic import BaseModel
from sqlalchemy.orm import Session

from app.config import settings
from app.db import get_db
from app.models_db import TahesabOutbox
from app.services import tahesab

router = APIRouter(prefix="/api/tahesab-bridge", tags=["tahesab-bridge"])


def _require_bridge(authorization: str | None = Header(default=None), x_bridge_token: str | None = Header(default=None)):
    expected = (settings.TAHESAB_BRIDGE_TOKEN or "").strip()
    if not settings.TAHESAB_ENABLED or not expected:
        raise HTTPException(status_code=503, detail="tahesab bridge disabled")
    got = (x_bridge_token or "").strip()
    if not got and authorization:
        parts = authorization.split(" ", 1)
        if len(parts) == 2 and parts[0].lower() == "bearer":
            got = parts[1].strip()
    if not got or got != expected:
        raise HTTPException(status_code=401, detail="invalid bridge token")


class AckIn(BaseModel):
    id: str
    ok: bool
    # Tahesab often wraps payloads as a one-element JSON array; accept both.
    result: dict | list | None = None
    error: str | None = None
    # True for business errors that must not be retried (e.g. duplicate phone
    # when lookup also failed). Transient network errors leave this false.
    permanent: bool = False


def _normalize_ack_result(result: dict | list | None) -> dict:
    """Unwrap [{...}] / [{...}, ...] Tahesab envelopes into one dict for apply_*."""
    if result is None:
        return {}
    if isinstance(result, dict):
        return result
    if isinstance(result, list):
        items = [item for item in result if isinstance(item, dict)]
        if len(items) == 1:
            return items[0]
        return {"rows": items}
    return {}


@router.get("/config")
def bridge_config(_auth=Depends(_require_bridge)):
    return tahesab.bridge_agent_config()


@router.get("/next")
def bridge_next(db: Session = Depends(get_db), _auth=Depends(_require_bridge)):
    from datetime import timedelta

    from sqlalchemy import or_, and_

    from app.models_db import Order, User

    now = datetime.utcnow()
    stale_before = now - timedelta(seconds=20)
    # Drop asnad jobs the agent abandoned so PDF refresh cannot stick forever.
    tahesab.release_stale_asnad_jobs(db)
    ready = or_(
        TahesabOutbox.status == "pending",
        and_(
            TahesabOutbox.status == "claimed",
            TahesabOutbox.updated_at < stale_before,
        ),
    )
    # Voids first — deleting a همپوشانی must not wait behind مانده / PDF refresh.
    job = (
        db.query(TahesabOutbox)
        .filter(ready, TahesabOutbox.method == "DoDeleteSanad")
        .order_by(TahesabOutbox.created_at.asc())
        .first()
    )
    # Then DoListAsnad so PDF ledger refresh is never starved by مانده.
    if not job:
        job = (
            db.query(TahesabOutbox)
            .filter(ready, TahesabOutbox.method == tahesab.ASNAD_METHOD)
            .order_by(TahesabOutbox.created_at.asc())
            .first()
        )
    # Then آبشده فروشان dealer-list refresh (DoListMoshtari).
    if not job:
        job = (
            db.query(TahesabOutbox)
            .filter(ready, TahesabOutbox.ref_type == tahesab.ABSHODE_SELLERS_REF)
            .order_by(TahesabOutbox.created_at.asc())
            .first()
        )
    if not job:
        tahesab.maybe_enqueue_online_mande_refresh(db)
        db.commit()
        job = (
            db.query(TahesabOutbox)
            .filter(ready)
            .order_by(TahesabOutbox.created_at.asc())
            .first()
        )
    if not job:
        return {"job": None}
    try:
        params = json.loads(job.params_json or "[]")
    except json.JSONDecodeError:
        params = []

    # Keep sanad moshtari_code in sync with the linked user (fixes phone-link races).
    if (
        job.method in ("DoNewSanadBuySaleGOLD", "DoNewSanadBuySaleSEKEH")
        and job.ref_type == "order"
        and job.ref_id
        and len(params) > 1
    ):
        order = db.query(Order).filter(Order.id == job.ref_id).first()
        if order and order.user_id:
            user = db.query(User).filter(User.id == order.user_id).first()
            if user and user.tahesab_moshtari_id is not None:
                live = int(user.tahesab_moshtari_id)
                if params[1] != live:
                    params[1] = live
                    job.params_json = json.dumps(params, ensure_ascii=False)

    mapped = [tahesab._persian_for_tahesab(p) for p in params]
    body = {job.method: mapped}
    body_json = json.dumps(body, ensure_ascii=True, separators=(",", ":"))

    job.status = "claimed"
    job.updated_at = now
    db.add(job)
    db.commit()

    return {
        "job": {
            "id": job.id,
            "method": job.method,
            "params": mapped,
            "ref_type": job.ref_type,
            "ref_id": job.ref_id,
            "body": body,
            "body_json": body_json,
        }
    }


@router.post("/ack")
def bridge_ack(payload: AckIn, db: Session = Depends(get_db), _auth=Depends(_require_bridge)):
    job = db.query(TahesabOutbox).filter(TahesabOutbox.id == payload.id).first()
    if not job:
        raise HTTPException(status_code=404, detail="job not found")

    job.attempts = (job.attempts or 0) + 1
    job.updated_at = datetime.utcnow()
    if payload.ok:
        result = _normalize_ack_result(payload.result)
        job.status = "done"
        job.result_json = json.dumps(result, ensure_ascii=False)
        job.last_error = None
        tahesab.apply_bridge_result(db, job, result)
    else:
        err = (payload.error or "unknown")[:2000]
        # New TEST book has no old vouchers. Tahesab logs each retry as ارسال ناموفق.
        if (job.method or "") == "DoListMoshtari" and tahesab.moshtari_empty_error(err):
            result = {"DoListMoshtari": [], "note": err}
            job.status = "done"
            job.result_json = json.dumps(result, ensure_ascii=False)
            job.last_error = None
            tahesab.apply_bridge_result(db, job, result)
        elif (job.method or "") == "DoListGorooh" and not (err or "").strip():
            # A JSON array has no ERROR field. The old script reports that as a
            # blank failure and would retry it eight times. Stop after one.
            job.last_error = "group list was not acknowledged"
            job.status = "error"
        elif (job.method or "") == "DoDeleteSanad" and tahesab.sanad_missing_error(err):
            try:
                params = json.loads(job.params_json or "[]")
            except json.JSONDecodeError:
                params = []
            factor = params[0] if params else "missing"
            result = {"DELETED": factor, "note": err}
            job.status = "done"
            job.result_json = json.dumps(result, ensure_ascii=False)
            job.last_error = None
            tahesab.apply_bridge_result(db, job, result)
        else:
            job.last_error = err
            # Permanent business errors (duplicate phone, etc.) or too many tries.
            if payload.permanent or job.attempts >= 8:
                job.status = "error"
            else:
                job.status = "pending"
    db.add(job)
    db.commit()
    return {"status": job.status}


@router.get("/status")
def bridge_status(db: Session = Depends(get_db), _auth=Depends(_require_bridge)):
    pending = db.query(TahesabOutbox).filter(TahesabOutbox.status == "pending").count()
    done = db.query(TahesabOutbox).filter(TahesabOutbox.status == "done").count()
    error = db.query(TahesabOutbox).filter(TahesabOutbox.status == "error").count()
    return {
        "pending": pending,
        "done": done,
        "error": error,
        "mode": settings.TAHESAB_MODE,
        "enabled": settings.TAHESAB_ENABLED,
    }


@router.get("/agent.ps1", response_class=PlainTextResponse)
def bridge_agent_script():
    """
    Downloadable Windows PowerShell agent. Open on the Tahesab PC:
      powershell -ExecutionPolicy Bypass -File agent.ps1
    Or: irm https://ghasrtala.ir/api/tahesab-bridge/agent.ps1 | iex
    (script embeds bridge URL; token still required via env or prompt)
    """
    token = (settings.TAHESAB_BRIDGE_TOKEN or "").replace("'", "''")
    base = "https://ghasrtala.ir"
    # NOTE: this is a Python f-string — double every PowerShell `{` / `}` that
    # must survive into the downloaded .ps1 (including -f placeholders).
    script = f'''# Tahesab pull-bridge — final shop books. Starts when Tahesab is open.
$ErrorActionPreference = "Continue"
$ProgressPreference = "SilentlyContinue"
try {{
  chcp 65001 | Out-Null
  [Console]::InputEncoding  = New-Object System.Text.UTF8Encoding $false
  [Console]::OutputEncoding = New-Object System.Text.UTF8Encoding $false
  $OutputEncoding = [Console]::OutputEncoding
}} catch {{}}
$BridgeBase = "{base}"
$BridgeToken = if ($env:GOLDAPP_TAHESAB_BRIDGE_TOKEN) {{ $env:GOLDAPP_TAHESAB_BRIDGE_TOKEN }} else {{ "{token}" }}
$Headers = @{{ "X-Bridge-Token" = $BridgeToken; "Accept" = "application/json" }}

Write-Host "Fetching Tahesab config from VPS..."
try {{
  # PS 5.1 often mis-decodes UTF-8 JSON as Latin-1 — force UTF-8 via WebClient.
  $wc = New-Object System.Net.WebClient
  $wc.Headers["X-Bridge-Token"] = $BridgeToken
  $wc.Headers["Accept"] = "application/json"
  $wc.Encoding = [System.Text.Encoding]::UTF8
  $cfg = ($wc.DownloadString("$BridgeBase/api/tahesab-bridge/config")) | ConvertFrom-Json
  $wc.Dispose()
}} catch {{
  Write-Host "ERROR: cannot reach bridge config: $_"
  exit 1
}}

$TahesabUrl = [string]$cfg.tahesab_base_url
$TahesabToken = [string]$cfg.tahesab_token
$DbName = [string]$cfg.tahesab_dbname
$VerifySsl = [bool]$cfg.tahesab_verify_ssl
$TargetLabel = [string]$cfg.target_label
if (-not $TargetLabel -or $TargetLabel -eq "TEST") {{ $TargetLabel = "FINAL" }}
# Keep banner ASCII-safe in older Windows consoles
if ($TargetLabel -match "[^\\x00-\\x7F]") {{ $TargetLabel = "FINAL" }}
# New PC overrides: local token/URL/dbname without waiting for a VPS .env edit.
if ($env:GOLDAPP_TAHESAB_BASE_URL) {{ $TahesabUrl = $env:GOLDAPP_TAHESAB_BASE_URL.Trim().TrimEnd('/') }}
if ($env:GOLDAPP_TAHESAB_TOKEN) {{ $TahesabToken = $env:GOLDAPP_TAHESAB_TOKEN.Trim() }}
if ($env:GOLDAPP_TAHESAB_DBNAME) {{ $DbName = $env:GOLDAPP_TAHESAB_DBNAME.Trim() }}
$Allowed = @()
if ($cfg.allowed_dbnames) {{ $Allowed = @($cfg.allowed_dbnames | ForEach-Object {{ "$_".ToLower() }}) }}
$Blocked = @()
if ($cfg.blocked_dbnames) {{ $Blocked = @($cfg.blocked_dbnames | ForEach-Object {{ "$_".ToLower() }}) }}
$Poll = [int]$cfg.poll_seconds
if ($Poll -lt 1) {{ $Poll = 2 }}

if (-not $VerifySsl) {{
  try {{
    add-type @"
using System.Net;
using System.Net.Security;
using System.Security.Cryptography.X509Certificates;
public static class TahesabTls {{
  public static void Trust() {{
    ServicePointManager.ServerCertificateValidationCallback =
      delegate {{ return true; }};
    ServicePointManager.SecurityProtocol =
      SecurityProtocolType.Tls12 | SecurityProtocolType.Tls11 | SecurityProtocolType.Tls;
  }}
}}
"@
    [TahesabTls]::Trust()
  }} catch {{
    # Already registered from a previous run in this session — ignore.
  }}
}}

$ThHeaders = @{{
  "Authorization" = "Bearer $TahesabToken"
  "DBName" = $DbName
  "Accept" = "application/json"
}}

Write-Host ""
Write-Host "############################################" -ForegroundColor Yellow
Write-Host "  TARGET: $TargetLabel  (final shop books)" -ForegroundColor Yellow
Write-Host "  DBName header: $DbName" -ForegroundColor Yellow
Write-Host "  Opens by itself when Tahesab is open" -ForegroundColor Yellow
Write-Host "  Body: ASCII JSON with \\uXXXX Persian escapes" -ForegroundColor Yellow
Write-Host "############################################" -ForegroundColor Yellow
Write-Host ""

function Test-TahesabReady {{
  $proc = $false
  try {{
    $hits = @(Get-CimInstance Win32_Process -ErrorAction SilentlyContinue | Where-Object {{
      $n = [string]$_.Name
      $c = [string]$_.CommandLine
      ($n -match '(?i)tahesab|tahsab') -or ($c -match '(?i)tahesab|tahsab')
    }})
    if ($hits.Count -gt 0) {{ $proc = $true }}
  }} catch {{}}
  $port = $false
  foreach ($p in 8081, 9550) {{
    $tcp = New-Object System.Net.Sockets.TcpClient
    try {{
      $iar = $tcp.BeginConnect('127.0.0.1', $p, $null, $null)
      if ($iar.AsyncWaitHandle.WaitOne(500, $false) -and $tcp.Connected) {{ $port = $true }}
    }} catch {{}} finally {{
      try {{ $tcp.Close() }} catch {{}}
    }}
    if ($port) {{ break }}
  }}
  return ($proc -or $port)
}}

function Install-BridgeAutostart {{
  try {{
    $dir = Join-Path $env:LOCALAPPDATA 'GhasrTala'
    New-Item -ItemType Directory -Force -Path $dir | Out-Null
    $batPath = Join-Path $dir 'Tahesab-Sync-GhasrTala.bat'
    $startPath = Join-Path $dir 'startup.ps1'
    $wc = New-Object System.Net.WebClient
    $wc.DownloadFile("$BridgeBase/api/tahesab-bridge/agent.bat", $batPath)
    $wc.DownloadFile("$BridgeBase/api/tahesab-bridge/startup.ps1", $startPath)
    $wc.Dispose()
    & powershell.exe -NoProfile -ExecutionPolicy Bypass -File $startPath -Install
    Write-Host "Startup ready: the bridge window opens when Tahesab's API starts."
  }} catch {{
    Write-Host "Startup was not registered. This window still syncs while it is open."
  }}
}}

$script:BridgeMutex = New-Object System.Threading.Mutex($false, 'GhasrTalaTahesabBridge')
if (-not $script:BridgeMutex.WaitOne(0)) {{
  Write-Host "Bridge is already running in another window."
  Start-Sleep -Seconds 30
  exit 0
}}
Install-BridgeAutostart

Write-Host "Waiting for the final Tahesab app (process or API port 8081/9550)..." -ForegroundColor Cyan
while (-not (Test-TahesabReady)) {{
  Start-Sleep -Seconds 3
}}
Write-Host "Tahesab is open. Connecting the final shop bridge." -ForegroundColor Green

function Get-BridgeJson([string]$Url) {{
  $wc = New-Object System.Net.WebClient
  try {{
    $wc.Headers["X-Bridge-Token"] = $BridgeToken
    $wc.Headers["Accept"] = "application/json"
    $wc.Encoding = [System.Text.Encoding]::UTF8
    return $wc.DownloadString($Url)
  }} finally {{
    $wc.Dispose()
  }}
}}

function Send-TahesabJson([string]$Json) {{
  # Wire format must be ASCII JSON like {{"DoNewMoshtari":["\\u0631\\u0636\\u0627",...]}}.
  # Tahesab's JSON parser expands \\uXXXX using the Iran/Windows locale into Access.
  # Never send raw UTF-8 Persian bytes (logs as \\u00d9\\u0085... and UI shows Ø±Ø¶Ø§).
  if ([string]::IsNullOrWhiteSpace($Json)) {{ throw "empty Tahesab JSON body" }}
  if ($Json -match 'isfixedsize|syncroot|"keys"') {{
    throw "refusing to send Hashtable dump instead of JSON: $Json"
  }}
  if ($Json -match '\\\\u00d[89]') {{
    throw "refusing double-encoded UTF-8 mojibake body: $Json"
  }}
  $bytes = [System.Text.Encoding]::ASCII.GetBytes($Json)
  $hex = ($bytes[0..([Math]::Min(24, $bytes.Length-1))] | ForEach-Object {{ $_.ToString('X2') }}) -join ' '
  Write-Host ("  POST ascii-json len=" + $bytes.Length + " head=" + $Json.Substring(0, [Math]::Min(90, $Json.Length)))
  Write-Host ("  HEX " + $hex)

  # KeepAlive=false: Tahesab closes HTTP/1.1 connections after 400 and
  # WebClient then throws "connection was expected to be kept alive".
  $req = [System.Net.HttpWebRequest]::Create($TahesabUrl)
  $req.Method = "POST"
  $req.KeepAlive = $false
  $req.ProtocolVersion = [System.Net.HttpVersion]::Version10
  $req.Timeout = 60000
  $req.ReadWriteTimeout = 60000
  $req.ContentType = "application/json; charset=utf-8"
  $req.Accept = "application/json"
  $req.Headers["Authorization"] = "Bearer $TahesabToken"
  $req.Headers["DBName"] = $DbName
  $req.ContentLength = $bytes.Length
  $req.ServicePoint.Expect100Continue = $false
  $out = $req.GetRequestStream()
  $out.Write($bytes, 0, $bytes.Length)
  $out.Close()

  $resp = $null
  try {{
    $resp = $req.GetResponse()
  }} catch [System.Net.WebException] {{
    $resp = $_.Exception.Response
    if ($null -eq $resp) {{ throw }}
  }}
  try {{
    $rs = $resp.GetResponseStream()
    $reader = New-Object System.IO.StreamReader($rs, [System.Text.Encoding]::UTF8)
    $respText = $reader.ReadToEnd()
    $reader.Close()
  }} finally {{
    if ($resp) {{ $resp.Close() }}
  }}
  if ([string]::IsNullOrWhiteSpace($respText)) {{
    # Empty body is OK for some write methods, but CheckHealth must return Api/DBName.
    if ($Json -match '"CheckHealth"') {{
      $code = if ($resp) {{ [int]$resp.StatusCode }} else {{ 0 }}
      throw "CheckHealth returned empty HTTP body (status=$code) from $TahesabUrl"
    }}
    return @{{ OK = $true }}
  }}
  return ($respText | ConvertFrom-Json)
}}

function Normalize-TahesabHealth($obj) {{
  if ($null -eq $obj) {{ return $null }}
  $h = $obj
  if ($h -is [System.Array]) {{
    if ($h.Length -lt 1) {{ return $null }}
    $h = $h[0]
  }}
  if ($null -ne $h -and ($h.PSObject.Properties.Name -contains 'CheckHealth')) {{
    $inner = $h.CheckHealth
    if ($inner -is [System.Array]) {{
      if ($inner.Length -lt 1) {{ return $null }}
      $h = $inner[0]
    }} else {{
      $h = $inner
    }}
  }}
  return $h
}}

function ConvertTo-TahesabText([string]$Text) {{
  if ([string]::IsNullOrEmpty($Text)) {{ return $Text }}
  $t = $Text -replace [char]0x200C, ''
  return (($t -replace [char]0x06CC, [char]0x064A) -replace [char]0x06A9, [char]0x0643)
}}

function ConvertTo-JsonValue($Value) {{
  if ($null -eq $Value) {{ return "null" }}
  if ($Value -is [bool]) {{
    if ($Value) {{ return "true" }} else {{ return "false" }}
  }}
  if ($Value -is [int] -or $Value -is [long] -or $Value -is [double] -or $Value -is [decimal]) {{
    return ([string]$Value)
  }}
  $s = ConvertTo-TahesabText ([string]$Value)
  $sb = New-Object System.Text.StringBuilder
  [void]$sb.Append('"')
  foreach ($ch in $s.ToCharArray()) {{
    $c = [int][char]$ch
    if ($ch -eq '"') {{ [void]$sb.Append('\\\"') }}
    elseif ($ch -eq '\\') {{ [void]$sb.Append('\\\\') }}
    elseif ($c -lt 32 -or $c -gt 126) {{
      [void]$sb.Append('\\u')
      [void]$sb.AppendFormat('{{0:x4}}', $c)
    }} else {{
      [void]$sb.Append($ch)
    }}
  }}
  [void]$sb.Append('"')
  return $sb.ToString()
}}

function Build-TahesabJson([string]$Method, $Params) {{
  $parts = New-Object System.Collections.Generic.List[string]
  foreach ($p in @($Params)) {{
    [void]$parts.Add((ConvertTo-JsonValue $p))
  }}
  return ('{{"' + $Method + '":[' + ($parts -join ',') + ']}}')
}}

function Send-Tahesab([string]$Method, $Params) {{
  return Send-TahesabJson (Build-TahesabJson $Method $Params)
}}

function Ack-Bridge([string]$Id, [bool]$Ok, $Result, [string]$ErrorText, [bool]$Permanent) {{
  $ackObj = [pscustomobject]@{{
    id = $Id
    ok = $Ok
    permanent = $Permanent
  }}
  if ($null -ne $Result) {{
    $ackObj | Add-Member -NotePropertyName result -NotePropertyValue $Result
  }}
  if ($ErrorText) {{
    $ackObj | Add-Member -NotePropertyName error -NotePropertyValue $ErrorText
  }}
  $ackJson = $ackObj | ConvertTo-Json -Compress -Depth 20
  Invoke-RestMethod -Uri "$BridgeBase/api/tahesab-bridge/ack" -Method POST -Headers $Headers `
    -Body ([System.Text.Encoding]::UTF8.GetBytes($ackJson)) `
    -ContentType "application/json; charset=utf-8" `
    -TimeoutSec 30 -UseBasicParsing | Out-Null
}}

function Resolve-DuplicateMoshtari($Params, [string]$ErrText) {{
  # A customer code already belongs to one person. Do not attach a new name to it.
  if ($ErrText -match "کد.*تکراری") {{
    Write-Host "  Refusing duplicate customer code"
    return $null
  }}
  # DoListMoshtari by phone: {{"DoListMoshtari":[912...]}}
  $tel = ""
  if ($Params -and $Params.Count -ge 3) {{ $tel = [string]$Params[2] }}
  $digits = ($tel -replace '[^\d]', '')
  if (-not $digits) {{ return $null }}
  $candidates = @($digits)
  if ($digits.StartsWith("0") -and $digits.Length -gt 1) {{ $candidates += $digits.Substring(1) }}
  elseif (-not $digits.StartsWith("0")) {{ $candidates += ("0" + $digits) }}
  foreach ($c in $candidates) {{
    try {{
      $asNum = [int64]0
      if ([int64]::TryParse($c, [ref]$asNum)) {{
        $list = Send-Tahesab "DoListMoshtari" @($asNum)
      }} else {{
        $list = Send-Tahesab "DoListMoshtari" @($c)
      }}
      if ($null -eq $list) {{ continue }}
      foreach ($prop in $list.PSObject.Properties) {{
        $row = $prop.Value
        if ($null -eq $row) {{ continue }}
        $code = $null
        if ($row.Code) {{ $code = $row.Code }} elseif ($row.code) {{ $code = $row.code }}
        if ($null -ne $code) {{
          Write-Host "  Linked existing moshtari Code=$code (phone was duplicate)"
          return @{{ OK = [int]$code; linked = $true; note = $ErrText }}
        }}
      }}
    }} catch {{
      Write-Host "  lookup try $c failed: $_"
    }}
  }}
  return $null
}}

# Safety: confirm the live API opened the TEST database, not main books.
try {{
  $health = $null
  $candidateUrls = New-Object System.Collections.Generic.List[string]
  [void]$candidateUrls.Add($TahesabUrl)
  if ($TahesabUrl -match ':8081') {{
    $alt = ($TahesabUrl -replace '^https://','http://') -replace ':8081',':9550'
    if ($alt -ne $TahesabUrl) {{ [void]$candidateUrls.Add($alt) }}
  }} elseif ($TahesabUrl -match ':9550') {{
    $alt = ($TahesabUrl -replace '^http://','https://') -replace ':9550',':8081'
    if ($alt -ne $TahesabUrl) {{ [void]$candidateUrls.Add($alt) }}
  }}

  foreach ($tryUrl in $candidateUrls) {{
    Write-Host "CheckHealth try: $tryUrl"
    $TahesabUrl = $tryUrl
    $ThHeaders["DBName"] = $DbName
    $probe = $null
    try {{
      $probe = Invoke-RestMethod -Uri ($tryUrl.TrimEnd('/') + "/CheckHealth") -Method GET -Headers $ThHeaders -TimeoutSec 20 -UseBasicParsing
    }} catch {{
      try {{
        $probe = Send-Tahesab "CheckHealth" @()
      }} catch {{
        Write-Host "  failed: $_"
        $probe = $null
      }}
    }}
    $probe = Normalize-TahesabHealth $probe
    $apiTry = ""
    $dbTry = ""
    if ($null -ne $probe) {{
      $apiTry = [string]$probe.Api_Status
      $dbTry = [string]$probe.DBName
      if (-not $dbTry) {{ $dbTry = [string]$probe.dbname }}
    }}
    if ($dbTry -or ($apiTry -and $apiTry.Trim().Length -gt 0)) {{
      $health = $probe
      break
    }}
    try {{
      $dump = if ($null -eq $probe) {{ "<null>" }} else {{ ($probe | ConvertTo-Json -Compress -Depth 6) }}
    }} catch {{ $dump = "<unprintable>" }}
    Write-Host "  empty Api/DBName payload: $dump"
  }}

  if ($null -eq $health) {{
    Write-Host "STOP: CheckHealth returned empty Api/DBName." -ForegroundColor Red
    Write-Host "This is NOT an allow-list misconfig on VPS (allow-list is fine: [$($Allowed -join ', ')])." -ForegroundColor Yellow
    Write-Host "On this PC do all of:" -ForegroundColor Red
    Write-Host "  1) Open the final Tahesab (the real shop books)" -ForegroundColor Red
    Write-Host "  2) پرونده → وب سرویس API → enable HTTPS 8081 and/or HTTP 9550" -ForegroundColor Red
    Write-Host "  3) Open the company so CheckHealth shows DBName=db" -ForegroundColor Red
    Write-Host "  4) Browser: https://127.0.0.1:8081 or http://127.0.0.1:9550 → webservice active" -ForegroundColor Red
    Write-Host "  5) Bearer token in Tahesab API settings must match VPS GOLDAPP_TAHESAB_TOKEN" -ForegroundColor Red
    Write-Host "     (or set env GOLDAPP_TAHESAB_TOKEN / GOLDAPP_TAHESAB_BASE_URL on this PC)" -ForegroundColor Red
    exit 2
  }}

  $liveDb = [string]$health.DBName
  if (-not $liveDb) {{ $liveDb = [string]$health.dbname }}
  $liveDbNorm = $liveDb.ToLower()
  Write-Host ("CheckHealth: Api=" + [string]$health.Api_Status + " DBType=" + [string]$health.DBType + " DBName=" + $liveDb)
  if (-not $liveDbNorm) {{
    Write-Host "STOP: CheckHealth returned empty DBName (API up but no company/DB open?)." -ForegroundColor Red
    Write-Host "Open the final shop company in Tahesab, then leave this window open." -ForegroundColor Red
    exit 2
  }}
  if ($Blocked -contains $liveDbNorm) {{
    Write-Host "STOP: DBName=$liveDb is not the final shop book. Nothing will be written." -ForegroundColor Red
    exit 2
  }}
  if ($Allowed.Count -gt 0 -and -not ($Allowed -contains $liveDbNorm)) {{
    Write-Host ("STOP: DBName=$liveDb is not in allow-list [" + ($Allowed -join ", ") + "].") -ForegroundColor Red
    Write-Host "Open the final Tahesab company (DBName=db) and/or fix GOLDAPP_TAHESAB_ALLOWED_DBNAMES." -ForegroundColor Red
    exit 2
  }}
  Write-Host "DB guard OK — writing only to target '$TargetLabel' (DBName=$liveDb)." -ForegroundColor Green
}} catch {{
  Write-Host "ERROR: CheckHealth failed. Is the final Tahesab API open on $TahesabUrl ?" -ForegroundColor Red
  Write-Host "$_"
  exit 1
}}

Write-Host "Bridge OK. Final shop Tahesab=$TahesabUrl DB=$DbName — polling every ${{Poll}}s. Ctrl+C to stop."

$closedFor = 0
while ($true) {{
  if (-not (Test-TahesabReady)) {{
    $closedFor += 1
    if ($closedFor -ge 4) {{
      Write-Host "Tahesab closed. Bridge pauses until you open it again." -ForegroundColor Yellow
      exit 0
    }}
    Start-Sleep -Seconds 3
    continue
  }}
  $closedFor = 0
  try {{
    $next = (Get-BridgeJson "$BridgeBase/api/tahesab-bridge/next") | ConvertFrom-Json
    if ($null -eq $next.job) {{
      Start-Sleep -Seconds $Poll
      continue
    }}
    $job = $next.job
    $methodName = [string]$job.method
    $jobId = [string]$job.id
    $stamp = Get-Date -Format "HH:mm:ss"
    Write-Host "[$stamp] $methodName id=$jobId"

    $jsonBody = $null
    if ($job.body_json) {{
      $jsonBody = [string]$job.body_json
      # If PowerShell expanded \\uXXXX into real Persian, rebuild as ASCII escapes.
      if ($jsonBody -match '[^\x00-\x7F]') {{
        Write-Host "  body_json had non-ASCII — rebuilding with \\uXXXX escapes"
        $jsonBody = Build-TahesabJson $methodName $job.params
      }}
    }} else {{
      $jsonBody = Build-TahesabJson $methodName $job.params
    }}
    Write-Host ("  JSON: " + $jsonBody.Substring(0, [Math]::Min(120, $jsonBody.Length)))

    $parsed = $null
    $err = ""
    try {{
      $parsed = Send-TahesabJson $jsonBody
    }} catch {{
      $err = "$_"
      try {{
        if ($_.ErrorDetails -and $_.ErrorDetails.Message) {{
          $parsed = $_.ErrorDetails.Message | ConvertFrom-Json
          $err = [string]$parsed.ERROR
          if (-not $err) {{ $err = [string]$parsed.Error }}
        }}
      }} catch {{}}
    }}

    # A JSON array has no ERROR property. Reading .ERROR on it is truthy and
    # was failing DoListGorooh. Keep every row for the server.
    if ($parsed -is [System.Array]) {{
      $parsed = [pscustomobject]@{{ rows = @($parsed) }}
    }}

    $errText = ""
    if ($parsed -and ($parsed.ERROR -or $parsed.Error)) {{
      $errText = [string]($(if ($parsed.ERROR) {{ $parsed.ERROR }} else {{ $parsed.Error }}))
    }} elseif ($err) {{
      $errText = $err
    }}

    if ($errText -and $methodName -eq "DoNewMoshtari" -and ($errText -match "تلفن تکراری|شماره.*تکراری|کد.*تکراری|تکراری|duplicate|kept alive|closed by the server")) {{
      $linked = Resolve-DuplicateMoshtari $job.params $errText
      if ($null -ne $linked) {{
        Ack-Bridge $jobId $true $linked "" $false
        Write-Host ("  OK (linked): " + ($linked | ConvertTo-Json -Compress))
        continue
      }}
      Ack-Bridge $jobId $false $null $errText $true
      Write-Host "  FAIL permanent: $errText"
      Start-Sleep -Seconds 2
      continue
    }}

    if ($errText -and $methodName -match "DoNewSanad" -and ($errText -match "Factor_Code|کد فاکتور")) {{
      $factor = $null
      if ($job.params -and @($job.params).Count -ge 18) {{ $factor = [string]$job.params[17] }}
      elseif ($job.params -and @($job.params).Count -ge 16) {{ $factor = [string]$job.params[15] }}
      if (-not $factor) {{ $factor = "duplicate" }}
      Ack-Bridge $jobId $true (@{{ OK = $factor; linked = $true; note = $errText }}) "" $false
      Write-Host "  OK (factor already exists): $factor"
      continue
    }}

    if ($errText -and $methodName -eq "DoListMoshtari" -and ($errText -match "هیچ رکوردی|رکوردی یافت نشد")) {{
      Ack-Bridge $jobId $true (@{{ DoListMoshtari = @(); note = $errText }}) "" $false
      Write-Host "  OK (no customer rows): $errText"
      continue
    }}

    if ($errText -and $methodName -eq "DoDeleteSanad" -and ($errText -match "پیدا نشد|یافت نشد|وجود ندارد|not found")) {{
      $factor = "missing"
      if ($job.params -and @($job.params).Count -ge 1) {{ $factor = [string]$job.params[0] }}
      Ack-Bridge $jobId $true (@{{ DELETED = $factor; note = $errText }}) "" $false
      Write-Host "  OK (sanad already absent, not retried): $factor"
      continue
    }}

    if ($errText) {{
      $permanent = [bool]($errText -match "تکراری|نامعتبر|مجاز نیست")
      Ack-Bridge $jobId $false $null $errText $permanent
      Write-Host ("  FAIL" + $(if ($permanent) {{ " permanent" }} else {{ "" }}) + ": $errText")
      Start-Sleep -Seconds 3
      continue
    }}

    # Tahesab often returns a one-element JSON array; FastAPI ack expects an object.
    if ($parsed -is [System.Array]) {{
      if (@($parsed).Count -eq 1) {{
        $parsed = @($parsed)[0]
      }} else {{
        $merged = [ordered]@{{}}
        foreach ($item in @($parsed)) {{
          if ($null -eq $item) {{ continue }}
          foreach ($prop in $item.PSObject.Properties) {{
            $merged[$prop.Name] = $prop.Value
          }}
        }}
        $parsed = [pscustomobject]$merged
      }}
    }}

    Ack-Bridge $jobId $true $parsed "" $false
    Write-Host ("  OK: " + ($parsed | ConvertTo-Json -Compress -Depth 10))
  }} catch {{
    Write-Host "poll error: $_"
    Start-Sleep -Seconds $Poll
  }}
}}
'''
    return PlainTextResponse(script, media_type="text/plain; charset=utf-8")


def _bat_download(filename: str, content: str) -> Response:
    # CRLF for Windows Notepad / cmd.exe
    body = content.replace("\n", "\r\n").encode("utf-8")
    return Response(
        content=body,
        media_type="application/x-bat",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "no-store",
        },
    )


@router.get("/agent.bat")
def bridge_agent_bat():
    """
    Double-click daily on the Tahesab Windows PC (API window must be open).
    Download: https://ghasrtala.ir/api/tahesab-bridge/agent.bat
    Always pulls the latest agent.ps1 from the VPS (encoding fix included).
    """
    content = r"""@echo off
chcp 65001 >nul
title GhasrTala - Tahesab Sync (FINAL)
cd /d "%~dp0"

echo ============================================
echo   GhasrTala - Tahesab Sync  [FINAL SHOP]
echo   Waits until Tahesab is open, then syncs
echo ============================================
echo.
echo IMPORTANT:
echo   - Open the final Tahesab (real shop books)
echo   - API stays on port 8081 or 9550
echo   - This window starts the bridge when Tahesab opens
echo   - Leave this window open; Ctrl+C to stop
echo.
echo After update: Tahesab log must show \u0631\u0636\u0627
echo               NOT the broken \u00d9\u0085 form.
echo.

:loop
echo [%date% %time%] Connecting / updating agent from server...
powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "$ProgressPreference='SilentlyContinue'; try { $s = Invoke-WebRequest -Uri 'https://ghasrtala.ir/api/tahesab-bridge/agent.ps1' -UseBasicParsing -TimeoutSec 60; if (-not $s.Content) { throw 'empty agent.ps1' }; Invoke-Expression $s.Content } catch { Write-Host $_; exit 1 }"
echo.
echo [%date% %time%] Disconnected. Retry in 5 seconds...
timeout /t 5 /nobreak >nul
goto loop
"""
    return _bat_download("Tahesab-Sync-GhasrTala.bat", content)


_STARTUP_PS1 = r"""# Hidden watcher. Opens the sync window when Tahesab's local API is listening.
param([switch]$Install)
$ErrorActionPreference = "Continue"
$ProgressPreference = "SilentlyContinue"

$Dir = Join-Path $env:LOCALAPPDATA "GhasrTala"
$Bat = Join-Path $Dir "Tahesab-Sync-GhasrTala.bat"
$Vbs = Join-Path $Dir "start-bridge-watch.vbs"
$Task = "GhasrTala-Tahesab-Sync"

function Install-BridgeWatch {
  New-Item -ItemType Directory -Force -Path $Dir | Out-Null
  $ps1 = $PSCommandPath
  if (-not $ps1) { $ps1 = Join-Path $Dir "startup.ps1" }
  $q = [char]34
  $qq = $q + $q
  $vbsText = @(
    "Set sh = CreateObject($q" + "Wscript.Shell$q)"
    "sh.Run $q" + "powershell.exe -NoProfile -WindowStyle Hidden -ExecutionPolicy Bypass -File $qq$ps1$qq$q, 0, False"
  ) -join "`r`n"
  Set-Content -Path $Vbs -Value $vbsText -Encoding ASCII
  $startupDir = Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs\Startup"
  New-Item -ItemType Directory -Force -Path $startupDir | Out-Null
  Copy-Item -Force $Vbs (Join-Path $startupDir "GhasrTala-Tahesab-Sync.vbs")
  & schtasks.exe /Delete /TN $Task /F | Out-Null
  $tr = 'wscript.exe //B //Nologo "' + $Vbs + '"'
  & schtasks.exe /Create /TN $Task /TR $tr /SC ONLOGON /RL LIMITED /F | Out-Null
  if ($LASTEXITCODE -ne 0) {
    Write-Host "Task Scheduler was not updated. The Startup folder entry is in place."
  } else {
    Write-Host "Startup registered. The bridge opens when Tahesab's API starts."
  }
}

if ($Install) {
  Install-BridgeWatch
  exit 0
}

$watch = New-Object System.Threading.Mutex($false, "GhasrTalaTahesabBridgeWatch")
$owned = $false
try {
  $owned = $watch.WaitOne(0)
} catch [System.Threading.AbandonedMutexException] {
  $owned = $true
}
if (-not $owned) { exit 0 }

function Test-ApiPort([int]$Port) {
  $tcp = New-Object System.Net.Sockets.TcpClient
  try {
    $iar = $tcp.BeginConnect("127.0.0.1", $Port, $null, $null)
    return [bool]($iar.AsyncWaitHandle.WaitOne(400, $false) -and $tcp.Connected)
  } catch {
    return $false
  } finally {
    try { $tcp.Close() } catch {}
  }
}

function Test-TahesabApi {
  foreach ($port in 8081, 9550) {
    if (Test-ApiPort $port) { return $true }
  }
  return $false
}

function Test-BridgeWindow {
  try {
    $hits = @(Get-CimInstance Win32_Process -ErrorAction SilentlyContinue | Where-Object {
      $cmd = [string]$_.CommandLine
      $cmd -match "Tahesab-Sync-GhasrTala|tahesab-bridge/agent\.ps1"
    })
    return ($hits.Count -gt 0)
  } catch {
    return $false
  }
}

function Update-AgentBat {
  try {
    $wc = New-Object System.Net.WebClient
    $tmp = "$Bat.download"
    $wc.DownloadFile("https://ghasrtala.ir/api/tahesab-bridge/agent.bat", $tmp)
    $wc.Dispose()
    if ((Get-Item $tmp).Length -gt 80) { Move-Item -Force $tmp $Bat }
  } catch {}
}

while ($true) {
  if ((Test-TahesabApi) -and -not (Test-BridgeWindow)) {
    Update-AgentBat
    if (Test-Path $Bat) {
      Start-Process -FilePath $Bat -WorkingDirectory $Dir
      Start-Sleep -Seconds 20
      continue
    }
  }
  Start-Sleep -Seconds 2
}
"""


@router.get("/startup.ps1", response_class=PlainTextResponse)
def bridge_startup_script():
    """Hidden logon watcher. Opens the sync window when Tahesab's API port is up."""
    return PlainTextResponse(_STARTUP_PS1, media_type="text/plain; charset=utf-8")


@router.get("/install-autostart.bat")
def bridge_install_autostart_bat():
    """
    One-time install on the Tahesab PC. After this, signing in to Windows
    starts a hidden watcher. The sync window opens when the Tahesab API does.
    """
    content = r"""@echo off
chcp 65001 >nul
title نصب شروع خودکار پل ته‌حساب
setlocal EnableExtensions

set "DIR=%LOCALAPPDATA%\GhasrTala"
set "BAT=%DIR%\Tahesab-Sync-GhasrTala.bat"
set "PS1=%DIR%\startup.ps1"
set "VBS=%DIR%\start-bridge-watch.vbs"

echo در حال آماده‌سازی پوشه...
mkdir "%DIR%" 2>nul

echo در حال دانلود نگهبان و فایل همگام‌سازی...
powershell -NoProfile -ExecutionPolicy Bypass -Command ^
  "Invoke-WebRequest -Uri 'https://ghasrtala.ir/api/tahesab-bridge/agent.bat' -OutFile '%BAT%' -UseBasicParsing; Invoke-WebRequest -Uri 'https://ghasrtala.ir/api/tahesab-bridge/startup.ps1' -OutFile '%PS1%' -UseBasicParsing"

if not exist "%BAT%" goto fail
if not exist "%PS1%" goto fail

echo در حال ثبت شروع خودکار...
powershell -NoProfile -ExecutionPolicy Bypass -File "%PS1%" -Install
if errorlevel 1 goto fail

echo.
echo نصب شد.
echo با روشن شدن ویندوز یک نگهبان مخفی منتظر می‌ماند.
echo لحظه‌ای که برنامه ته‌حساب را باز کنید و API آن بالا بیاید،
echo پنجره همگام‌سازی خودش باز می‌شود و به‌روزرسانی داده را شروع می‌کند.
echo.
echo نگهبان همین الان هم اجرا شد. ته‌حساب را باز کنید.
if exist "%VBS%" start "" wscript.exe //B //Nologo "%VBS%"
pause
exit /b 0

:fail
echo.
echo دانلود یا ثبت ناموفق بود. اینترنت این سیستم را چک کنید.
pause
exit /b 1
"""
    return _bat_download("Install-Tahesab-Sync-Startup.bat", content)


@router.get("/install-startup.bat")
def bridge_install_startup_bat():
    return bridge_install_autostart_bat()
